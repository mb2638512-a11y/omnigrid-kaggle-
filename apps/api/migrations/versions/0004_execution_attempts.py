"""Add durable execution attempt ledger."""

from alembic import op
import sqlalchemy as sa

revision = "0004_execution_attempts"
down_revision = "0003_worker_registry"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "execution_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(80), nullable=False),
        sa.Column("provider_idempotency_key", sa.String(160), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="prepared"),
        sa.Column("worker_id", sa.String(160), nullable=True),
        sa.Column("provider_execution_id", sa.String(255), nullable=True),
        sa.Column("lease_expires_at", sa.String(40), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("job_id", "attempt_number", name="uq_attempt_job_number"),
        sa.UniqueConstraint("provider", "provider_idempotency_key",
                            name="uq_attempt_provider_idempotency"),
        sa.CheckConstraint(
            "status IN ('prepared','submitted','running','succeeded','failed','cancelled','unknown')",
            name="ck_attempt_status",
        ),
    )
    op.create_index("idx_attempt_job_created", "execution_attempts", ["job_id", "created_at"])
    op.create_index("idx_attempt_status_updated", "execution_attempts", ["status", "updated_at"])


def downgrade():
    op.drop_index("idx_attempt_status_updated", table_name="execution_attempts")
    op.drop_index("idx_attempt_job_created", table_name="execution_attempts")
    op.drop_table("execution_attempts")
