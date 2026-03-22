"""
FastAPI entrypoint for the Autonomous Self-Healing Code Pipeline.

Endpoints:
  POST /repair  — Submit broken Python code.  Returns an SSE stream of events.
  POST /hint    — Send a mid-run message to Arjun.  Buffered until arjun_route.
  GET  /health  — Liveness probe.

SSE event types (all carry a "timestamp" field):
  run_started         — first event; carries run_id for use with /hint
  iteration_start     — signals the start of a new repair iteration
  agent_chat          — persona message from an agent (Slack-style)
  agent_data          — structured payload produced by an agent
  routing_decision    — Arjun's routing choice with reason
  tool_call           — Sneha invoking run_code_in_sandbox
  tool_result         — raw result returned by the sandbox
  test_result         — clean pass/fail summary
  hint_acknowledged   — Arjun's acknowledgement of a user hint
  pipeline_complete   — terminal: code is fixed; carries final_code
  pipeline_escalated  — terminal: hit iteration cap; carries best_code
  pipeline_error      — terminal: unexpected exception
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()  # must happen before any module that reads env vars is imported

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from typing import Optional

from graph import pipeline
from state import PipelineState


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

_ALLOWED_ORIGINS: set[str] = {
    o.strip()
    for o in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if o.strip()
}

app = FastAPI(title="Code Repair Pipeline", version="1.0.0")


@app.middleware("http")
async def enforce_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if not origin or origin not in _ALLOWED_ORIGINS:
        return JSONResponse(
            status_code=403,
            content={"detail": "Forbidden: origin not allowed."},
        )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Global stores (in-memory; one entry per active run)
# ---------------------------------------------------------------------------

_run_store:  dict[str, asyncio.Queue] = {}   # run_id → SSE event queue
_hint_store: dict[str, str]           = {}   # run_id → latest user hint


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class RepairRequest(BaseModel):
    code: str
    max_iterations: int = 5
    error_message: Optional[str] = None
    expected_behavior: Optional[str] = None


class HintRequest(BaseModel):
    run_id: str
    message: str


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _run_graph(run_id: str, initial_state: PipelineState, queue: asyncio.Queue) -> None:
    """Run the LangGraph pipeline in a background task, feeding events into the queue."""
    try:
        config = {
            "configurable": {
                "thread_id":  run_id,   # enables LangSmith thread tracking
                "run_id":     run_id,
                "queue":      queue,
                "hint_store": _hint_store,
            }
        }
        await pipeline.ainvoke(initial_state, config=config)
    except Exception as exc:
        await queue.put({
            "type":      "pipeline_error",
            "error":     str(exc),
            "run_id":    run_id,
            "timestamp": _now(),
        })


async def _sse_generator(run_id: str, queue: asyncio.Queue):
    """
    Async generator that reads events from the per-run queue and yields
    them as SSE-formatted strings.  Closes automatically on terminal events
    or a 3-minute inactivity timeout.
    """
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=180.0)
            except asyncio.TimeoutError:
                yield (
                    "data: "
                    + json.dumps({"type": "pipeline_error", "error": "Execution timeout", "run_id": run_id})
                    + "\n\n"
                )
                break

            yield f"data: {json.dumps(event)}\n\n"

            if event.get("type") in ("pipeline_complete", "pipeline_escalated", "pipeline_error"):
                break
    finally:
        _run_store.pop(run_id, None)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/repair")
async def repair(body: RepairRequest):
    """
    Submit broken Python code for autonomous repair.
    Returns a text/event-stream SSE response.
    The first event (run_started) carries the run_id needed for POST /hint.
    """
    run_id = str(uuid.uuid4())
    queue: asyncio.Queue = asyncio.Queue()
    _run_store[run_id] = queue

    initial_state: PipelineState = {
        "run_id":                 run_id,
        "original_code":          body.code,
        "error_message":          body.error_message,
        "expected_behavior":      body.expected_behavior,
        "user_hint":              None,
        "diagnosis":              None,
        "fix_strategies":         [],
        "current_strategy_index": 0,
        "patched_code":           None,
        "test_result":            None,
        "review":                 None,
        "iteration":              0,
        "max_iterations":         body.max_iterations,
        "status":                 "running",
        "routing":                None,
        "attempt_history":        [],
    }

    # Emit run_started before the background task so the frontend knows the run_id
    await queue.put({
        "type":      "run_started",
        "run_id":    run_id,
        "timestamp": _now(),
    })

    asyncio.create_task(_run_graph(run_id, initial_state, queue))

    return StreamingResponse(
        _sse_generator(run_id, queue),
        media_type="text/event-stream",
        headers={
            "X-Run-ID":      run_id,
            "Cache-Control": "no-cache",
            "Connection":    "keep-alive",
            "X-Accel-Buffering": "no",   # disable Nginx buffering if behind a proxy
        },
    )


@app.post("/hint")
async def hint(body: HintRequest):
    """
    Send a message to Arjun mid-execution.
    The hint is buffered and consumed the next time arjun_route runs.
    Only the most recent hint is kept (earlier ones are overwritten).
    """
    if body.run_id not in _run_store:
        return {
            "status":  "error",
            "message": "Run not found or already complete.",
        }

    _hint_store[body.run_id] = body.message
    return {
        "status":  "ok",
        "message": "Hint received. Arjun will factor it into the next routing decision.",
    }


@app.get("/health")
async def health():
    return {
        "status":      "ok",
        "active_runs": len(_run_store),
    }
