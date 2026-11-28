import fakeredis
import pytest
import redis

from app import cache


@pytest.fixture
def fake_redis(monkeypatch):
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(cache, "_client", client)
    monkeypatch.setattr(cache, "_disabled", False)
    return client


def test_question_is_normalized():
    assert cache.sql_key("Top  10 Films ", "abc") == cache.sql_key("top 10 films", "abc")


def test_different_schema_or_question_gives_different_key():
    assert cache.sql_key("q", "a") != cache.sql_key("q", "b")
    assert cache.sql_key("q1", "a") != cache.sql_key("q2", "a")


def test_miss_then_hit_then_delete(fake_redis):
    key = cache.sql_key("how many films", "abc")
    assert cache.get(key) is None
    cache.set(key, {"sql": "SELECT 1", "assumptions": []}, 60)
    assert cache.get(key) == {"sql": "SELECT 1", "assumptions": []}
    cache.delete(key)
    assert cache.get(key) is None


def test_ttl_is_applied(fake_redis):
    key = cache.sql_key("q", "abc")
    cache.set(key, {"x": 1}, 120)
    assert 0 < fake_redis.ttl(key) <= 120


def test_summary_key_changes_when_rows_change():
    k1 = cache.summary_key("q", ["a"], [[1]])
    k2 = cache.summary_key("q", ["a"], [[2]])
    assert k1 != k2 and k1 == cache.summary_key("q", ["a"], [[1]])


def test_fail_open_when_redis_is_down(monkeypatch):
    def boom(*a, **k):
        raise redis.ConnectionError("down")

    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_disabled", False)
    monkeypatch.setattr(cache.redis.Redis, "from_url", staticmethod(boom))
    assert cache.get("anything") is None      # no exception
    cache.set("anything", {"a": 1}, 10)       # no exception
    cache.delete("anything")                  # no exception
    assert cache._disabled is True            # stays off after first failure
