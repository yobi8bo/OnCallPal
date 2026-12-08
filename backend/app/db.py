from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession


# Keep using libpq's PG* environment settings, shared with the LangGraph checkpointer.
engine = create_async_engine(
    "postgresql+psycopg://", connect_args={"connect_timeout": 3}, poolclass=NullPool
)
Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
