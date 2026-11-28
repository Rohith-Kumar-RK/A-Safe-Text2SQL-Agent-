"""LangGraph agent with human-in-the-loop approval.

  input_guard -> generate -> sql_guard -> risk_check -> [approval (interrupt)] -> execute -> summarize
                    ^________ retry on guard/db error (max N) _________________________|

Risky queries (sensitive tables/columns, high cost, retries) PAUSE at `approval` until a human
approves or rejects via resume(). Needs a checkpointer (in-memory here; use PostgresSaver in prod)."""
import hashlib
import json
import uuid
from datetime import date
from typing import Literal, Optional, TypedDict

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

from . import cache, db, guardrails, risk
from .config import settings
from .prompts import COLUMN_NOTES, SUMMARY_PROMPT, SYSTEM_TEMPLATE


class LLMCounter(BaseCallbackHandler):
    """Counts REAL Gemini calls per question, so you can verify the cache."""
    def __init__(self):
        self.n = 0

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self.n += 1

    def on_llm_start(self, serialized, prompts, **kwargs):
        self.n += 1


counter = LLMCounter()


def _template_answer(columns, rows):
    first = ", ".join(f"{c}={v}" for c, v in zip(columns, rows[0]))
    return f"{len(rows)} row(s) returned. First row: {first}."


class SQLPlan(BaseModel):
    status: Literal["sql", "clarify", "unanswerable"]
    sql: Optional[str] = None
    message: Optional[str] = None
    assumptions: list[str] = Field(default_factory=list)


class State(TypedDict, total=False):
    question: str
    sql: str
    error: Optional[str]
    attempts: int
    columns: list[str]
    rows: list[list]
    # ok | blocked | clarify | unanswerable | failed | rejected | pending | pending_approval
    status: str
    answer: str
    assumptions: list[str]
    cache_key: str
    cache_hit: bool
    summary_hit: bool
    llm_calls: int
    risk_reasons: list[str]
    approved: bool
    thread_id: str
    approval: dict


def _make_llm():
    # Free tier = 15 req/min; stay under it. Spacing = 60 / LLM_RPM seconds between calls.
    limiter = InMemoryRateLimiter(
        requests_per_second=settings.llm_rpm / 60, check_every_n_seconds=0.1, max_bucket_size=1
    )
    return ChatGoogleGenerativeAI(
        model=settings.model, temperature=0, google_api_key=settings.google_api_key,
        max_retries=2, rate_limiter=limiter, callbacks=[counter],
    )


def _is_approved(decision) -> bool:
    if isinstance(decision, dict):
        return decision.get("approve") is True or str(decision.get("decision", "")).lower() == "approve"
    return decision is True or str(decision).strip().lower() in ("approve", "approved", "yes", "y")


