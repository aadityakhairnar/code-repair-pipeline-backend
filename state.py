"""
Shared state schema and helpers for the Code Repair Pipeline.
"""

from __future__ import annotations

import json
from typing import Optional, TypedDict


# ---------------------------------------------------------------------------
# Typed state — passed between every LangGraph node
# ---------------------------------------------------------------------------

class PipelineState(TypedDict):
    # ── Inputs ────────────────────────────────────────────────────────────
    run_id: str
    original_code: str
    error_message: Optional[str]      # error the user is seeing (from /repair body)
    expected_behavior: Optional[str]  # what the code should do (from /repair body)
    user_hint: Optional[str]          # injected mid-run via POST /hint

    # ── Priya's outputs ───────────────────────────────────────────────────
    diagnosis: Optional[dict]         # {error_type, root_cause, summary, affected_lines}
    fix_strategies: list              # [{id, approach, rationale, priority}, ...]
    current_strategy_index: int       # which strategy Rohan is currently attempting

    # ── Rohan's output ────────────────────────────────────────────────────
    patched_code: Optional[str]

    # ── Sneha's output ────────────────────────────────────────────────────
    test_result: Optional[dict]       # {passed, stdout, stderr, exit_code}

    # ── Vikram's output ───────────────────────────────────────────────────
    review: Optional[dict]            # {verdict, quality_score, notes, specific_issues}

    # ── Shared sandbox (Priya, Rohan, Sneha, Vikram) ──────────────────────
    sandbox_request: Optional[dict]   # {"code": str, "caller": str} — set by agent, cleared after use
    sandbox_result: Optional[dict]    # {"passed": bool, "stdout": str, "stderr": str, "exit_code": int}
    agent_sandbox_calls: Optional[dict]  # {node_name: call_count} — tracks per-agent sandbox usage

    # ── Loop control ──────────────────────────────────────────────────────
    iteration: int
    max_iterations: int
    status: str                       # "running" | "fixed" | "escalated"
    routing: Optional[str]            # "fixed"|"escalated"|"retry_same"|"retry_different"|"rediagnose"

    # ── Full attempt history (for rediagnosis context) ────────────────────
    attempt_history: list             # [{iteration, strategy_index, strategy,
                                      #   patched_code, test_result, review}]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_llm_json(text: str) -> dict:
    """
    Extract and parse JSON from an LLM response.
    Handles responses wrapped in markdown code fences.
    """
    text = text.strip()
    if "```json" in text:
        text = text.split("```json")[1].split("```")[0].strip()
    elif "```" in text:
        text = text.split("```")[1].split("```")[0].strip()
    return json.loads(text)
