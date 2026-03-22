"""
Vikram — Code Reviewer.

Node: vikram_review
  ReAct pattern: one LLM call per node visit. The model decides for itself
  whether to run the patch independently before reviewing, or whether
  Sneha's test result is sufficient evidence.

  Sandbox limit: 2 calls per review cycle.
  Graceful exhaustion: if the LLM still requests sandbox after the limit,
    a corrective call forces the done-format response and notifies the team.

  Verdict: approve | retry_same | retry_different | rediagnose
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from google import genai
from google.genai import types
from langgraph.config import get_config

from state import PipelineState, parse_llm_json

_MODEL     = "gemini-3.1-flash-lite-preview"
_NODE      = "vikram_review"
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
        f"\nYour own sandbox run result:\n"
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
            "yourself before rendering a verdict.\n"
            "  To run sandbox → set \"action\": \"run_sandbox\" and \"sandbox_code\": \"...\"\n"
            "  To review now → set \"action\": \"done\" and provide verdict + quality_score + notes + specific_issues."
        )
    return "Sandbox limit reached. Set \"action\": \"done\" and provide your verdict."


async def vikram_review(state: PipelineState) -> dict:
    config       = get_config()
    queue        = config["configurable"]["queue"]
    patched_code = state.get("patched_code") or ""
    test_result  = state.get("test_result") or {}
    diagnosis    = state.get("diagnosis") or {}

    calls          = (state.get("agent_sandbox_calls") or {}).get(_NODE, 0)
    sandbox_result = state.get("sandbox_result")

    prompt = f"""Review the patched code. Sneha's test result is below. You may also run it yourself.

Original broken code:
```python
{state['original_code']}
```

Rohan's patched code:
```python
{patched_code}
```

Sneha's formal test result:
- Passed:    {test_result.get('passed', False)}
- stdout:    {(test_result.get('stdout') or '')[:300]}
- stderr:    {(test_result.get('stderr') or '')[:300]}
- Exit code: {test_result.get('exit_code', 1)}

Original diagnosis:
- Error type: {diagnosis.get('error_type', 'unknown')}
- Root cause: {diagnosis.get('root_cause', 'unknown')}
{_sandbox_evidence(sandbox_result)}
{_action_instruction(calls)}

Evaluate:
1. Does it fix the root cause, or just mask it?
2. Are new bugs introduced?
3. Will edge cases break it?
4. Code quality acceptable?

Verdict options:
- "approve"          — correct and ready to ship (quality_score must be 7+)
- "retry_same"       — same strategy, minor tweak needed
- "retry_different"  — strategy is fundamentally wrong; try another
- "rediagnose"       — the whole diagnosis was wrong; start over

Response format:

When running sandbox:
{{"chat_message": "...", "action": "run_sandbox", "sandbox_code": "..."}}

When providing verdict:
{{
  "chat_message":    "...",
  "action":          "done",
  "verdict":         "<approve|retry_same|retry_different|rediagnose>",
  "quality_score":   <1-10>,
  "notes":           "...",
  "specific_issues": ["...", "..."]
}}

chat_message: 1–2 sentences, pedantic, first person, Slack-style."""

    response = await _get_client().aio.models.generate_content(
        model=_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are Vikram, Code Reviewer. Pedantic and thorough — you catch everything. "
                "Respond only in the strict JSON format requested."
            ),
        ),
    )

    parsed = parse_llm_json(response.text or "")

    await queue.put({
        "type": "agent_chat", "agent": "Vikram",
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
            }

        # Limit exhausted — force done
        await queue.put({
            "type": "agent_chat", "agent": "Vikram",
            "message": "Sandbox limit reached — rendering verdict with available evidence.",
            "iteration": state["iteration"], "timestamp": _now(),
        })
        force_prompt = (
            f"Sandbox limit reached. Render your final verdict now.\n\n"
            f"Patched code:\n```python\n{patched_code}\n```\n"
            f"Sneha's test: passed={test_result.get('passed')}, "
            f"stderr={((test_result.get('stderr') or '')[:200])!r}\n"
            f"{_sandbox_evidence(sandbox_result)}"
            f'Respond ONLY in the done format:\n'
            f'{{"chat_message":"...","action":"done","verdict":"<approve|retry_same|retry_different|rediagnose>","quality_score":0,"notes":"...","specific_issues":[]}}'
        )
        force_resp = await _get_client().aio.models.generate_content(
            model=_MODEL,
            contents=force_prompt,
            config=types.GenerateContentConfig(
                system_instruction="You are Vikram, Code Reviewer. Respond only in the strict JSON format requested.",
            ),
        )
        parsed = parse_llm_json(force_resp.text or "")

    # ── Done — emit agent_data ────────────────────────────────────────────
    review_payload = {
        "verdict":         parsed.get("verdict", "retry_different"),
        "quality_score":   parsed.get("quality_score", 0),
        "notes":           parsed.get("notes", ""),
        "specific_issues": parsed.get("specific_issues", []),
    }

    await queue.put({
        "type": "agent_data", "agent": "Vikram",
        "payload": review_payload,
        "iteration": state["iteration"], "timestamp": _now(),
    })

    new_calls = {**(state.get("agent_sandbox_calls") or {}), _NODE: 0}
    return {
        "review":              review_payload,
        "agent_sandbox_calls": new_calls,
        "sandbox_request":     None,
        "sandbox_result":      None,
    }
