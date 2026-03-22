"""
Priya — Senior Developer.

Node: priya_diagnose
  ReAct pattern: one LLM call per node visit. The model sees all available
  context (including any prior sandbox result) and decides for itself whether
  to run the sandbox or produce the final diagnosis.

  Sandbox limit: 2 calls per diagnosis cycle.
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
_NODE      = "priya_diagnose"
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
        f"\nPrevious sandbox run result:\n"
        f"  passed:    {sandbox_result['passed']}\n"
        f"  exit_code: {sandbox_result['exit_code']}\n"
        f"  stdout:    {(sandbox_result['stdout'] or '')[:400]}\n"
        f"  stderr:    {(sandbox_result['stderr'] or '')[:400]}\n"
    )


def _action_instruction(calls: int) -> str:
    remaining = _MAX_CALLS - calls
    if remaining > 0:
        return (
            f"Sandbox option ({remaining} call(s) remaining): you may run the original "
            "code to observe the actual runtime error.\n"
            "  To run sandbox → set \"action\": \"run_sandbox\" and \"sandbox_code\": \"<complete runnable Python>\"\n"
            "  To diagnose now → set \"action\": \"done\" and provide diagnosis + fix_strategies."
        )
    return "Sandbox limit reached. Set \"action\": \"done\" and provide your diagnosis."


async def priya_diagnose(state: PipelineState) -> dict:
    config = get_config()
    queue  = config["configurable"]["queue"]

    calls          = (state.get("agent_sandbox_calls") or {}).get(_NODE, 0)
    sandbox_result = state.get("sandbox_result")
    attempt_history = state.get("attempt_history") or []

    history_ctx = ""
    for attempt in attempt_history:
        tr = attempt.get("test_result") or {}
        rv = attempt.get("review") or {}
        st = attempt.get("strategy") or {}
        history_ctx += (
            f"\nAttempt {attempt['iteration']}: strategy='{st.get('approach', 'unknown')}'\n"
            f"  passed={tr.get('passed')} | stderr={((tr.get('stderr') or '')[:200])!r}\n"
            f"  review={((rv.get('notes') or '')[:200])!r}\n"
        )

    error_section    = f"\nError the user sees:\n{state['error_message']}" if state.get("error_message") else ""
    expected_section = f"\nExpected behavior:\n{state['expected_behavior']}" if state.get("expected_behavior") else ""
    hint_section     = f"\nUser hint: {state['user_hint']}" if state.get("user_hint") else ""
    history_section  = f"\nPrevious failed attempts:{history_ctx}" if history_ctx else ""

    prompt = f"""Analyze the broken Python code and determine what is wrong.
{error_section}{expected_section}{_sandbox_evidence(sandbox_result)}{hint_section}{history_section}

Code:
```python
{state['original_code']}
```

{_action_instruction(calls)}

If rediagnosing after failures, do NOT suggest strategies already tried.

Response format:

When running sandbox:
{{"chat_message": "...", "action": "run_sandbox", "sandbox_code": "..."}}

When providing diagnosis:
{{
  "chat_message": "...",
  "action": "done",
  "diagnosis": {{"error_type": "...", "root_cause": "...", "summary": "...", "affected_lines": [1]}},
  "fix_strategies": [
    {{"id": 1, "approach": "...", "rationale": "...", "priority": 1}},
    {{"id": 2, "approach": "...", "rationale": "...", "priority": 2}}
  ]
}}"""

    response = await _get_client().aio.models.generate_content(
        model=_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are Priya, Senior Developer. Sharp and direct — no fluff. "
                "Respond only in the strict JSON format requested."
            ),
        ),
    )

    parsed = parse_llm_json(response.text or "")

    await queue.put({
        "type": "agent_chat", "agent": "Priya",
        "message": parsed["chat_message"],
        "iteration": state["iteration"], "timestamp": _now(),
    })

    # ── LLM wants sandbox ─────────────────────────────────────────────────
    if parsed.get("action") == "run_sandbox":
        if calls < _MAX_CALLS:
            new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: calls + 1}
            return {
                "agent_sandbox_calls": new_calls,
                "sandbox_request": {"code": parsed["sandbox_code"], "caller": _NODE},
            }

        # Limit exhausted — LLM still asked for sandbox: force done
        await queue.put({
            "type": "agent_chat", "agent": "Priya",
            "message": "Sandbox limit reached — diagnosing with the context I have.",
            "iteration": state["iteration"], "timestamp": _now(),
        })
        force_prompt = (
            f"Sandbox limit reached. Using all available context, provide your final diagnosis now.\n\n"
            f"Code:\n```python\n{state['original_code']}\n```\n"
            f"{_sandbox_evidence(sandbox_result)}"
            f"Respond ONLY in the 'done' format:\n"
            f'{{"chat_message":"...","action":"done","diagnosis":{{"error_type":"...","root_cause":"...","summary":"...","affected_lines":[]}},"fix_strategies":[{{"id":1,"approach":"...","rationale":"...","priority":1}}]}}'
        )
        force_resp = await _get_client().aio.models.generate_content(
            model=_MODEL,
            contents=force_prompt,
            config=types.GenerateContentConfig(
                system_instruction="You are Priya, Senior Developer. Respond only in the strict JSON format requested.",
            ),
        )
        parsed = parse_llm_json(force_resp.text or "")

    # ── Done — emit agent_data ────────────────────────────────────────────
    await queue.put({
        "type": "agent_data", "agent": "Priya",
        "payload": {
            "diagnosis":      parsed["diagnosis"],
            "fix_strategies": parsed["fix_strategies"],
        },
        "iteration": state["iteration"], "timestamp": _now(),
    })

    new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: 0}
    return {
        "diagnosis":              parsed["diagnosis"],
        "fix_strategies":         parsed["fix_strategies"],
        "current_strategy_index": 0,
        "user_hint":              None,
        "agent_sandbox_calls":    new_calls,
        "sandbox_request":        None,
        "sandbox_result":         None,
    }
