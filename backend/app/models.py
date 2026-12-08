from datetime import datetime
from typing import Literal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, Identity, Text, true
from sqlmodel import Field, SQLModel

Role = Literal["admin", "operator"]


class Account(SQLModel, table=True):
    __tablename__ = "oncallpal_users"
    __table_args__ = (
        CheckConstraint("role IN ('admin', 'operator')"),
        {"comment": "工作台账号，保存用户名、密码哈希、角色和启用状态"},
    )

    id: int | None = Field(default=None, sa_column=Column(
        BigInteger, Identity(always=True), primary_key=True, comment="账号主键，由数据库生成"
    ))
    username: str = Field(sa_type=Text, unique=True, sa_column_kwargs={"comment": "唯一的登录用户名"})
    password_hash: bytes = Field(sa_column_kwargs={"comment": "用于验证密码的盐值和 scrypt 哈希"})
    role: Role = Field(sa_type=Text, sa_column_kwargs={"comment": "账号角色，admin 为管理员，operator 为值班员"})
    enabled: bool = Field(default=True, sa_column=Column(
        Boolean, nullable=False, server_default=true(), comment="账号是否启用，停用后无法登录或沿用已有登录会话"
    ))

    def public(self) -> dict:
        return self.model_dump(include={"id", "username", "role", "enabled"})


class LoginSession(SQLModel, table=True):
    __tablename__ = "oncallpal_login_sessions"
    __table_args__ = {"comment": "登录会话，保存令牌哈希、所属账号和过期时间"}

    token_hash: bytes = Field(primary_key=True, sa_column_kwargs={"comment": "登录令牌的 SHA-256 哈希，作为会话主键"})
    user_id: int = Field(
        sa_type=BigInteger, foreign_key="oncallpal_users.id", sa_column_kwargs={"comment": "登录会话所属的账号 ID"}
    )
    expires_at: datetime = Field(sa_column_kwargs={"comment": "登录会话失效时间"})


class DiagnosisOwner(SQLModel, table=True):
    __tablename__ = "oncallpal_diagnosis_owners"
    __table_args__ = {"comment": "排障会话归属，用于限制会话历史的访问范围"}

    thread_id: str = Field(
        sa_type=Text, primary_key=True, sa_column_kwargs={"comment": "排障会话 ID，对应 LangGraph 的线程标识"}
    )
    user_id: int = Field(
        sa_type=BigInteger, foreign_key="oncallpal_users.id", sa_column_kwargs={"comment": "拥有该排障会话的账号 ID"}
    )
