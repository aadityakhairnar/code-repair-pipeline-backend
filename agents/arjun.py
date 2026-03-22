"""
Arjun — Engineering Manager.

Nodes:
  arjun_init   — Kicks off the pipeline. Greets the team, emits iteration_start.
  arjun_route  — After every test+review cycle: picks up user hints, records the
                 attempt, decides routing (retry_same | retry_different |
                 rediagnose | fixed | escalated).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from google import genai
from google.genai import types
from langgraph.config import get_config

from state import PipelineState, parse_llm_json

_MODEL = "gemini-3.1-flash-lite-preview"

# Lazy client — instantiated on first call after load_dotenv() has run in main.py
_client: genai.Client | None = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    return _client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _generate(system: str, user: str) -> str:
    """Single-turn text generation helper."""
    response = await _get_client().aio.models.generate_content(
        model=_MODEL,
        contents=user,
        config=types.GenerateContentConfig(system_instruction=system),
    )
    return response.text or ""


# ---------------------------------------------------------------------------
# arjun_init
# ---------------------------------------------------------------------------

async def arjun_init(state: PipelineState) -> dict:
    config = get_config()
    queue  = config["configurable"]["queue"]

    await queue.put({
        "type":           "iteration_start",
        "iteration":      1,
        "max_iterations": state["max_iterations"],
        "timestamp":      _now(),
    })

    message = await _generate(
        system=(
            "You are Arjun, Engineering Manager. "
            "You coordinate a team of AI agents that repair broken Python code. "
            "You are confident, direct, and keep things moving."
        ),
        user=(
            "A user just submitted broken Python code for repair. "
            "Greet the team in your natural persona — short, Slack-style, first person. "
            "Announce you're kicking off the repair pipeline. Under 2 sentences.\n\n"
            f"Code submitted:\n```python\n{state['original_code']}\n```"
        ),
    )

    await queue.put({
        "type":      "agent_chat",
        "agent":     "Arjun",
        "message":   message.strip(),
        "iteration": 1,
        "timestamp": _now(),
    })

    return {"iteration": 1, "status": "running"}


# ---------------------------------------------------------------------------
# arjun_route
# ---------------------------------------------------------------------------

async def arjun_route(state: PipelineState) -> dict:
    config     = get_config()
    queue      = config["configurable"]["queue"]
    hint_store = config["configurable"]["hint_store"]
    run_id     = config["configurable"]["run_id"]

    # ── 1. Pick up any mid-run hint ──────────────────────────────────────
    user_hint = hint_store.pop(run_id, None)
    if user_hint:
        ack = await _generate(
            system="You are Arjun, Engineering Manager. Respond in Slack style.",
            user=(
                f"A user sent a mid-run hint: '{user_hint}'. "
                "Acknowledge it in 1 sentence, first person. "
                "Say you'll factor it into the next decision."
            ),
        )
        await queue.put({
            "type":      "hint_acknowledged",
            "agent":     "Arjun",
            "message":   ack.strip(),
            "hint":      user_hint,
            "iteration": state["iteration"],
            "timestamp": _now(),
        })

    # ── 2. Record this cycle's attempt ───────────────────────────────────
    strategies = state.get("fix_strategies") or []
    idx        = state.get("current_strategy_index", 0)
    current_strategy = strategies[idx] if strategies and idx < len(strategies) else None

    new_attempt = {
        "iteration":      state["iteration"],
        "strategy_index": idx,
        "strategy":       current_strategy,
        "patched_code":   state.get("patched_code"),
        "test_result":    state.get("test_result"),
        "review":         state.get("review"),
    }
    attempt_history = (state.get("attempt_history") or []) + [new_attempt]

    # ── 3. Hard cap ──────────────────────────────────────────────────────
    if len(attempt_history) >= state["max_iterations"]:
        best = max(
            attempt_history,
            key=lambda a: (a.get("review") or {}).get("quality_score", 0),
        )
        await queue.put({
            "type":      "agent_chat",
            "agent":     "Arjun",
            "message":   f"We've hit the {state['max_iterations']}-iteration cap. Escalating with our best attempt.",
            "iteration": state["iteration"],
            "timestamp": _now(),
        })
        await queue.put({
            "type":            "pipeline_escalated",
            "status":          "escalated",
            "run_id":          run_id,
            "reason":          f"Reached maximum iterations ({state['max_iterations']})",
            "best_code":       (best or {}).get("patched_code") or state.get("original_code"),
            "attempt_history": attempt_history,
            "timestamp":       _now(),
        })
        return {
            "routing":         "escalated",
            "status":          "escalated",
            "attempt_history": attempt_history,
            "user_hint":       user_hint,
        }

    # ── 4. Approved ──────────────────────────────────────────────────────
    review = state.get("review") or {}
    if review.get("verdict") == "approve":
        await queue.put({
            "type":      "agent_chat",
            "agent":     "Arjun",
            "message":   "Vikram gave the green light. Shipping the fix.",
            "iteration": state["iteration"],
            "timestamp": _now(),
        })
        await queue.put({
            "type":             "pipeline_complete",
            "status":           "fixed",
            "run_id":           run_id,
            "final_code":       state.get("patched_code"),
            "total_iterations": state["iteration"],
            "timestamp":        _now(),
        })
        return {
            "routing":         "fixed",
            "status":          "fixed",
            "attempt_history": attempt_history,
            "user_hint":       user_hint,
        }

    # ── 5. LLM routing decision ──────────────────────────────────────────
    strategies_remaining = len(strategies) - idx - 1
    test_result = state.get("test_result") or {}

    routing_prompt = f"""You are Arjun, Engineering Manager orchestrating a Python code repair pipeline.

