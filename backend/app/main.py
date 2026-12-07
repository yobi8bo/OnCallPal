import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID, uuid4

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel, StringConstraints

from app.auth import current_user, router as auth_router, setup_auth, users_router
from app.diagnosis import build_graph, configured_model, read_sample_event

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncPostgresSaver.from_conn_string("connect_timeout=3") as saver:
        await saver.setup()
        await setup_auth()
        app.state.graph = build_graph(saver, configured_model())
        yield


app = FastAPI(title="OnCallPal", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(users_router)


class ChatInput(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    thread_id: UUID | None = None


@app.get("/api/health")
async def health():
    try:
        async with await psycopg.AsyncConnection.connect(connect_timeout=3) as db:
            await db.execute("SELECT 1")
    except psycopg.Error as exc:
        logger.warning("PostgreSQL health check failed", exc_info=True)
        raise HTTPException(503, "PostgreSQL 连接检查失败") from exc

    try:
        sample = await read_sample_event()
    except Exception as exc:
        logger.warning("MCP health check failed", exc_info=True)
        raise HTTPException(503, "MCP 样例工具调用失败") from exc

    return {"status": "ok", "postgres": "ok", "mcp_sample": sample}


@app.post("/api/v1/chat/stream", response_class=EventSourceResponse)
async def chat(payload: ChatInput, request: Request, user: dict = Depends(current_user)) -> AsyncIterator[ServerSentEvent]:
    thread_id = str(payload.thread_id or uuid4())
    run_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    try:
        async with await psycopg.AsyncConnection.connect(connect_timeout=3) as db:
            if payload.thread_id is None:
                await db.execute(
                    "INSERT INTO oncallpal_diagnosis_owners (thread_id, user_id) VALUES (%s, %s)",
                    (thread_id, user["id"]),
                )
                await db.commit()
            elif not await owns_thread(db, thread_id, user["id"]):
                yield ServerSentEvent(
                    event="error", data={"code": "SESSION_NOT_FOUND", "message": "未找到会话。"}
                )
                return
            cursor = await db.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))", (thread_id,)
            )
            acquired, = await cursor.fetchone()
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


async def owns_thread(db, thread_id: str, user_id: int) -> bool:
    cursor = await db.execute(
        "SELECT 1 FROM oncallpal_diagnosis_owners WHERE thread_id = %s AND user_id = %s",
        (thread_id, user_id),
    )
    return await cursor.fetchone() is not None


@app.get("/api/v1/sessions/{thread_id}")
async def session(thread_id: UUID, request: Request, user: dict = Depends(current_user)):
    async with await psycopg.AsyncConnection.connect(connect_timeout=3) as db:
        if not await owns_thread(db, str(thread_id), user["id"]):
            raise HTTPException(404, "未找到会话")
    state = await request.app.state.graph.aget_state({"configurable": {"thread_id": str(thread_id)}})
    turns = state.values.get("turns")
    if not turns:
        raise HTTPException(404, "未找到会话")
    return {"thread_id": str(thread_id), "turns": turns}
