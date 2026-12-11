"""Add worker heartbeat registry."""

from alembic import op
import sqlalchemy as sa

revision = "0003_worker_registry"
down_revision = "0002_outbox_scheduler_leases"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_instances",
        sa.Column("worker_id", sa.String(160), primary_key=True),
        sa.Column("role", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="online"),
        sa.Column("started_at", sa.String(40), nullable=False),
        sa.Column("last_heartbeat_at", sa.String(40), nullable=False),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.create_index(
        "idx_worker_heartbeat",
        "worker_instances",
        ["status", "last_heartbeat_at"],
    )


def downgrade():
    op.drop_index("idx_worker_heartbeat", table_name="worker_instances")
    op.drop_table("worker_instances")