Situation:
- Iteration: {state['iteration']} of {state['max_iterations']}
- Vikram's verdict: {review.get('verdict', 'N/A')}
- Vikram's notes: {review.get('notes', 'N/A')}
- Quality score: {review.get('quality_score', 0)}/10
- Test passed: {test_result.get('passed', False)}
- Test stderr: {(test_result.get('stderr') or '')[:300]}
- Strategies remaining (untried): {strategies_remaining}
{f"- User hint: {user_hint}" if user_hint else ""}

Routing options:
- "retry_same"      — same strategy again (only if hint changes things or test was very close)
- "retry_different" — next strategy (only valid when strategies_remaining > 0)
- "rediagnose"      — send back to Priya for full rediagnosis (strategies exhausted or fundamentally wrong approach)

Respond in strict JSON only:
{{"routing": "<retry_same|retry_different|rediagnose>", "reason": "<one sentence>", "message": "<your Slack-style message>"}}"""

    raw = await _generate(
        system="You are Arjun, Engineering Manager. Respond only in the JSON format requested.",
        user=routing_prompt,
    )
    parsed  = parse_llm_json(raw)
    routing = parsed.get("routing", "rediagnose")
    reason  = parsed.get("reason", "")
    message = parsed.get("message", "Moving on.")

    if routing == "retry_different" and strategies_remaining <= 0:
        routing = "rediagnose"
        reason  = "No more strategies — rediagnosing."

    new_strategy_index = idx + 1 if routing == "retry_different" else idx
    new_iteration      = state["iteration"] + 1

    await queue.put({
        "type": "agent_chat", "agent": "Arjun",
        "message": message, "iteration": state["iteration"], "timestamp": _now(),
    })
    await queue.put({
        "type": "routing_decision", "agent": "Arjun",
        "decision": routing, "reason": reason,
        "iteration": state["iteration"], "timestamp": _now(),
    })
    await queue.put({
        "type": "iteration_start",
        "iteration": new_iteration, "max_iterations": state["max_iterations"],
        "timestamp": _now(),
    })

    return {
        "routing":                routing,
        "current_strategy_index": new_strategy_index,
        "iteration":              new_iteration,
        "attempt_history":        attempt_history,
        "user_hint":              user_hint,
    }