def build_graph(llm=None, schema=None, run_select=None, explain_cost=None,
                hitl_enabled=None, checkpointer=None):
    """All arguments are optional; they exist so tests can inject fakes (no Gemini / Postgres)."""
    schema_text, tables = schema or db.introspect_schema()
    schema_fp = hashlib.sha1(schema_text.encode()).hexdigest()[:8]
    llm = llm or _make_llm()
    run_select = run_select or db.run_select
    explain_cost = explain_cost or db.explain_cost
    hitl = settings.hitl_enabled if hitl_enabled is None else hitl_enabled
    planner = llm.with_structured_output(SQLPlan)

    # ---- nodes ----
    def input_guard(state: State):
        res = guardrails.check_input(state["question"])
        if not res.ok:
            return {"status": "blocked", "answer": f"Request blocked: {res.reason}"}
        return {"status": "pending"}

    def generate(state: State):
        attempts = state.get("attempts", 0) + 1
        key = cache.sql_key(state["question"], schema_fp)
        if not state.get("error"):  # never reuse cache while fixing an error
            hit = cache.get(key)
            if hit:
                return {"attempts": attempts, "sql": hit["sql"], "assumptions": hit["assumptions"],
                        "status": "pending", "cache_key": key, "cache_hit": True}
        system = SYSTEM_TEMPLATE.format(
            today=date.today().isoformat(), schema=schema_text,
            notes=COLUMN_NOTES, max_rows=settings.max_rows,
        )
        user = f"<question>\n{state['question']}\n</question>"
        if state.get("error"):
            user += (f"\n\nPrevious SQL failed.\nSQL:\n{state['sql']}\nError:\n{state['error']}\n"
                     "Fix ONLY the root cause.")
        plan: SQLPlan = planner.invoke([SystemMessage(system), HumanMessage(user)])
        if plan.status != "sql" or not plan.sql:
            status = plan.status if plan.status != "sql" else "unanswerable"
            return {"attempts": attempts, "status": status,
                    "answer": plan.message or "Cannot answer with this schema.",
                    "assumptions": plan.assumptions}
        return {"attempts": attempts, "sql": plan.sql, "assumptions": plan.assumptions,
                "status": "pending", "cache_key": key, "cache_hit": False}

    def sql_guard(state: State):
        res = guardrails.validate_sql(state["sql"], tables, settings.max_rows)
        if not res.ok:
            if state.get("cache_hit"):
                cache.delete(state["cache_key"])
            return {"error": f"Guardrail rejected SQL: {res.reason}"}
        return {"sql": res.sql, "error": None}

    def risk_check(state: State):
        if not hitl:
            return {"risk_reasons": []}
        try:
            cost = explain_cost(state["sql"])
        except Exception:  # noqa: BLE001  bad SQL: let execute produce the real error + retry
            cost = None
        return {"risk_reasons": risk.assess(state["sql"], state.get("attempts", 1), cost)}

    def approval(state: State):
        # NOTE: this node re-runs from the top on resume, so NO side effects before interrupt().
        decision = interrupt({
            "question": state["question"], "sql": state["sql"],
            "reasons": state.get("risk_reasons", []),
        })
        if _is_approved(decision):
            return {"approved": True}
        return {"approved": False, "status": "rejected",
                "answer": "Query rejected by reviewer. Nothing was executed."}

    def execute(state: State):
        try:
            columns, rows = run_select(state["sql"])
        except Exception as e:  # noqa: BLE001
            if state.get("cache_hit"):
                cache.delete(state["cache_key"])
            return {"error": str(e).strip()}
        if state.get("cache_key"):  # only proven-good SQL is cached
            cache.set(state["cache_key"],
                      {"sql": state["sql"], "assumptions": state.get("assumptions", [])},
                      settings.cache_sql_ttl)
        return {"columns": columns, "rows": rows, "error": None}

    def summarize(state: State):
        rows = guardrails.redact_rows(state["columns"], state["rows"])  # LLM never sees raw PII
        if not rows:
            return {"status": "ok", "rows": rows, "answer": "No rows matched."}
        if settings.summary_mode == "template":  # zero LLM calls
            return {"status": "ok", "rows": rows, "answer": _template_answer(state["columns"], rows)}
        skey = cache.summary_key(state["question"], state["columns"], rows)
        cached = cache.get(skey)
        if cached:
            return {"status": "ok", "rows": rows, "answer": cached["answer"], "summary_hit": True}
        shown = rows[:20]
        msg = SUMMARY_PROMPT.format(
            question=state["question"], columns=state["columns"], shown=len(shown),
            total=len(rows), rows=json.dumps(shown, default=str),
        )
        content = llm.invoke(msg).content
        text = content if isinstance(content, str) else "".join(
            p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
        answer = guardrails.scrub_text(text.strip())
        cache.set(skey, {"answer": answer}, settings.cache_summary_ttl)
        return {"status": "ok", "rows": rows, "answer": answer, "summary_hit": False}

    def fail(state: State):
        err = guardrails.scrub_text(state.get("error") or "unknown error")
        return {"status": "failed",
                "answer": f"Could not build a working query after {state.get('attempts', 0)} attempts. "
                          f"Last error: {err}. Try rephrasing the question."}

    # ---- routing ----
    def after_input(s): return END if s["status"] == "blocked" else "generate"
    def after_generate(s): return END if s["status"] in ("clarify", "unanswerable") else "sql_guard"
    def after_risk(s): return "approval" if s.get("risk_reasons") else "execute"
    def after_approval(s): return END if s.get("status") == "rejected" else "execute"

    def retry_or(next_node):
        def _route(s):
            if s.get("error"):
                return "generate" if s["attempts"] < settings.max_retries else "fail"
            return next_node
        return _route

    g = StateGraph(State)
    for name, fn in [("input_guard", input_guard), ("generate", generate), ("sql_guard", sql_guard),
                     ("risk_check", risk_check), ("approval", approval), ("execute", execute),
                     ("summarize", summarize), ("fail", fail)]:
        g.add_node(name, fn)
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", after_input, ["generate", END])
    g.add_conditional_edges("generate", after_generate, ["sql_guard", END])
    g.add_conditional_edges("sql_guard", retry_or("risk_check"), ["risk_check", "generate", "fail"])
    g.add_conditional_edges("risk_check", after_risk, ["approval", "execute"])
    g.add_conditional_edges("approval", after_approval, ["execute", END])
    g.add_conditional_edges("execute", retry_or("summarize"), ["summarize", "generate", "fail"])
    g.add_edge("summarize", END)
    g.add_edge("fail", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())


# ---------------- public API ----------------
_graph = None


def _get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "run_name": "text2sql",
            "tags": ["text2sql", "pagila"], "metadata": {"model": settings.model}}


def _finish(graph, cfg: dict, thread_id: str) -> State:
    snap = graph.get_state(cfg)
    state = dict(snap.values)
    state["thread_id"] = thread_id
    state["llm_calls"] = counter.n
    if snap.next:  # paused at an interrupt, waiting for a human
        payload = next((i.value for t in snap.tasks for i in t.interrupts), {})
        state["status"] = "pending_approval"
        state["approval"] = payload
    return state


def run(question: str, thread_id: str | None = None, graph=None) -> State:
    graph = graph or _get_graph()
    thread_id = thread_id or uuid.uuid4().hex
    counter.n = 0
    cfg = _config(thread_id)
    graph.invoke({"question": question, "attempts": 0, "cache_hit": False}, cfg)
    return _finish(graph, cfg, thread_id)


def resume(thread_id: str, decision, graph=None) -> State:
    """decision: 'approve' | 'reject' (anything else is treated as reject)."""
    graph = graph or _get_graph()
    cfg = _config(thread_id)
    graph.invoke(Command(resume=decision), cfg)
    return _finish(graph, cfg, thread_id)