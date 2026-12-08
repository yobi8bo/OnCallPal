import logging
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, StringConstraints
from sqlalchemy import text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import CurrentUser
from app.db import Session
from app.models import DiagnosisOwner

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")


class ChatInput(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    thread_id: UUID | None = None


@router.post("/chat/stream", response_class=EventSourceResponse)
async def chat(payload: ChatInput, request: Request, user: CurrentUser) -> AsyncIterator[ServerSentEvent]:
    """开始或继续当前账号的排障会话，通过 SSE 返回工具状态、诊断文本和结果。"""
    thread_id = str(payload.thread_id or uuid4())
    run_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    try:
        async with Session() as db:
            if payload.thread_id is None:
                db.add(DiagnosisOwner(thread_id=thread_id, user_id=user["id"]))
                await db.commit()
            elif not await owns_thread(db, thread_id, user["id"]):
                yield ServerSentEvent(
                    event="error", data={"code": "SESSION_NOT_FOUND", "message": "未找到会话。"}
                )
                return
            # Hold a transaction lock through the stream so turns cannot overwrite each other.
            acquired = await db.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:thread_id, 0))"),
                {"thread_id": thread_id},
            )
            if not acquired:
                yield ServerSentEvent(
                    event="error",
                    data={"code": "SESSION_BUSY", "message": "此会话正在排查，请稍后重试。"},
                )
                return
            async for event, data in request.app.state.graph.astream(
                {"message": payload.message, "run_id": run_id}, config, stream_mode="custom"
            ):
                yield ServerSentEvent(event=event, data=data)
        yield ServerSentEvent(event="done", data={"thread_id": thread_id})
    except Exception:
        logger.exception("Diagnosis stream failed")
        yield ServerSentEvent(
            event="error", data={"code": "DIAGNOSIS_FAILED", "message": "排查未完成，请重试。"}
        )


async def owns_thread(db: AsyncSession, thread_id: str, user_id: int) -> bool:
    owner = await db.exec(
        select(DiagnosisOwner.thread_id).where(DiagnosisOwner.thread_id == thread_id, DiagnosisOwner.user_id == user_id)
    )
    return owner.one_or_none() is not None


@router.get("/sessions")
async def sessions(
    request: Request,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """分页列出当前账号已保存的排障会话，按最近更新时间倒序排列。"""
    async with Session() as db:
        # Require a saved turn so threads interrupted during setup do not appear in history.
        result = await db.exec(text("""
            SELECT o.thread_id, latest.updated_at
            FROM oncallpal_diagnosis_owners o
            JOIN LATERAL (
                SELECT (c.checkpoint ->> 'ts')::timestamptz AS updated_at
                FROM checkpoints c
                WHERE c.thread_id = o.thread_id AND c.checkpoint_ns = ''
                    AND (c.checkpoint -> 'channel_versions') ? 'turns'
                ORDER BY c.checkpoint_id DESC
                LIMIT 1
            ) latest ON TRUE
            WHERE o.user_id = :user_id
            ORDER BY latest.updated_at DESC, o.thread_id DESC
            LIMIT :limit OFFSET :offset
        """), params={"user_id": user["id"], "limit": limit + 1, "offset": offset})
        rows = result.mappings().all()

    items = []
    # shortcut: read saved state for one page, store summaries when history reads become slow.
    for row in rows[:limit]:
        thread_id = row["thread_id"]
        state = await request.app.state.graph.aget_state({"configurable": {"thread_id": thread_id}})
        turns = state.values["turns"]
        title = " ".join(turns[0]["message"].split())
        items.append({"thread_id": thread_id, "title": title[:80], "updated_at": row["updated_at"]})
    return {"items": items, "has_more": len(rows) > limit}


@router.get("/sessions/{thread_id}")
async def session(thread_id: UUID, request: Request, user: CurrentUser):
    """恢复当前账号的指定排障会话，返回已保存的对话、报告和工具记录。"""
    async with Session() as db:
        if not await owns_thread(db, str(thread_id), user["id"]):
            raise HTTPException(404, "未找到会话")
    state = await request.app.state.graph.aget_state({"configurable": {"thread_id": str(thread_id)}})
    turns = state.values.get("turns")
    if not turns:
        raise HTTPException(404, "未找到会话")
    return {"thread_id": str(thread_id), "turns": turns}
