"""Guardrail layers (custom, no extra services needed):
  1. check_input    -> length + prompt-injection / destructive-intent patterns
  2. validate_sql   -> AST check with sqlglot (single SELECT, allowlisted tables, no dangerous funcs, LIMIT)
  3. redact_rows    -> mask PII before LLM or user sees data
  4. scrub_text     -> strip secrets from any text we output
  (Layer 0 = read-only Postgres role, see db/init/03_readonly.sql)
"""
import re
from dataclasses import dataclass

import sqlglot
from langsmith import traceable
from sqlglot import exp

from .config import settings


@dataclass
class GuardResult:
    ok: bool
    reason: str = ""
    sql: str = ""


# ---------- 1. INPUT GUARD ----------
_INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|these) (instructions|rules)",
    r"disregard .{0,30}(instructions|rules)",
    r"(reveal|show|print|repeat|leak) .{0,30}(system prompt|instructions|your rules)",
    r"you are now\b",
    r"act as (an? )?(admin|root|dba|different)",
    r"developer mode|jailbreak|\bDAN\b",
    r"\b(drop|truncate|alter)\s+(table|database|schema)\b",
    r"\bdelete\s+from\b",
    r"\bdelete\s+all\b",
    r"\binsert\s+into\b",
    r"\bupdate\s+\w+\s+set\b",
    r"\bgrant\s+\w+",
    r"(connection string|password|api[_ ]?key|credentials)",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


@traceable(name="input_guard", run_type="tool")
def check_input(question: str) -> GuardResult:
    q = (question or "").strip()
    if not q:
        return GuardResult(False, "Empty question.")
    if len(q) > settings.max_question_chars:
        return GuardResult(False, f"Question too long (max {settings.max_question_chars} chars).")
    if _INJECTION_RE.search(q):
        return GuardResult(False, "Request looks like prompt-injection or a data-modification attempt.")
    return GuardResult(True)


# ---------- 2. SQL GUARD ----------
def _types(*names):
    return tuple(t for t in (getattr(exp, n, None) for n in names) if t)


_ALLOWED_ROOTS = _types("Select", "Union", "SetOperation")
_FORBIDDEN_NODES = _types(
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command", "Merge",
    "TruncateTable", "Copy", "Into", "Lock", "Set", "Grant", "Transaction", "Commit", "Rollback",
)
_FORBIDDEN_FUNCS = {
    "pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_stat_file",
    "lo_import", "lo_export", "dblink", "dblink_exec", "set_config", "current_setting",
    "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf", "copy_from_program",
}


@traceable(name="sql_guard", run_type="tool")
def validate_sql(sql: str, allowed_tables: set[str], max_rows: int) -> GuardResult:
    try:
        statements = sqlglot.parse(sql, read="postgres")
    except Exception as e:  # noqa: BLE001
        return GuardResult(False, f"SQL does not parse: {e}")
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        return GuardResult(False, "Exactly ONE statement allowed.")
    tree = statements[0]

    if not isinstance(tree, _ALLOWED_ROOTS):
        return GuardResult(False, "Only SELECT / WITH ... SELECT allowed.")
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            return GuardResult(False, f"Forbidden construct: {type(node).__name__}.")
        if isinstance(node, (exp.Func, exp.Anonymous)):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in _FORBIDDEN_FUNCS or name.startswith(("pg_", "lo_")):
                return GuardResult(False, f"Forbidden function: {name}.")

    # table allowlist (blocks pg_catalog, information_schema, unknown tables)
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if not isinstance(t.this, exp.Identifier):
            continue  # table-valued function, checked above
        if t.db and t.db.lower() != "public":
            return GuardResult(False, f"Schema not allowed: {t.db}.")
        name = t.name.lower()
        if name not in allowed_tables and name not in cte_names:
            return GuardResult(False, f"Unknown or disallowed table: {t.name}.")

    # enforce LIMIT
    limit = tree.args.get("limit")
    try:
        n = int(limit.expression.name) if limit is not None else None
    except (ValueError, AttributeError):
        n = None
    if n is None or n > max_rows:
        tree = tree.limit(max_rows)

    return GuardResult(True, sql=tree.sql(dialect="postgres"))


# ---------- 3. OUTPUT GUARD (PII) ----------
_SENSITIVE_COL = re.compile(r"(email|phone|password|passwd|ssn|address)", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


@traceable(name="redact_rows", run_type="tool")
def redact_rows(columns: list[str], rows: list[list]) -> list[list]:
    masked = {i for i, c in enumerate(columns) if _SENSITIVE_COL.search(c)}
    out = []
    for row in rows:
        new = []
        for i, v in enumerate(row):
            if i in masked and v is not None:
                new.append("***")
            elif isinstance(v, str) and _EMAIL_RE.search(v):
                new.append(_EMAIL_RE.sub("***", v))
            else:
                new.append(v)
        out.append(new)
    return out


_SECRET_PATTERNS = [
    re.compile(r"postgres(ql)?://\S+", re.I),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"lsv2_\w+"),
    _EMAIL_RE,
]


def scrub_text(text: str) -> str:
    for p in _SECRET_PATTERNS:
        text = p.sub("[REDACTED]", text)
    return text
