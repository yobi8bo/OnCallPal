import hashlib
import os
import secrets
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, StringConstraints, ValidationError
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
    # Run scrypt off the event loop and keep the salt with the digest.
    salt = secrets.token_bytes(16)
    return salt + await run_in_threadpool(password_digest, password, salt)


async def password_matches(password: str, stored: bytes) -> bool:
    candidate = await run_in_threadpool(password_digest, password, stored[:16])
    return secrets.compare_digest(candidate, stored[16:])


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def setup_auth():
    """Initialize the account tables after the checkpoint store is ready."""
    async with await connect() as db:
        # Serialize schema setup and first-admin creation across workers.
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
            COMMENT ON TABLE oncallpal_users IS '工作台账号，保存用户名、密码哈希、角色和启用状态';
            COMMENT ON TABLE oncallpal_login_sessions IS '登录会话，保存令牌哈希、所属账号和过期时间';
            COMMENT ON TABLE oncallpal_diagnosis_owners IS '排障会话归属，用于限制会话历史的访问范围';
            COMMENT ON TABLE checkpoints IS 'LangGraph 排障状态检查点，用于恢复对话、报告和取证上下文';
            COMMENT ON TABLE checkpoint_blobs IS 'LangGraph 检查点中单独存放的序列化状态值';
            COMMENT ON TABLE checkpoint_writes IS 'LangGraph 任务的中间写入，用于从检查点恢复执行';
            COMMENT ON TABLE checkpoint_migrations IS 'LangGraph 检查点存储已应用的数据库迁移版本';

            COMMENT ON COLUMN oncallpal_users.id IS '账号主键，由数据库生成';
            COMMENT ON COLUMN oncallpal_users.username IS '唯一的登录用户名';
            COMMENT ON COLUMN oncallpal_users.password_hash IS '用于验证密码的盐值和 scrypt 哈希';
            COMMENT ON COLUMN oncallpal_users.role IS '账号角色，admin 为管理员，operator 为值班员';
            COMMENT ON COLUMN oncallpal_users.enabled IS '账号是否启用，停用后无法登录或沿用已有登录会话';

            COMMENT ON COLUMN oncallpal_login_sessions.token_hash IS '登录令牌的 SHA-256 哈希，作为会话主键';
            COMMENT ON COLUMN oncallpal_login_sessions.user_id IS '登录会话所属的账号 ID';
            COMMENT ON COLUMN oncallpal_login_sessions.expires_at IS '登录会话失效时间';

            COMMENT ON COLUMN oncallpal_diagnosis_owners.thread_id IS '排障会话 ID，对应 LangGraph 的线程标识';
            COMMENT ON COLUMN oncallpal_diagnosis_owners.user_id IS '拥有该排障会话的账号 ID';

            COMMENT ON COLUMN checkpoints.thread_id IS '检查点所属的排障会话 ID';
            COMMENT ON COLUMN checkpoints.checkpoint_ns IS '图的检查点命名空间，空字符串表示根图';
            COMMENT ON COLUMN checkpoints.checkpoint_id IS '当前状态快照的检查点 ID';
            COMMENT ON COLUMN checkpoints.parent_checkpoint_id IS '前序检查点 ID，无前序检查点时为空';
            COMMENT ON COLUMN checkpoints.type IS '检查点表的保留类型字段，当前写入流程不使用';
            COMMENT ON COLUMN checkpoints.checkpoint IS 'JSON 格式的状态快照，包含通道版本和直接存放的状态值';
            COMMENT ON COLUMN checkpoints.metadata IS 'JSON 格式的执行元数据，例如检查点来源和执行步数';

            COMMENT ON COLUMN checkpoint_blobs.thread_id IS '状态值所属的排障会话 ID';
            COMMENT ON COLUMN checkpoint_blobs.checkpoint_ns IS '状态值所属的检查点命名空间';
            COMMENT ON COLUMN checkpoint_blobs.channel IS '该状态值所属的 LangGraph 通道名称';
            COMMENT ON COLUMN checkpoint_blobs.version IS '通道值的版本，供检查点引用对应快照';
            COMMENT ON COLUMN checkpoint_blobs.type IS '序列化类型标记，供读取时解码';
            COMMENT ON COLUMN checkpoint_blobs.blob IS '序列化的通道值，空通道可不保存内容';

            COMMENT ON COLUMN checkpoint_writes.thread_id IS '写入所属的排障会话 ID';
            COMMENT ON COLUMN checkpoint_writes.checkpoint_ns IS '写入所属的检查点命名空间';
            COMMENT ON COLUMN checkpoint_writes.checkpoint_id IS '该次中间写入关联的检查点 ID';
            COMMENT ON COLUMN checkpoint_writes.task_id IS '产生该条写入的 LangGraph 任务 ID';
            COMMENT ON COLUMN checkpoint_writes.idx IS '任务内的写入索引，也可用于区分特殊写入';
            COMMENT ON COLUMN checkpoint_writes.channel IS '该条写入的目标通道名称';
            COMMENT ON COLUMN checkpoint_writes.type IS '写入值的序列化类型标记';
            COMMENT ON COLUMN checkpoint_writes.blob IS '序列化的写入值，用于恢复任务状态';
            COMMENT ON COLUMN checkpoint_writes.task_path IS '任务在图中的路径，用于恢复时排序任务发送记录';

            COMMENT ON COLUMN checkpoint_migrations.v IS '已应用的 LangGraph 检查点数据库迁移版本号';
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
        # Assign existing conversations when upgrading a database that predates accounts.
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


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=8, max_length=512)
    confirm_password: str = Field(min_length=8, max_length=512)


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
    """验证账号密码并签发登录 Cookie，返回当前账号信息。"""
    async with await connect() as db:
        cursor = await db.execute(
            f"SELECT {UserFields}, password_hash FROM oncallpal_users WHERE username = %s",
            (payload.username,),
        )
        user = await cursor.fetchone()
        # Run the same expensive verification for unknown usernames.
        stored = bytes(user.pop("password_hash")) if user else bytes(80)
        matches = await password_matches(payload.password, stored)
        if not user or not user["enabled"] or not matches:
            raise HTTPException(401, "账号或密码错误，或账号已停用")
        # Recheck the verified hash and block concurrent account updates until the session is saved.
        cursor = await db.execute(
            "SELECT id FROM oncallpal_users WHERE id = %s AND enabled AND password_hash = %s FOR SHARE",
            (user["id"], stored),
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
    """返回当前登录账号的资料和角色。"""
    return user


@router.post("/password", status_code=204)
async def change_password(request: Request, user: dict = Depends(current_user)):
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
    async with await connect() as db:
        cursor = await db.execute(
            "SELECT password_hash FROM oncallpal_users WHERE id = %s AND enabled", (user["id"],)
        )
        row = await cursor.fetchone()
        if not row:
            raise HTTPException(401, "请先登录")
        stored = bytes(row["password_hash"])
        if not await password_matches(payload.current_password, stored):
            raise HTTPException(400, "原密码错误。")
        # Update only while the verified hash and login are still valid.
        cursor = await db.execute("""
            UPDATE oncallpal_users SET password_hash = %s
            WHERE id = %s AND enabled AND password_hash = %s
                AND EXISTS (
                    SELECT 1 FROM oncallpal_login_sessions
                    WHERE token_hash = %s AND user_id = %s AND expires_at > now()
                )
            RETURNING id
        """, (await hash_password(payload.new_password), user["id"], stored, token_hash, user["id"]))
        if not await cursor.fetchone():
            raise HTTPException(409, "密码或登录状态已变更，请刷新后重试。")
        await db.execute(
            "DELETE FROM oncallpal_login_sessions WHERE user_id = %s AND token_hash <> %s",
            (user["id"], token_hash),
        )


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response):
    """撤销当前登录会话并清除登录 Cookie。"""
    token = request.cookies.get(COOKIE)
    if token:
        async with await connect() as db:
            await db.execute("DELETE FROM oncallpal_login_sessions WHERE token_hash = %s", (token_digest(token),))
    response.delete_cookie(COOKIE, path="/api")


@users_router.get("", dependencies=[Depends(require_admin)])
async def list_users():
    """列出工作台账号及其角色和启用状态。仅管理员可访问。"""
    async with await connect() as db:
        cursor = await db.execute(f"SELECT {UserFields} FROM oncallpal_users ORDER BY id")
        return await cursor.fetchall()


async def lock_user_management(db, admin_id: int):
    """Serialize account changes and recheck the acting administrator's permissions."""
    await db.execute("LOCK TABLE oncallpal_users IN SHARE ROW EXCLUSIVE MODE")
    cursor = await db.execute(
        "SELECT id FROM oncallpal_users WHERE id = %s AND role = 'admin' AND enabled",
        (admin_id,),
    )
    if not await cursor.fetchone():
        raise HTTPException(403, "管理员权限已变更")


@users_router.post("", status_code=201)
async def create_user(payload: CreateUser, admin: dict = Depends(require_admin)):
    """创建工作台账号并分配角色。仅管理员可访问。"""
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
    """更新其他账号的角色和启用状态。停用账号时撤销其登录会话。"""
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
