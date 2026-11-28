import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # must run before langsmith / google libs read env vars


@dataclass(frozen=True)
class Settings:
    google_api_key: str = os.getenv("GOOGLE_API_KEY", "")
    model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    db_url: str = os.getenv("DATABASE_URL", "postgresql://text2sql_ro:ro_pass@localhost:5432/pagila")
    max_rows: int = int(os.getenv("MAX_ROWS", "100"))
    max_retries: int = int(os.getenv("MAX_RETRIES", "3"))
    statement_timeout_ms: int = int(os.getenv("STATEMENT_TIMEOUT_MS", "5000"))
    max_question_chars: int = 500
    llm_rpm: int = int(os.getenv("LLM_RPM", "12"))  # Gemini free tier limit is 15/min
    summary_mode: str = os.getenv("SUMMARY_MODE", "llm")  # llm | template (template = 0 LLM calls)
    hitl_enabled: bool = os.getenv("HITL_ENABLED", "true").lower() == "true"
    hitl_sensitive_tables: str = os.getenv("HITL_SENSITIVE_TABLES", "staff,address")
    hitl_max_cost: float = float(os.getenv("HITL_MAX_COST", "10000"))
    cache_enabled: bool = os.getenv("CACHE_ENABLED", "true").lower() == "true"
    redis_url: str = os.getenv("REDIS_URL", "redis://:redis_pass@localhost:6380/0")
    cache_sql_ttl: int = int(os.getenv("CACHE_SQL_TTL", "86400"))
    cache_summary_ttl: int = int(os.getenv("CACHE_SUMMARY_TTL", "3600"))


settings = Settings()