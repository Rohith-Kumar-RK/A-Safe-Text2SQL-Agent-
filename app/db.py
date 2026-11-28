"""Postgres access: schema introspection + read-only execution."""
import psycopg

from .config import settings

_COLUMNS_SQL = """
SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod)
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
WHERE n.nspname = 'public' AND c.relkind IN ('r','p') AND NOT c.relispartition
ORDER BY c.relname, a.attnum
"""

_CONSTRAINTS_SQL = """
SELECT conrelid::regclass::text, contype, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE connamespace = 'public'::regnamespace AND contype IN ('p','f') AND conparentid = 0
ORDER BY 1, 2
"""


def introspect_schema() -> tuple[str, set[str]]:
    """Return (compact DDL-like text for the prompt, set of allowed table names)."""
    tables: dict[str, list[str]] = {}
    cons: dict[str, list[str]] = {}
    with psycopg.connect(settings.db_url) as conn, conn.cursor() as cur:
        cur.execute(_COLUMNS_SQL)
        for table, col, typ in cur.fetchall():
            tables.setdefault(table, []).append(f"  {col} {typ}")
        cur.execute(_CONSTRAINTS_SQL)
        for table, _kind, definition in cur.fetchall():
            cons.setdefault(table.split(".")[-1], []).append(f"  {definition}")
    lines = []
    for t, cols in tables.items():
        body = ",\n".join(cols + cons.get(t, []))
        lines.append(f"CREATE TABLE {t} (\n{body}\n);")
    return "\n\n".join(lines), set(tables)


def run_select(sql: str) -> tuple[list[str], list[list]]:
    """Execute in a READ ONLY transaction with a statement timeout."""
    with psycopg.connect(settings.db_url) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {int(settings.statement_timeout_ms)}")
            cur.execute(sql)
            columns = [d.name for d in cur.description]
            rows = [list(r) for r in cur.fetchmany(settings.max_rows)]
    return columns, rows


def explain_cost(sql: str) -> float | None:
    """Planner's estimated total cost (no execution). Used by the human-approval risk check."""
    with psycopg.connect(settings.db_url) as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {int(settings.statement_timeout_ms)}")
            cur.execute("EXPLAIN (FORMAT JSON) " + sql)
            plan = cur.fetchone()[0]
    return float(plan[0]["Plan"]["Total Cost"])