import json
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent.genie import genie_agent
from app.core.auth import get_current_user
from app.db.database import get_db
from app.db.models import User

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    provider: str | None = None


@router.post("/stream")
async def chat_stream(
    req: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """G1: Streaming SSE Genie chat with live tool-call traces, cart updates, and order events."""
    msg_dicts = [m.model_dump() for m in req.messages]

    async def event_gen():
        async for event in genie_agent.stream_turn(db, user, msg_dicts, provider=req.provider):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@router.post("")
async def chat_once(
    req: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Non-streaming chat endpoint used by automated evals (M6) and simple API clients."""
    msg_dicts = [m.model_dump() for m in req.messages]
    reply = ""
    tool_trace = []
    meta = {}

    async for event in genie_agent.stream_turn(db, user, msg_dicts, provider=req.provider):
        etype = event.get("type")
        if etype == "message":
            reply = event.get("content", "")
        elif etype in ("tool_start", "tool_result"):
            tool_trace.append(event)
        elif etype == "done":
            meta = event

    return {
        "reply": reply,
        "tool_trace": tool_trace,
        "meta": meta,
    }
