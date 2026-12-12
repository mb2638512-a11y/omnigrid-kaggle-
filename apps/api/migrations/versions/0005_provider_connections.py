"""Add encrypted provider connection vault."""
from alembic import op
import sqlalchemy as sa

revision = "0005_provider_connections"
down_revision = "0004_execution_attempts"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "provider_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("provider_id", sa.String(80), nullable=False),
        sa.Column("account_label", sa.String(120), nullable=False),
        sa.Column("credentials_ciphertext", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column("last_tested_at", sa.String(40), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("capabilities_json", sa.Text(), nullable=True),
        sa.Column("quota_json", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','connected','error')",
            name="ck_provider_connection_status",
        ),
    )
    op.create_index(
        "idx_provider_connections_provider_created",
        "provider_connections",
        ["provider_id", "created_at"],
    )


def downgrade():
    op.drop_index("idx_provider_connections_provider_created", table_name="provider_connections")
    op.drop_table("provider_connections")
