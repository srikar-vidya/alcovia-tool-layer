from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.authz import authenticate_caller
from app.errors import ErrorCode, ToolError
from app.store import DataStore
from app.tool_specs import TOOL_SPECS
from app.tools import TOOL_REGISTRY

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
ACTIONS_LOG_PATH = BASE_DIR / "actions_log.jsonl"

store = DataStore(data_dir=DATA_DIR, actions_log_path=ACTIONS_LOG_PATH)

app = FastAPI(
    title="Alcovia Assistant Tool Layer",
    version="1.0.0",
    description="Policy-enforced HTTP tool layer for Alcovia's teen, parent, and coach AI assistant.",
)


class ToolCallRequest(BaseModel):
    caller_id: Any = None
    role: Any = None
    args: dict[str, Any] = Field(default_factory=dict)


@app.exception_handler(ToolError)
async def tool_error_handler(_: Request, exc: ToolError) -> JSONResponse:
    return JSONResponse(status_code=200, content=exc.to_response())


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    err = ToolError(
        ErrorCode.INVALID_REQUEST,
        "Malformed request body. Expected JSON object with 'caller_id', 'role', and 'args' (object).",
    )
    return JSONResponse(status_code=200, content=err.to_response())


@app.get("/tools")
async def get_tools() -> dict[str, Any]:
    return {"tools": TOOL_SPECS}


@app.post("/tools/{tool_name}")
async def call_tool(tool_name: str, payload: ToolCallRequest) -> dict[str, Any]:
    handler = TOOL_REGISTRY.get(tool_name)
    if handler is None:
        raise ToolError(
            ErrorCode.NOT_FOUND,
            f"Unknown tool '{tool_name}'. Call GET /tools to see the available tools.",
        )

    caller = authenticate_caller(store, payload.caller_id, payload.role)
    data = handler(store, caller, payload.args or {})
    return {"ok": True, "data": data}


@app.post("/reset")
async def reset_state() -> dict[str, Any]:
    store.reset()
    return {"ok": True, "data": {"status": "reset"}}