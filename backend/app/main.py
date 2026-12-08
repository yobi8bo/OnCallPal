import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.auth import router as auth_router
from app.auth import setup_auth
from app.db import connect
from app.diagnosis import build_graph, configured_model, read_sample_event
from app.sessions import router as sessions_router
from app.users import router as users_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Keep the PostgreSQL checkpointer open for the lifetime of the app."""
    async with AsyncPostgresSaver.from_conn_string("connect_timeout=3") as saver:
        await saver.setup()
        await setup_auth()
        app.state.graph = build_graph(saver, configured_model())
        yield


app = FastAPI(title="OnCallPal", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(sessions_router)


@app.get("/api/health")
async def health():
    """检查 PostgreSQL 和 MCP 样例工具是否可用，两者之一失败时返回 HTTP 503。"""
    try:
        async with await connect() as db:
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
