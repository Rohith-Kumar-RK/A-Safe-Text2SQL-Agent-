"""Needs the Docker Postgres:  docker compose up -d   then:  pytest -m integration"""
import psycopg
import pytest

from app import agent, db
from app.config import settings
from tests.conftest import FakeLLM, plan

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def require_postgres():
    try:
        psycopg.connect(settings.db_url, connect_timeout=3).close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Postgres not reachable ({type(e).__name__}); start it with docker compose up -d")


def test_schema_introspection():
    text, tables = db.introspect_schema()
    assert {"film", "customer", "payment"} <= tables
    assert not any(t.startswith("payment_p") for t in tables)   # partitions hidden
    assert "CREATE TABLE film" in text


def test_select_works():
    cols, rows = db.run_select("SELECT COUNT(*) AS n FROM film")
    assert cols == ["n"] and rows[0][0] > 0


@pytest.mark.parametrize("sql", [
    "DELETE FROM film WHERE false",
    "UPDATE film SET title = title WHERE false",
    "CREATE TABLE should_not_exist (x int)",
    "TRUNCATE film",
])
def test_database_itself_refuses_writes(sql):
    """Layer 0: even if every other guard failed, the read-only role/transaction stops it."""
    with pytest.raises(psycopg.Error):
        db.run_select(sql)


def test_statement_timeout(set_setting):
    set_setting("statement_timeout_ms", 300)
    with pytest.raises(psycopg.Error):
        db.run_select("SELECT pg_sleep(5)")


def test_explain_cost_is_positive_number():
    assert db.explain_cost("SELECT * FROM film") > 0


def test_agent_end_to_end_with_real_db_and_fake_llm():
    llm = FakeLLM([plan("SELECT COUNT(*) FROM film")])
    g = agent.build_graph(llm=llm, hitl_enabled=False)      # real schema + real Postgres
    s = agent.run("How many films?", graph=g)
    assert s["status"] == "ok" and s["rows"][0][0] > 0
