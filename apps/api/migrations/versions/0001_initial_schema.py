"""Create initial audit and workload queue tables."""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    audit_id = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
    op.create_table(
        "audit_events",
        sa.Column("id", audit_id, sa.Identity(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False, server_default="system"),
        sa.Column("resource", sa.Text(), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_audit_created", "audit_events", ["created_at"])

    op.create_table(
        "jobs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("max_runtime_minutes", sa.Integer(), nullable=True),
        sa.Column("max_cost_usd", sa.Float(), nullable=True),
        sa.Column("checkpoint_uri", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("status_message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("resource IN ('cpu','gpu','tpu')", name="ck_jobs_resource"),
        sa.CheckConstraint(
            "state IN ('queued','paused','running','completed','failed','cancelled')",
            name="ck_jobs_state",
        ),
    )
    op.create_index("idx_jobs_state_created", "jobs", ["state", "created_at"])


def downgrade():
    op.drop_index("idx_jobs_state_created", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("idx_audit_created", table_name="audit_events")
    op.drop_table("audit_events")
