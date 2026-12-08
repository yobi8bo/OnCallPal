from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.auth import USER_FIELDS, CurrentUser, LoginInput, Role, hash_password
from app.db import connect


class CreateUser(LoginInput):
    password: str = Field(min_length=8, max_length=512)
    role: Role = "operator"


class UpdateUser(BaseModel):
    role: Role
    enabled: bool


async def require_admin(user: CurrentUser) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "仅管理员可以管理用户")
    return user


AdminUser = Annotated[dict, Depends(require_admin)]
router = APIRouter(prefix="/api/v1/admin/users", dependencies=[Depends(require_admin)])


@router.get("")
async def list_users():
    """列出工作台账号及其角色和启用状态。仅管理员可访问。"""
    async with await connect() as db:
        cursor = await db.execute(f"SELECT {USER_FIELDS} FROM oncallpal_users ORDER BY id")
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


@router.post("", status_code=201)
async def create_user(payload: CreateUser, admin: AdminUser):
    """创建工作台账号并分配角色。仅管理员可访问。"""
    password_hash = await hash_password(payload.password)
    try:
        async with await connect() as db:
            await lock_user_management(db, admin["id"])
            cursor = await db.execute(
                f"""INSERT INTO oncallpal_users (username, password_hash, role)
                    VALUES (%s, %s, %s) RETURNING {USER_FIELDS}""",
                (payload.username, password_hash, payload.role),
            )
            return await cursor.fetchone()
    except UniqueViolation as exc:
        raise HTTPException(409, "账号已存在") from exc


@router.patch("/{user_id}")
async def update_user(user_id: int, payload: UpdateUser, admin: AdminUser):
    """更新其他账号的角色和启用状态。停用账号时撤销其登录会话。"""
    if user_id == admin["id"]:
        raise HTTPException(409, "不能变更自己的角色或状态")

    async with await connect() as db:
        await lock_user_management(db, admin["id"])
        cursor = await db.execute(
            f"""UPDATE oncallpal_users SET role = %s, enabled = %s WHERE id = %s
                RETURNING {USER_FIELDS}""",
            (payload.role, payload.enabled, user_id),
        )
        user = await cursor.fetchone()
        if not user:
            raise HTTPException(404, "用户不存在")
        if not payload.enabled:
            await db.execute("DELETE FROM oncallpal_login_sessions WHERE user_id = %s", (user_id,))
        return user
