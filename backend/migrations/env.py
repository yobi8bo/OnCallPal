from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.models import Account


def include_name(name, kind, parent_names):
    # The LangGraph checkpointer owns its tables and migration history.
    return kind != "table" or name in Account.metadata.tables


if context.is_offline_mode():
    raise RuntimeError("OnCallPal migrations need a database connection to verify the existing schema.")

engine = create_engine("postgresql+psycopg://", connect_args={"connect_timeout": 3}, poolclass=NullPool)
with engine.begin() as connection:
    connection.execute(text("SELECT pg_advisory_xact_lock(2061047127)"))
    context.configure(connection=connection, target_metadata=Account.metadata, include_name=include_name)
    with context.begin_transaction():
        context.run_migrations()
