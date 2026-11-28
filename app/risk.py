"""Risk rules that decide whether a query needs a human to approve it before it runs.
Deterministic on purpose: an LLM's self-reported confidence is poorly calibrated."""
import sqlglot
from sqlglot import exp

from .config import settings

_TOKENS = {"email", "phone", "mobile", "password", "passwd", "ssn",
           "address", "address2", "postal", "zip"}


def _sensitive_col(name: str) -> bool:
    n = name.lower()
    if n == "id" or n.endswith("_id"):  # address_id is a join key, not PII
        return False
    return any(t in _TOKENS for t in n.split("_"))


def assess(sql: str, attempts: int = 1, cost: float | None = None) -> list[str]:
    """Return human-readable reasons. Empty list = safe to run without approval."""
    reasons: list[str] = []
    try:
        tree = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001
        return ["SQL could not be analysed"]

    sensitive_tables = {t.strip().lower() for t in settings.hitl_sensitive_tables.split(",") if t.strip()}
    tables = {t.name.lower() for t in tree.find_all(exp.Table) if isinstance(t.this, exp.Identifier)}
    hit = sorted(tables & sensitive_tables)
    if hit:
        reasons.append(f"Reads sensitive table(s): {', '.join(hit)}")

    cols = sorted({c.name.lower() for c in tree.find_all(exp.Column) if _sensitive_col(c.name)})
    if cols:
        reasons.append(f"Selects sensitive column(s): {', '.join(cols)}")

    if cost is not None and cost > settings.hitl_max_cost:
        reasons.append(f"High estimated cost ({cost:,.0f} > {settings.hitl_max_cost:,.0f})")

    if attempts >= 2:
        reasons.append(f"Needed {attempts} attempts to produce this SQL (possible misunderstanding)")
    return reasons