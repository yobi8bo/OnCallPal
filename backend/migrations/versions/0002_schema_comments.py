"""Fill in missing application and checkpoint comments once."""

from alembic import op
from langgraph.checkpoint.postgres import PostgresSaver

revision = "0002_schema_comments"
down_revision = "0001_application_schema"
branch_labels = None
depends_on = None


MISSING_SCHEMA_COMMENTS = """
DO $comments$
DECLARE
    entry record;
BEGIN
    FOR entry IN
        SELECT ns.nspname, rel.relname, doc.column_name, doc.description
        FROM (VALUES
            ('oncallpal_users', NULL, '工作台账号，保存用户名、密码哈希、角色和启用状态'),
            ('oncallpal_login_sessions', NULL, '登录会话，保存令牌哈希、所属账号和过期时间'),
            ('oncallpal_diagnosis_owners', NULL, '排障会话归属，用于限制会话历史的访问范围'),
            ('checkpoints', NULL, 'LangGraph 排障状态检查点，用于恢复对话、报告和取证上下文'),
            ('checkpoint_blobs', NULL, 'LangGraph 检查点中单独存放的序列化状态值'),
            ('checkpoint_writes', NULL, 'LangGraph 任务的中间写入，用于从检查点恢复执行'),
            ('checkpoint_migrations', NULL, 'LangGraph 检查点存储已应用的数据库迁移版本'),
            ('oncallpal_users', 'id', '账号主键，由数据库生成'),
            ('oncallpal_users', 'username', '唯一的登录用户名'),
            ('oncallpal_users', 'password_hash', '用于验证密码的盐值和 scrypt 哈希'),
            ('oncallpal_users', 'role', '账号角色，admin 为管理员，operator 为值班员'),
            ('oncallpal_users', 'enabled', '账号是否启用，停用后无法登录或沿用已有登录会话'),
            ('oncallpal_login_sessions', 'token_hash', '登录令牌的 SHA-256 哈希，作为会话主键'),
            ('oncallpal_login_sessions', 'user_id', '登录会话所属的账号 ID'),
            ('oncallpal_login_sessions', 'expires_at', '登录会话失效时间'),
            ('oncallpal_diagnosis_owners', 'thread_id', '排障会话 ID，对应 LangGraph 的线程标识'),
            ('oncallpal_diagnosis_owners', 'user_id', '拥有该排障会话的账号 ID'),
            ('checkpoints', 'thread_id', '检查点所属的排障会话 ID'),
            ('checkpoints', 'checkpoint_ns', '图的检查点命名空间，空字符串表示根图'),
            ('checkpoints', 'checkpoint_id', '当前状态快照的检查点 ID'),
            ('checkpoints', 'parent_checkpoint_id', '前序检查点 ID，无前序检查点时为空'),
            ('checkpoints', 'type', '检查点表的保留类型字段，当前写入流程不使用'),
            ('checkpoints', 'checkpoint', 'JSON 格式的状态快照，包含通道版本和直接存放的状态值'),
            ('checkpoints', 'metadata', 'JSON 格式的执行元数据，例如检查点来源和执行步数'),
            ('checkpoint_blobs', 'thread_id', '状态值所属的排障会话 ID'),
            ('checkpoint_blobs', 'checkpoint_ns', '状态值所属的检查点命名空间'),
            ('checkpoint_blobs', 'channel', '该状态值所属的 LangGraph 通道名称'),
            ('checkpoint_blobs', 'version', '通道值的版本，供检查点引用对应快照'),
            ('checkpoint_blobs', 'type', '序列化类型标记，供读取时解码'),
            ('checkpoint_blobs', 'blob', '序列化的通道值，空通道可不保存内容'),
            ('checkpoint_writes', 'thread_id', '写入所属的排障会话 ID'),
            ('checkpoint_writes', 'checkpoint_ns', '写入所属的检查点命名空间'),
            ('checkpoint_writes', 'checkpoint_id', '该次中间写入关联的检查点 ID'),
            ('checkpoint_writes', 'task_id', '产生该条写入的 LangGraph 任务 ID'),
            ('checkpoint_writes', 'idx', '任务内的写入索引，也可用于区分特殊写入'),
            ('checkpoint_writes', 'channel', '该条写入的目标通道名称'),
            ('checkpoint_writes', 'type', '写入值的序列化类型标记'),
            ('checkpoint_writes', 'blob', '序列化的写入值，用于恢复任务状态'),
            ('checkpoint_writes', 'task_path', '任务在图中的路径，用于恢复时排序任务发送记录'),
            ('checkpoint_migrations', 'v', '已应用的 LangGraph 检查点数据库迁移版本号')
        ) AS doc(table_name, column_name, description)
        JOIN pg_class AS rel ON rel.oid = to_regclass(doc.table_name)
        JOIN pg_namespace AS ns ON ns.oid = rel.relnamespace
        LEFT JOIN pg_attribute AS attr
            ON attr.attrelid = rel.oid AND attr.attname = doc.column_name
            AND attr.attnum > 0 AND NOT attr.attisdropped
        WHERE (doc.column_name IS NULL AND obj_description(rel.oid, 'pg_class') IS NULL)
            OR (attr.attnum IS NOT NULL AND col_description(rel.oid, attr.attnum) IS NULL)
    LOOP
        IF entry.column_name IS NULL THEN
            EXECUTE format('COMMENT ON TABLE %I.%I IS %L',
                entry.nspname, entry.relname, entry.description);
        ELSE
            EXECUTE format('COMMENT ON COLUMN %I.%I.%I IS %L',
                entry.nspname, entry.relname, entry.column_name, entry.description);
        END IF;
    END LOOP;
END;
$comments$;
"""


def upgrade():
    # Use LangGraph's own migrations to initialize checkpoint tables in an empty database.
    with PostgresSaver.from_conn_string("connect_timeout=3") as saver:
        saver.setup()
    op.get_bind().exec_driver_sql(MISSING_SCHEMA_COMMENTS, execution_options={"no_parameters": True})


def downgrade():
    # Existing databases may already have had some of these comments.
    pass
