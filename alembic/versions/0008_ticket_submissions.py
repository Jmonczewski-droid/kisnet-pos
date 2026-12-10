"""Remember completed ticket sends for safe retries."""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ticket_submissions",
        sa.Column("request_id", sa.String(36), primary_key=True),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("party_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("response", sa.String(), nullable=True),
    )


def downgrade():
    op.drop_table("ticket_submissions")
