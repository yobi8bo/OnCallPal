from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field
from sqlalchemy import delete, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.auth import CurrentUser, LoginInput, hash_password
from app.db import Session
from app.models import Account, LoginSession, Role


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
    async with Session() as db:
        users = await db.exec(select(Account).options(defer(Account.password_hash)).order_by(Account.id))
        return [user.public() for user in users]


async def lock_user_management(db: AsyncSession, admin_id: int):
    """Serialize account changes and recheck the acting administrator's permissions."""
    await db.exec(text("LOCK TABLE oncallpal_users IN SHARE ROW EXCLUSIVE MODE"))
    admin = await db.exec(
        select(Account.id).where(Account.id == admin_id, Account.role == "admin", Account.enabled)
    )
    if admin.one_or_none() is None:
        raise HTTPException(403, "管理员权限已变更")


@router.post("", status_code=201)
async def create_user(payload: CreateUser, admin: AdminUser):
    """创建工作台账号并分配角色。仅管理员可访问。"""
    password_hash = await hash_password(payload.password)
    try:
        async with Session.begin() as db:
            await lock_user_management(db, admin["id"])
            user = Account(username=payload.username, password_hash=password_hash, role=payload.role)
            db.add(user)
            await db.flush()
            return user.public()
    except IntegrityError as exc:
        if isinstance(exc.orig, UniqueViolation):
            raise HTTPException(409, "账号已存在") from exc
        raise


@router.patch("/{user_id}")
async def update_user(user_id: int, payload: UpdateUser, admin: AdminUser):
    """更新其他账号的角色和启用状态。停用账号时撤销其登录会话。"""
    if user_id == admin["id"]:
        raise HTTPException(409, "不能变更自己的角色或状态")

    async with Session.begin() as db:
        await lock_user_management(db, admin["id"])
        user = await db.get(Account, user_id, options=[defer(Account.password_hash)])
        if not user:
            raise HTTPException(404, "用户不存在")
        user.role = payload.role
        user.enabled = payload.enabled
        if not payload.enabled:
            # Acquire the account row lock before revoking sessions, as login locks the same row.
            await db.flush()
            await db.exec(delete(LoginSession).where(LoginSession.user_id == user_id))
        return user.public()
