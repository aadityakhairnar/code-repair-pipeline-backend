"""
Sandbox Node — shared code execution tool for all developer agents.

Node: sandbox_run
  A proper LangGraph tool node. Any agent that wants to run code sets
  state["sandbox_request"] = {"code": "...", "caller": "<node_name>"} and
  the conditional edge in graph.py routes here automatically.

  After execution:
    - state["sandbox_result"] is set with the raw output
    - state["sandbox_request"] is preserved so _route_after_sandbox can
      read the caller and route back to the correct agent

  The @traceable decorator makes every execution appear as a child tool
  span under the calling agent's node in LangSmith.
"""

from __future__ import annotations

from datetime import datetime, timezone

from langsmith import traceable
from langgraph.config import get_config

import sandbox as sandbox_module
from state import PipelineState


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@traceable(run_type="tool", name="run_code_in_sandbox")
async def _traced_execute_code(code: str) -> dict:
    return await sandbox_module.execute_code(code)


async def sandbox_run(state: PipelineState) -> dict:
    config = get_config()
    queue  = config["configurable"]["queue"]

    req    = state["sandbox_request"]
    code   = req["code"]
    caller = req["caller"]

    await queue.put({
        "type":      "tool_call",
        "agent":     caller,
        "tool":      "run_code_in_sandbox",
        "args":      {"code": code},
        "iteration": state["iteration"],
        "timestamp": _now(),
    })

    result = await _traced_execute_code(code)

    await queue.put({
        "type":      "tool_result",
        "agent":     caller,
        "tool":      "run_code_in_sandbox",
        "result":    result,
        "iteration": state["iteration"],
        "timestamp": _now(),
    })

    # Preserve sandbox_request — graph.py's _route_after_sandbox reads the
    # caller field to route back. The calling agent clears both fields when
    # it resumes in its second phase.
    return {"sandbox_result": result}
