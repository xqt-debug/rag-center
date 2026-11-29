"""为片段保留可选的 Office 来源位置。"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chunks", sa.Column("source_location", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    with op.batch_alter_table("chunks") as batch:
        batch.drop_column("source_location")
