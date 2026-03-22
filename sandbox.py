"""
Remote code execution via the Wandbox API.
No code ever runs locally — all execution is sandboxed.
"""

from __future__ import annotations

import httpx

WANDBOX_URL = "https://wandbox.org/api/compile.json"
COMPILER = "cpython-3.12.7"


async def execute_code(code: str) -> dict:
    """
    Execute Python code in the Wandbox sandbox.

    Returns:
        {
            "passed":    bool   — True if exit code is 0,
            "stdout":    str    — program stdout,
            "stderr":    str    — runtime + compiler errors combined,
            "exit_code": int    — process exit code,
        }
    """
    payload = {
        "code": code,
        "compiler": COMPILER,
        "stdin": "",
        "options": "",
        "compiler-option-raw": "",
        "runtime-option-raw": "",
        "save": False,
    }

    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.post(WANDBOX_URL, json=payload)
        response.raise_for_status()
        data = response.json()

    # Wandbox returns exit code as a string; guard against None / empty
    raw_status = data.get("status") or "1"
    exit_code = int(raw_status)

    stderr = (data.get("program_error") or "") + (data.get("compiler_error") or "")

    return {
        "passed": exit_code == 0,
        "stdout": data.get("program_output") or "",
        "stderr": stderr,
        "exit_code": exit_code,
    }
