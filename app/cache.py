"""Redis cache. Two caches, both exact-match (no vectors / embeddings):

  sql cache     key = schema fingerprint + today + normalized question  -> {sql, assumptions}
                Only SQL that PASSED guards AND ran OK is stored. On a hit the SQL is still
                re-validated and re-executed, so data is always fresh and guards always run.
  summary cache key = normalized question + hash(result rows)          -> answer text
                Rows change -> key changes -> automatic miss. Never stale.

Fail-open: if Redis is down, caching is silently off and the agent still works.
"""
import hashlib
import json
from datetime import date

import redis

from .config import settings
from langsmith import traceable

_client = None
_disabled = not settings.cache_enabled

@traceable(name="redis_cache_get", run_type="tool")
def get(key: str):
    ...   # body unchanged


def _r():
    global _client, _disabled
    if _disabled:
        return None
    if _client is None:
        try:
            c = redis.Redis.from_url(
                settings.redis_url, decode_responses=True,
                socket_timeout=1, socket_connect_timeout=1,
            )
            c.ping()
            _client = c
        except redis.RedisError as e:
            _disabled = True
            print(f"[cache] Redis unavailable ({type(e).__name__}) -> caching OFF")
            return None
    return _client


def _norm(question: str) -> str:
    return " ".join(question.lower().split())


def _h(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sql_key(question: str, schema_fp: str) -> str:
    # date in key: "last month" means different things on different days
    return "t2s:sql:" + _h(f"{schema_fp}|{date.today()}|{_norm(question)}")


def summary_key(question: str, columns: list, rows: list) -> str:
    payload = json.dumps([columns, rows], default=str, sort_keys=True)
    return "t2s:sum:" + _h(f"{_norm(question)}|{payload}")


def get(key: str):
    try:
        c = _r()
        raw = c.get(key) if c else None
        return json.loads(raw) if raw else None
    except (redis.RedisError, ValueError):
        return None


def set(key: str, value, ttl: int) -> None:  # noqa: A001
    try:
        c = _r()
        if c:
            c.set(key, json.dumps(value), ex=ttl)
    except redis.RedisError:
        pass


def delete(key: str) -> None:
    try:
        c = _r()
        if c:
            c.delete(key)
    except redis.RedisError:
        pass
