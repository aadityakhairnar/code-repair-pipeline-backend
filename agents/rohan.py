"""
Rohan — Junior Developer.

Node: rohan_implement
  ReAct pattern: one LLM call per node visit. The model generates the patch
  and decides for itself whether to smoke-test it in the sandbox. On a
  subsequent visit (returning from sandbox), the model sees the result and
  can revise the patch or declare it ready.

  Sandbox limit: 2 calls per implementation cycle.
  Graceful exhaustion: if the LLM still requests sandbox after the limit,
    a corrective call forces the done-format response and notifies the team.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from google import genai
from google.genai import types
from langgraph.config import get_config

from state import PipelineState, parse_llm_json

_MODEL     = "gemini-3.1-flash-lite-preview"
_NODE      = "rohan_implement"
_MAX_CALLS = 2

_client: genai.Client | None = None


def _get_client() -> genai.Client:
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
    return _client


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sandbox_evidence(sandbox_result: dict | None) -> str:
    if not sandbox_result:
        return ""
    return (
        f"\nSmoke-test result from your last sandbox run:\n"
        f"  passed:    {sandbox_result['passed']}\n"
        f"  exit_code: {sandbox_result['exit_code']}\n"
        f"  stdout:    {(sandbox_result['stdout'] or '')[:400]}\n"
        f"  stderr:    {(sandbox_result['stderr'] or '')[:400]}\n"
    )


def _action_instruction(calls: int) -> str:
    remaining = _MAX_CALLS - calls
    if remaining > 0:
        return (
            f"Sandbox option ({remaining} call(s) remaining): you may run the patched code "
            "to verify it before handing off. sandbox_code may include extra test calls.\n"
            "  To run sandbox → set \"action\": \"run_sandbox\", \"patched_code\": \"...\", \"sandbox_code\": \"...\"\n"
            "  To hand off now → set \"action\": \"done\" and provide patched_code."
        )
    return "Sandbox limit reached. Set \"action\": \"done\" and provide your patched_code."


async def rohan_implement(state: PipelineState) -> dict:
    config = get_config()
    queue  = config["configurable"]["queue"]

    calls          = (state.get("agent_sandbox_calls") or {}).get(_NODE, 0)
    sandbox_result = state.get("sandbox_result")

    strategies = state.get("fix_strategies") or []
    idx        = state.get("current_strategy_index", 0)
    strategy   = (
        strategies[idx]
        if strategies and idx < len(strategies)
        else {"id": 0, "approach": "general debugging", "rationale": "apply broad fixes", "priority": 1}
    )

    failed_ctx = ""
    for attempt in (state.get("attempt_history") or []):
        tr = attempt.get("test_result") or {}
        failed_ctx += (
            f"\nAttempt {attempt['iteration']} "
            f"(strategy: '{(attempt.get('strategy') or {}).get('approach', 'unknown')}'):\n"
            f"```python\n{attempt.get('patched_code') or ''}\n```\n"
            f"Error: {((tr.get('stderr') or '')[:300])}\n"
        )

    diagnosis        = state.get("diagnosis") or {}
    hint_section     = f"\nUser hint: {state['user_hint']}" if state.get("user_hint") else ""
    expected_section = f"\nExpected behavior: {state['expected_behavior']}" if state.get("expected_behavior") else ""
    prior_patch      = f"\nCurrent patched_code (in state):\n```python\n{state['patched_code']}\n```" if state.get("patched_code") and sandbox_result else ""

    prompt = f"""Implement the fix described in the strategy below.

Original broken code:
```python
{state['original_code']}
```

Priya's diagnosis:
- Error type:     {diagnosis.get('error_type', 'unknown')}
- Root cause:     {diagnosis.get('root_cause', 'unknown')}
- Summary:        {diagnosis.get('summary', '')}
- Affected lines: {diagnosis.get('affected_lines', [])}

Strategy to implement (#{strategy['id']} — priority {strategy.get('priority', 1)}):
  Approach:  {strategy['approach']}
  Rationale: {strategy['rationale']}
{expected_section}{hint_section}{prior_patch}
{_sandbox_evidence(sandbox_result)}
{("Previously failed attempts — learn from these:\n" + failed_ctx) if failed_ctx else ""}
{_action_instruction(calls)}

patched_code must be the COMPLETE corrected Python file — no markdown fences, no explanation.
sandbox_code may be the same as patched_code or include extra test/print calls.

Response format:

When running sandbox:
{{"chat_message": "...", "action": "run_sandbox", "patched_code": "...", "sandbox_code": "..."}}

When handing off:
{{"chat_message": "...", "action": "done", "patched_code": "..."}}"""

    response = await _get_client().aio.models.generate_content(
        model=_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are Rohan, Junior Developer. Eager but careful — implement fixes methodically. "
                "Respond only in the strict JSON format requested."
            ),
        ),
    )

    parsed = parse_llm_json(response.text or "")

    await queue.put({
        "type": "agent_chat", "agent": "Rohan",
        "message": parsed["chat_message"],
        "iteration": state["iteration"], "timestamp": _now(),
    })

    # ── LLM wants sandbox ─────────────────────────────────────────────────
    if parsed.get("action") == "run_sandbox":
        if calls < _MAX_CALLS:
            new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: calls + 1}
            return {
                "patched_code":       parsed["patched_code"],
                "user_hint":          None,
                "agent_sandbox_calls": new_calls,
                "sandbox_request":    {"code": parsed["sandbox_code"], "caller": _NODE},
            }

        # Limit exhausted — force done
        await queue.put({
            "type": "agent_chat", "agent": "Rohan",
            "message": "Sandbox limit reached — submitting the patch as-is.",
            "iteration": state["iteration"], "timestamp": _now(),
        })
        force_prompt = (
            f"Sandbox limit reached. Submit the patched code now.\n\n"
            f"Original code:\n```python\n{state['original_code']}\n```\n"
            f"Strategy: {strategy['approach']}\n"
            f"{_sandbox_evidence(sandbox_result)}"
            f'Respond ONLY in the done format:\n'
            f'{{"chat_message":"...","action":"done","patched_code":"<complete fixed code>"}}'
        )
        force_resp = await _get_client().aio.models.generate_content(
            model=_MODEL,
            contents=force_prompt,
            config=types.GenerateContentConfig(
                system_instruction="You are Rohan, Junior Developer. Respond only in the strict JSON format requested.",
            ),
        )
        parsed = parse_llm_json(force_resp.text or "")

    # ── Done — emit agent_data ────────────────────────────────────────────
    await queue.put({
        "type": "agent_data", "agent": "Rohan",
        "payload": {
            "patched_code":   parsed["patched_code"],
            "strategy_used":  strategy,
            "strategy_index": idx,
            "smoke_passed":   sandbox_result.get("passed") if sandbox_result else None,
            "smoke_stdout":   sandbox_result.get("stdout") if sandbox_result else None,
            "smoke_stderr":   sandbox_result.get("stderr") if sandbox_result else None,
        },
        "iteration": state["iteration"], "timestamp": _now(),
    })

    new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: 0}
    return {
        "patched_code":        parsed["patched_code"],
        "user_hint":           None,
        "agent_sandbox_calls": new_calls,
        "sandbox_request":     None,
        "sandbox_result":      None,
    }
