"""Create or adopt the original OnCallPal application tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import BYTEA

revision = "0001_application_schema"
down_revision = None
branch_labels = None
depends_on = None

schema = sa.MetaData()
sa.Table(
    "oncallpal_users", schema,
    sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
    sa.Column("username", sa.Text, nullable=False, unique=True),
    sa.Column("password_hash", BYTEA, nullable=False),
    sa.Column("role", sa.Text, sa.CheckConstraint("role IN ('admin', 'operator')"), nullable=False),
    sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
)
sa.Table(
    "oncallpal_login_sessions", schema,
    sa.Column("token_hash", BYTEA, primary_key=True),
    sa.Column("user_id", sa.BigInteger, sa.ForeignKey("oncallpal_users.id"), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
)
sa.Table(
    "oncallpal_diagnosis_owners", schema,
    sa.Column("thread_id", sa.Text, primary_key=True),
    sa.Column("user_id", sa.BigInteger, sa.ForeignKey("oncallpal_users.id"), nullable=False),
)


def validate_existing_table(inspector, table):
    columns = {column["name"]: column for column in inspector.get_columns(table.name)}
    dialect = inspector.bind.dialect
    for expected in table.columns:
        actual = columns.get(expected.name)
        if (
            actual is None
            or actual["type"].compile(dialect) != expected.type.compile(dialect)
            or actual["nullable"] != expected.nullable
        ):
            raise RuntimeError(f"Existing schema is incompatible at {table.name}.{expected.name}")

    valid = inspector.get_pk_constraint(table.name)["constrained_columns"] == list(table.primary_key.columns.keys())
    if table.name == "oncallpal_users":
        checks = {"".join(check["sqltext"].split()).strip("()") for check in inspector.get_check_constraints(table.name)}
        valid = (
            valid
            and bool((columns["id"].get("identity") or {}).get("always"))
            and columns["enabled"]["default"] == "true"
            and any(key["column_names"] == ["username"] for key in inspector.get_unique_constraints(table.name))
            and "role=ANY(ARRAY['admin'::text,'operator'::text]" in checks
        )
    else:
        valid = valid and any(
            key["constrained_columns"] == ["user_id"]
            and key["referred_table"] == "oncallpal_users"
            and key["referred_columns"] == ["id"]
            for key in inspector.get_foreign_keys(table.name)
        )
    if not valid:
        raise RuntimeError(f"Existing constraints do not match the baseline for {table.name}")


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    for table in schema.sorted_tables:
        if inspector.has_table(table.name):
            validate_existing_table(inspector, table)
        else:
            table.create(connection)


def downgrade():
    raise NotImplementedError("The baseline may have adopted existing data; it cannot safely drop these tables.")
