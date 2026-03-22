"""
Sneha — QA Engineer.

Node: sneha_test
  ReAct pattern: one LLM call per node visit. The model decides what to test,
  whether the result satisfies it, and whether to probe further with edge cases.
  On each visit it sees all prior sandbox results accumulated in the prompt.

  Sandbox limit: 3 calls per QA cycle.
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
_NODE      = "sneha_test"
_MAX_CALLS = 3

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
        f"\nMost recent sandbox run result:\n"
        f"  passed:    {sandbox_result['passed']}\n"
        f"  exit_code: {sandbox_result['exit_code']}\n"
        f"  stdout:    {(sandbox_result['stdout'] or '')[:400]}\n"
        f"  stderr:    {(sandbox_result['stderr'] or '')[:400]}\n"
    )


def _action_instruction(calls: int) -> str:
    remaining = _MAX_CALLS - calls
    if remaining > 0:
        return (
            f"Sandbox option ({remaining} call(s) remaining): you may run code to test the patch.\n"
            "  sandbox_code should be complete runnable Python — include the patched function "
            "plus any test/assert calls you want to verify.\n"
            "  To run sandbox → set \"action\": \"run_sandbox\" and \"sandbox_code\": \"...\"\n"
            "  To give QA verdict → set \"action\": \"done\" and provide edge_case_concerns + qa_notes."
        )
    return "Sandbox limit reached. Set \"action\": \"done\" and provide your QA verdict."


async def sneha_test(state: PipelineState) -> dict:
    config       = get_config()
    queue        = config["configurable"]["queue"]
    patched_code = state.get("patched_code") or ""
    diagnosis    = state.get("diagnosis") or {}

    calls          = (state.get("agent_sandbox_calls") or {}).get(_NODE, 0)
    sandbox_result = state.get("sandbox_result")

    prompt = f"""You are the QA engineer on a code repair pipeline. Evaluate the patched code below.

Original problem: {diagnosis.get('summary', 'unknown')}

Patched code:
```python
{patched_code}
```
{_sandbox_evidence(sandbox_result)}
{_action_instruction(calls)}

edge_case_concerns: list of specific inputs or conditions the PATCHED code might still fail on
  (analyse the actual patched code — do not comment on the original bug). Empty list if none.
qa_notes: one-sentence overall verdict on the patch.

Response format:

When running sandbox:
{{"chat_message": "...", "action": "run_sandbox", "sandbox_code": "..."}}

When providing QA verdict:
{{"chat_message": "...", "action": "done", "edge_case_concerns": ["...", "..."], "qa_notes": "..."}}"""

    response = await _get_client().aio.models.generate_content(
        model=_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are Sneha, QA Engineer. Paranoid about edge cases. "
                "Respond only in the strict JSON format requested."
            ),
        ),
    )

    parsed = parse_llm_json(response.text or "")

    await queue.put({
        "type": "agent_chat", "agent": "Sneha",
        "message": parsed["chat_message"],
        "iteration": state["iteration"], "timestamp": _now(),
    })

    # ── LLM wants sandbox ─────────────────────────────────────────────────
    if parsed.get("action") == "run_sandbox":
        if calls < _MAX_CALLS:
            new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: calls + 1}
            return {
                "agent_sandbox_calls": new_calls,
                "sandbox_request":     {"code": parsed["sandbox_code"], "caller": _NODE},
                "sandbox_result":      None,  # clear so next visit reads fresh result
            }

        # Limit exhausted — force done
        await queue.put({
            "type": "agent_chat", "agent": "Sneha",
            "message": "Sandbox limit reached — submitting QA verdict with available results.",
            "iteration": state["iteration"], "timestamp": _now(),
        })
        force_prompt = (
            f"Sandbox limit reached. Provide your final QA verdict now.\n\n"
            f"Patched code:\n```python\n{patched_code}\n```\n"
            f"{_sandbox_evidence(sandbox_result)}"
            f"Original problem: {diagnosis.get('summary', 'unknown')}\n\n"
            f'Respond ONLY in the done format:\n'
            f'{{"chat_message":"...","action":"done","edge_case_concerns":[],"qa_notes":"..."}}'
        )
        force_resp = await _get_client().aio.models.generate_content(
            model=_MODEL,
            contents=force_prompt,
            config=types.GenerateContentConfig(
                system_instruction="You are Sneha, QA Engineer. Respond only in the strict JSON format requested.",
            ),
        )
        parsed = parse_llm_json(force_resp.text or "")

    # ── Done — emit agent_data and test_result ────────────────────────────
    final_result = sandbox_result or {}

    await queue.put({
        "type":    "agent_data",
        "agent":   "Sneha",
        "payload": {
            "passed":             final_result.get("passed"),
            "exit_code":          final_result.get("exit_code"),
            "stdout":             final_result.get("stdout"),
            "stderr":             final_result.get("stderr"),
            "edge_case_concerns": parsed.get("edge_case_concerns", []),
            "qa_notes":           parsed.get("qa_notes", ""),
        },
        "iteration": state["iteration"],
        "timestamp": _now(),
    })
    await queue.put({
        "type":      "test_result",
        "passed":    final_result.get("passed"),
        "stdout":    final_result.get("stdout"),
        "stderr":    final_result.get("stderr"),
        "exit_code": final_result.get("exit_code"),
        "iteration": state["iteration"],
        "timestamp": _now(),
    })

    new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: 0}
    return {
        "test_result":         final_result,
        "agent_sandbox_calls": new_calls,
        "sandbox_request":     None,
        "sandbox_result":      None,
    }
