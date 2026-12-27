"""Streamable HTTP MCP endpoint exposing real task tools to the AgentRing voice AI."""

import json
import uuid

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from database.session import get_db
from services.voice_agent import VoiceSessionHandler

router = APIRouter(tags=["mcp"])

MCP_TOOLS = [
    {
        "name": "reschedule_task",
        "description": (
            "Reschedule a task and its reminder in the JARVIS database and scheduler. "
            "Supports Tamil, English, and Tanglish date/time expressions in Asia/Kolkata (IST). "
            "Only report success to the user if this tool returns success=true."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "Database ID of the task to reschedule."},
                "new_time_text": {
                    "type": "string",
                    "description": "Requested new date/time in Tamil, English, or Tanglish (e.g. 'after 1 hour', 'tomorrow 9 AM', 'naalaiku 8 mani').",
                },
            },
            "required": ["task_id", "new_time_text"],
        },
    },
    {
        "name": "complete_task",
        "description": "Mark a task as completed in the JARVIS database and cancel its pending reminder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "Database ID of the task to complete."},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "cancel_task",
        "description": "Cancel a task in the JARVIS database and cancel its pending reminder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "integer", "description": "Database ID of the task to cancel."},
            },
            "required": ["task_id"],
        },
    },
]


@router.post("/mcp")
async def mcp_endpoint(request: Request, db: Session = Depends(get_db)):
    """Handle JSON-RPC 2.0 MCP requests from AgentRing voice sessions."""
    body = await request.json()
    session_id = request.headers.get("mcp-session-id") or uuid.uuid4().hex
    method = body.get("method")
    req_id = body.get("id")
    params = body.get("params") or {}

    if req_id is None or method == "notifications/initialized":
        return Response(status_code=202, headers={"mcp-session-id": session_id})

    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "jarvis-mcp", "version": "1.0.0"},
        }
        return Response(
            content=json.dumps({"jsonrpc": "2.0", "id": req_id, "result": result}),
            media_type="application/json",
            headers={"mcp-session-id": session_id},
        )

    if method == "tools/list":
        return Response(
            content=json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}),
            media_type="application/json",
            headers={"mcp-session-id": session_id},
        )

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        handler = VoiceSessionHandler()

        if name == "reschedule_task":
            task_id = int(args["task_id"])
            res = handler.reschedule_task(
                db,
                task_id=task_id,
                new_time_text=args.get("new_time_text"),
                new_date_ist=args.get("new_date_ist"),
                new_time_ist=args.get("new_time_ist"),
                minutes=args.get("minutes"),
            )
        elif name == "complete_task":
            res = handler.complete_task(db, task_id=int(args["task_id"]))
        elif name == "cancel_task":
            res = handler.cancel_task(db, task_id=int(args["task_id"]))
        else:
            res = {"success": False, "error": f"Unknown tool: {name}"}

        return Response(
            content=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                        "isError": not res.get("success", False),
                    },
                },
                ensure_ascii=False,
            ),
            media_type="application/json",
            headers={"mcp-session-id": session_id},
        )

    return Response(
        content=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        ),
        media_type="application/json",
        headers={"mcp-session-id": session_id},
    )
