"""Add transactional outbox and scheduler leases."""

from alembic import op
import sqlalchemy as sa

revision = "0002_outbox_scheduler_leases"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade():
    outbox_id = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
    op.create_table(
        "outbox_events",
        sa.Column("id", outbox_id, sa.Identity(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(120), nullable=False),
        sa.Column("aggregate_id", sa.String(36), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("published_at", sa.String(40), nullable=True),
        sa.Column("locked_by", sa.String(160), nullable=True),
        sa.Column("locked_until", sa.String(40), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.create_index("idx_outbox_pending", "outbox_events", ["published_at", "locked_until", "id"])

    op.create_table(
        "scheduler_leases",
        sa.Column("lease_name", sa.String(120), primary_key=True),
        sa.Column("holder_id", sa.String(160), nullable=False),
        sa.Column("expires_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
    )
    op.create_index("idx_scheduler_lease_expiry", "scheduler_leases", ["expires_at"])


def downgrade():
    op.drop_index("idx_scheduler_lease_expiry", table_name="scheduler_leases")
    op.drop_table("scheduler_leases")
    op.drop_index("idx_outbox_pending", table_name="outbox_events")
    op.drop_table("outbox_events")
