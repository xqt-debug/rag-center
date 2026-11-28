"""为过期会话和限流桶的批量清理添加索引。"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])
    op.create_index("ix_rate_buckets_expires_at", "rate_buckets", ["expires_at"])


def downgrade():
    op.drop_index("ix_rate_buckets_expires_at", table_name="rate_buckets")
    op.drop_index("ix_sessions_expires_at", table_name="sessions")
