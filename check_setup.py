"""Run from the project root:  python check_setup.py
Shows WHICH config.py Python loads and which settings it is missing."""
import pathlib

import app.config as cfg

REQUIRED = ["google_api_key", "model", "db_url", "max_rows", "max_retries", "statement_timeout_ms",
            "max_question_chars", "llm_rpm", "summary_mode", "hitl_enabled", "hitl_sensitive_tables",
            "hitl_max_cost", "cache_enabled", "redis_url", "cache_sql_ttl", "cache_summary_ttl"]

path = pathlib.Path(cfg.__file__).resolve()
print("config.py loaded from:", path)
print("last modified        :", __import__("datetime").datetime.fromtimestamp(path.stat().st_mtime))
missing = [n for n in REQUIRED if not hasattr(cfg.settings, n)]
print("missing settings     :", missing or "none")
print("DATABASE_URL         :", cfg.settings.db_url.split('@')[-1])   # host:port/db only, no password
print("HITL / SUMMARY_MODE  :", getattr(cfg.settings, "hitl_enabled", "?"), "/", getattr(cfg.settings, "summary_mode", "?"))
