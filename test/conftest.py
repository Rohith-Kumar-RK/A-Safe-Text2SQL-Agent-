"""Test setup. Runs BEFORE app modules are imported, so env vars are picked up by app.config.
Unit tests need no Gemini key, no Postgres, no Redis, and send nothing to LangSmith."""
import os

os.environ["LANGSMITH_TRACING"] = "false"   # never send CI traces
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["CACHE_ENABLED"] = "false"        # Redis off unless a test turns it on
os.environ["HITL_ENABLED"] = "false"         # tests opt in per graph
os.environ.setdefault("GOOGLE_API_KEY", "test-key-not-used")

import pytest  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app import agent  # noqa: E402
from app.agent import SQLPlan  # noqa: E402
from app.config import settings  # noqa: E402

TABLES = {"film", "customer", "staff", "address", "payment", "category", "film_category", "rental"}
SCHEMA = ("CREATE TABLE film (film_id int, title text, rating text);", TABLES)


class FakePlanner:
    """Stands in for llm.with_structured_output(SQLPlan). Returns queued plans in order."""
    def __init__(self, plans):
        self.plans = list(plans)
        self.calls = 0
        self.seen = []

    def invoke(self, messages):
        self.calls += 1
        self.seen.append(" ".join(str(m.content) for m in messages))
        return self.plans.pop(0)


class FakeLLM:
    def __init__(self, plans, summary="Summary."):
        self.planner = FakePlanner(plans)
        self.summary = summary
        self.summary_calls = 0
        self.last_summary_prompt = ""

    def with_structured_output(self, schema):
        return self.planner

    def invoke(self, msg):
        self.summary_calls += 1
        self.last_summary_prompt = str(msg)
        return AIMessage(content=self.summary)


class FakeDB:
    """Callable replacing db.run_select. Each queued item is a (columns, rows) tuple or an Exception."""
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, sql):
        self.calls.append(sql)
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def plan(sql):
    return SQLPlan(status="sql", sql=sql)


@pytest.fixture
def set_setting():
    """Change a (frozen) setting for one test, restored afterwards."""
    changed = []

    def _set(name, value):
        changed.append((name, getattr(settings, name)))
        object.__setattr__(settings, name, value)

    yield _set
    for name, old in reversed(changed):
        object.__setattr__(settings, name, old)


@pytest.fixture
def make_graph():
    def _make(plans, db_results=(), summary="Summary.", hitl=False, cost=100.0):
        llm = FakeLLM(plans, summary)
        fake_db = FakeDB(db_results)
        graph = agent.build_graph(llm=llm, schema=SCHEMA, run_select=fake_db,
                                  explain_cost=lambda sql: cost, hitl_enabled=hitl)
        return graph, llm, fake_db
    return _make