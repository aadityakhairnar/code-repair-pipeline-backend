"""
LangGraph pipeline definition.

Topology
--------
sandbox_run is a shared tool node, not an agent. Any agent that wants to
execute code sets state["sandbox_request"] and the conditional edge after
that agent routes here. After execution, sandbox_run routes back to the
calling agent via _route_after_sandbox.

    arjun_init
        │
        ▼
    priya_diagnose ⇄ sandbox_run   (phase 1: run original code to see real error)
        │                           (skipped on rediagnosis)
        ▼
    rohan_implement ⇄ sandbox_run  (phase 1: smoke-test the patch before hand-off)
        │
        ▼
    sneha_test ⇄ sandbox_run       (round 1: run patch; round 2: optional edge cases)
        │
        ▼
    vikram_review ⇄ sandbox_run    (phase 1: independent verification before review)
        │
        ▼
    arjun_route
        │
        ├─ fixed / escalated  → END
        ├─ retry_same         → rohan_implement
        ├─ retry_different    → rohan_implement
        └─ rediagnose         → priya_diagnose

Each ⇄ represents a conditional edge pair:
    agent → (sandbox_request set?) → sandbox_run → agent (phase 2)
                                  ↘ next agent  (no sandbox needed)
"""

from __future__ import annotations

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from agents.arjun        import arjun_init, arjun_route
from agents.priya        import priya_diagnose
from agents.rohan        import rohan_implement
from agents.sandbox_node import sandbox_run
from agents.sneha        import sneha_test
from agents.vikram       import vikram_review
from state               import PipelineState


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------

def _route_after_priya(state: PipelineState) -> str:
    return "sandbox_run" if state.get("sandbox_request") else "rohan_implement"


def _route_after_rohan(state: PipelineState) -> str:
    return "sandbox_run" if state.get("sandbox_request") else "sneha_test"


def _route_after_sneha(state: PipelineState) -> str:
    return "sandbox_run" if state.get("sandbox_request") else "vikram_review"


def _route_after_vikram(state: PipelineState) -> str:
    return "sandbox_run" if state.get("sandbox_request") else "arjun_route"


def _route_after_sandbox(state: PipelineState) -> str:
    """Route back to whichever agent submitted this sandbox request."""
    return (state.get("sandbox_request") or {}).get("caller", "sneha_test")


def _route_after_arjun(state: PipelineState) -> str:
    return state.get("routing", "rediagnose")


# ---------------------------------------------------------------------------
# Graph assembly
# ---------------------------------------------------------------------------

def build_graph():
    builder = StateGraph(PipelineState)

    # ── Nodes ──────────────────────────────────────────────────────────────
    builder.add_node("arjun_init",      arjun_init)
    builder.add_node("priya_diagnose",  priya_diagnose)
    builder.add_node("rohan_implement", rohan_implement)
    builder.add_node("sneha_test",      sneha_test)
    builder.add_node("vikram_review",   vikram_review)
    builder.add_node("arjun_route",     arjun_route)
    builder.add_node("sandbox_run",     sandbox_run)

    # ── Entry point ────────────────────────────────────────────────────────
    builder.set_entry_point("arjun_init")

    # ── arjun_init always goes to priya_diagnose ───────────────────────────
    builder.add_edge("arjun_init", "priya_diagnose")

    # ── Each agent: either dive into sandbox or advance ────────────────────
    builder.add_conditional_edges(
        "priya_diagnose", _route_after_priya,
        {"sandbox_run": "sandbox_run", "rohan_implement": "rohan_implement"},
    )
    builder.add_conditional_edges(
        "rohan_implement", _route_after_rohan,
        {"sandbox_run": "sandbox_run", "sneha_test": "sneha_test"},
    )
    builder.add_conditional_edges(
        "sneha_test", _route_after_sneha,
        {"sandbox_run": "sandbox_run", "vikram_review": "vikram_review"},
    )
    builder.add_conditional_edges(
        "vikram_review", _route_after_vikram,
        {"sandbox_run": "sandbox_run", "arjun_route": "arjun_route"},
    )

    # ── sandbox_run routes back to whoever called it ───────────────────────
    builder.add_conditional_edges(
        "sandbox_run", _route_after_sandbox,
        {
            "priya_diagnose":  "priya_diagnose",
            "rohan_implement": "rohan_implement",
            "sneha_test":      "sneha_test",
            "vikram_review":   "vikram_review",
        },
    )

    # ── arjun_route decides the iteration fate ─────────────────────────────
    builder.add_conditional_edges(
        "arjun_route", _route_after_arjun,
        {
            "fixed":           END,
            "escalated":       END,
            "retry_same":      "rohan_implement",
            "retry_different": "rohan_implement",
            "rediagnose":      "priya_diagnose",
        },
    )

    return builder.compile(checkpointer=MemorySaver())


pipeline = build_graph()
