"""Manager cancellations and owner cost records."""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "order_cancellations",
        sa.Column("order_id", sa.Integer, primary_key=True),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("at", sa.DateTime, nullable=False),
        sa.Column("actor", sa.String, nullable=False),
        sa.Column("reason", sa.String, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("lines", sa.JSON, nullable=False),
    )
    op.create_index("ix_order_cancellations_day", "order_cancellations", ["day"])
    op.create_table(
        "recurring_obligations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("category", sa.String, nullable=False),
        sa.Column("amount_cents", sa.Integer, nullable=False),
        sa.Column("principal_cents", sa.Integer, nullable=False),
        sa.Column("months", sa.Integer, nullable=False),
        sa.Column("due", sa.Date, nullable=False),
        sa.Column("ends", sa.Date),
    )
    op.create_table(
        "cost_rates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("unit", sa.String, nullable=False),
        sa.Column("effective", sa.Date, nullable=False),
        sa.Column("dollars", sa.Numeric(14, 6), nullable=False),
        sa.UniqueConstraint("kind", "name", "unit", "effective"),
    )


def downgrade():
    op.drop_table("cost_rates")
    op.drop_table("recurring_obligations")
    op.drop_table("order_cancellations")
