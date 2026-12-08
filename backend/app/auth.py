import hashlib
import os
import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import delete, func, insert, text, update
from sqlalchemy.orm import defer
from sqlmodel import select
from starlette.concurrency import run_in_threadpool

from app.db import Session
from app.models import Account, LoginSession

router = APIRouter(prefix="/api/v1/auth")
COOKIE = "oncallpal_session"
SESSION_AGE = 8 * 60 * 60
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)


async def hash_password(password: str) -> bytes:
    # Run scrypt off the event loop and keep the salt with the digest.
    salt = secrets.token_bytes(16)
    return salt + await run_in_threadpool(password_digest, password, salt)


async def password_matches(password: str, stored: bytes) -> bool:
    candidate = await run_in_threadpool(password_digest, password, stored[:16])
    return secrets.compare_digest(candidate, stored[16:])


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def bootstrap_admin():
    """Create the first account and assign any legacy conversations."""
    async with Session.begin() as db:
        # Serialize first-admin creation across workers and against schema migrations.
        await db.exec(text("SELECT pg_advisory_xact_lock(2061047127)"))
        if (await db.exec(select(Account.id).limit(1))).first() is not None:
            return

        username = os.getenv("ONCALLPAL_USERNAME", "").strip()
        password = os.getenv("ONCALLPAL_PASSWORD", "")
        if not username or not password:
            return
        if len(username) > 128 or len(password) > 512:
            raise ValueError("Initial administrator credentials exceed supported length")
        admin = Account(username=username, password_hash=await hash_password(password), role="admin")
        db.add(admin)
        await db.flush()
        # Assign existing conversations when upgrading a database that predates accounts.
        await db.exec(text("""
            INSERT INTO oncallpal_diagnosis_owners (thread_id, user_id)
            SELECT DISTINCT thread_id, CAST(:user_id AS BIGINT) FROM checkpoints
            ON CONFLICT (thread_id) DO NOTHING
        """), params={"user_id": admin.id})


class LoginInput(BaseModel):
    username: Username
    password: str = Field(min_length=1, max_length=512)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=8, max_length=512)
    confirm_password: str = Field(min_length=8, max_length=512)


async def current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE)
    if token:
        async with Session() as db:
            user = (await db.exec(
                select(Account).options(defer(Account.password_hash))
                .join(LoginSession, LoginSession.user_id == Account.id)
                .where(LoginSession.token_hash == token_digest(token), LoginSession.expires_at > func.now(), Account.enabled)
            )).one_or_none()
            if user:
                return user.public()
    raise HTTPException(401, "请先登录")


CurrentUser = Annotated[dict, Depends(current_user)]


@router.post("/login")
async def login(payload: LoginInput, request: Request, response: Response):
    """验证账号密码并签发登录 Cookie，返回当前账号信息。"""
    async with Session.begin() as db:
        user = (await db.exec(select(Account).where(Account.username == payload.username))).one_or_none()
        # Run the same expensive verification for unknown usernames.
        stored = user.password_hash if user else bytes(80)
        matches = await password_matches(payload.password, stored)
        if not user or not user.enabled or not matches:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        # Recheck the verified hash and block concurrent account updates until the session is saved.
        verified_id = (await db.exec(
            select(Account.id).where(Account.id == user.id, Account.enabled, Account.password_hash == stored)
            .with_for_update(read=True)
        )).one_or_none()
        if verified_id is None:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        token = secrets.token_urlsafe(32)
        await db.exec(delete(LoginSession).where(LoginSession.expires_at <= func.now()))
        previous = request.cookies.get(COOKIE)
        if previous:
            await db.exec(delete(LoginSession).where(LoginSession.token_hash == token_digest(previous)))
        await db.exec(insert(LoginSession).values(
            token_hash=token_digest(token), user_id=verified_id, expires_at=func.now() + timedelta(seconds=SESSION_AGE)
        ))

    response.set_cookie(
        COOKIE, token, max_age=SESSION_AGE, httponly=True,
        secure=request.url.scheme == "https", samesite="strict", path="/api",
    )
    return user.public()


@router.get("/me")
async def me(user: CurrentUser):
    """返回当前登录账号的资料和角色。"""
    return user


@router.post("/password", status_code=204)
async def change_password(request: Request, user: CurrentUser):
    """修改当前账号的密码，保留当前登录并撤销其他登录会话。

    请求体为 JSON，包含 `current_password`、`new_password` 和 `confirm_password`。
    新密码须为 8 到 512 个字符，两次输入须一致。原密码错误时返回 HTTP 400。
    """
    # Return a fixed validation error so submitted passwords cannot appear in the response.
    try:
        payload = PasswordChange.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(422, "请填写原密码和两次新密码，新密码须为 8 到 512 个字符。") from None
    if payload.new_password != payload.confirm_password:
        raise HTTPException(400, "两次输入的新密码不一致。")

    token_hash = token_digest(request.cookies[COOKIE])
    async with Session.begin() as db:
        stored = (await db.exec(
            select(Account.password_hash).where(Account.id == user["id"], Account.enabled)
        )).one_or_none()
        if stored is None:
            raise HTTPException(401, "请先登录")
        if not await password_matches(payload.current_password, stored):
            raise HTTPException(400, "原密码错误。")
        # Update only while the verified hash and login are still valid.
        active_session = select(LoginSession.token_hash).where(
            LoginSession.token_hash == token_hash, LoginSession.user_id == user["id"],
            LoginSession.expires_at > func.now(),
        ).exists()
        changed = await db.exec(
            update(Account).where(Account.id == user["id"], Account.enabled, Account.password_hash == stored, active_session)
            .values(password_hash=await hash_password(payload.new_password)).returning(Account.id)
        )
        if changed.first() is None:
            raise HTTPException(409, "密码或登录状态已变更，请刷新后重试。")
        await db.exec(delete(LoginSession).where(LoginSession.user_id == user["id"], LoginSession.token_hash != token_hash))


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response):
    """撤销当前登录会话并清除登录 Cookie。"""
    token = request.cookies.get(COOKIE)
    if token:
        async with Session.begin() as db:
            await db.exec(delete(LoginSession).where(LoginSession.token_hash == token_digest(token)))
    response.delete_cookie(COOKIE, path="/api")
