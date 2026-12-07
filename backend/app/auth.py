import hashlib
import os
import secrets
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api/v1/auth")
users_router = APIRouter(prefix="/api/v1/admin/users")
COOKIE = "oncallpal_session"
SESSION_AGE = 8 * 60 * 60
Role = Literal["admin", "operator"]
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
UserFields = "id, username, role, enabled"


async def connect():
    return await psycopg.AsyncConnection.connect(connect_timeout=3, row_factory=dict_row)


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)


async def hash_password(password: str) -> bytes:
    salt = secrets.token_bytes(16)
    return salt + await run_in_threadpool(password_digest, password, salt)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def setup_auth():
    async with await connect() as db:
        await db.execute("SELECT pg_advisory_xact_lock(2061047127)")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS oncallpal_users (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash BYTEA NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'operator')),
                enabled BOOLEAN NOT NULL DEFAULT TRUE
            );
            CREATE TABLE IF NOT EXISTS oncallpal_login_sessions (
                token_hash BYTEA PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES oncallpal_users(id),
                expires_at TIMESTAMPTZ NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oncallpal_diagnosis_owners (
                thread_id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES oncallpal_users(id)
            );
        """)
        cursor = await db.execute("SELECT id FROM oncallpal_users LIMIT 1")
        if await cursor.fetchone():
            return

        username = os.getenv("ONCALLPAL_USERNAME", "").strip()
        password = os.getenv("ONCALLPAL_PASSWORD", "")
        if not username or not password:
            return
        if len(username) > 128 or len(password) > 512:
            raise ValueError("Initial administrator credentials exceed supported length")
        cursor = await db.execute(
            "INSERT INTO oncallpal_users (username, password_hash, role) VALUES (%s, %s, 'admin') RETURNING id",
            (username, await hash_password(password)),
        )
        admin = await cursor.fetchone()
        await db.execute("""
            INSERT INTO oncallpal_diagnosis_owners (thread_id, user_id)
            SELECT DISTINCT thread_id, %s FROM checkpoints
            ON CONFLICT (thread_id) DO NOTHING
        """, (admin["id"],))


class LoginInput(BaseModel):
    username: Username
    password: str = Field(min_length=1, max_length=512)


class CreateUser(LoginInput):
    password: str = Field(min_length=8, max_length=512)
    role: Role = "operator"


class UpdateUser(BaseModel):
    role: Role
    enabled: bool


async def current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE)
    if token:
        async with await connect() as db:
            cursor = await db.execute("""
                SELECT u.id, u.username, u.role, u.enabled
                FROM oncallpal_login_sessions s JOIN oncallpal_users u ON u.id = s.user_id
                WHERE s.token_hash = %s AND s.expires_at > now() AND u.enabled
            """, (token_digest(token),))
            user = await cursor.fetchone()
            if user:
                return user
    raise HTTPException(401, "请先登录")


async def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "仅管理员可以管理用户")
    return user


@router.post("/login")
async def login(payload: LoginInput, request: Request, response: Response):
    async with await connect() as db:
        cursor = await db.execute(
            f"SELECT {UserFields}, password_hash FROM oncallpal_users WHERE username = %s",
            (payload.username,),
        )
        user = await cursor.fetchone()
        stored = bytes(user.pop("password_hash")) if user else bytes(80)
        candidate = await run_in_threadpool(password_digest, payload.password, stored[:16])
        matches = secrets.compare_digest(candidate, stored[16:])
        if not user or not user["enabled"] or not matches:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        cursor = await db.execute(
            "SELECT id FROM oncallpal_users WHERE id = %s AND enabled FOR SHARE", (user["id"],)
        )
        if not await cursor.fetchone():
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        token = secrets.token_urlsafe(32)
        await db.execute("DELETE FROM oncallpal_login_sessions WHERE expires_at <= now()")
        previous = request.cookies.get(COOKIE)
        if previous:
            await db.execute("DELETE FROM oncallpal_login_sessions WHERE token_hash = %s", (token_digest(previous),))
        await db.execute("""
            INSERT INTO oncallpal_login_sessions (token_hash, user_id, expires_at)
            VALUES (%s, %s, now() + make_interval(secs => %s))
        """, (token_digest(token), user["id"], SESSION_AGE))

    response.set_cookie(
        COOKIE, token, max_age=SESSION_AGE, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path="/api",
    )
    return user


@router.get("/me")
async def me(user: dict = Depends(current_user)):
    return user


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        async with await connect() as db:
            await db.execute("DELETE FROM oncallpal_login_sessions WHERE token_hash = %s", (token_digest(token),))
    response.delete_cookie(COOKIE, path="/api")


@users_router.get("", dependencies=[Depends(require_admin)])
async def list_users():
    async with await connect() as db:
        cursor = await db.execute(f"SELECT {UserFields} FROM oncallpal_users ORDER BY id")
        return await cursor.fetchall()


async def lock_user_management(db, admin_id: int):
    await db.execute("LOCK TABLE oncallpal_users IN SHARE ROW EXCLUSIVE MODE")
    cursor = await db.execute(
        "SELECT id FROM oncallpal_users WHERE id = %s AND role = 'admin' AND enabled",
        (admin_id,),
    )
    if not await cursor.fetchone():
        raise HTTPException(403, "管理员权限已变更")


@users_router.post("", status_code=201)
async def create_user(payload: CreateUser, admin: dict = Depends(require_admin)):
    password_hash = await hash_password(payload.password)
    try:
        async with await connect() as db:
            await lock_user_management(db, admin["id"])
            cursor = await db.execute(
                f"""INSERT INTO oncallpal_users (username, password_hash, role)
                    VALUES (%s, %s, %s) RETURNING {UserFields}""",
                (payload.username, password_hash, payload.role),
            )
            return await cursor.fetchone()
    except UniqueViolation as exc:
        raise HTTPException(409, "账号已存在") from exc


@users_router.patch("/{user_id}")
async def update_user(user_id: int, payload: UpdateUser, admin: dict = Depends(require_admin)):
    if user_id == admin["id"]:
        raise HTTPException(409, "不能变更自己的角色或状态")

    async with await connect() as db:
        await lock_user_management(db, admin["id"])
        cursor = await db.execute(
            f"""UPDATE oncallpal_users SET role = %s, enabled = %s WHERE id = %s
                RETURNING {UserFields}""",
            (payload.role, payload.enabled, user_id),
        )
        user = await cursor.fetchone()
        if not user:
            raise HTTPException(404, "用户不存在")
        if not payload.enabled:
            await db.execute("DELETE FROM oncallpal_login_sessions WHERE user_id = %s", (user_id,))
        return user
