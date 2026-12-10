"""Stock receipts, shelf routes and physical count sheets."""

from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "stock_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String, unique=True, nullable=False),
        sa.Column("base", sa.String, nullable=False),
        sa.Column("units", sa.JSON, nullable=False),
    )
    op.create_table(
        "stock_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "item_id", sa.Integer, sa.ForeignKey("stock_items.id"), nullable=False
        ),
        sa.Column("at", sa.DateTime, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("reference", sa.String, nullable=False),
        sa.Column("actor", sa.String, nullable=False),
        sa.Column("quantity", sa.Numeric(22, 8), nullable=False),
        sa.Column("price", sa.Numeric(20, 8), nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
        sa.Column("request_id", sa.String, unique=True, nullable=False),
    )
    op.create_index("ix_stock_events_item_id", "stock_events", ["item_id"])
    op.create_table(
        "shelf_spots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("area", sa.String, nullable=False),
        sa.Column("rack", sa.String, nullable=False),
        sa.Column("shelf", sa.String, nullable=False),
        sa.Column("item_id", sa.Integer, sa.ForeignKey("stock_items.id")),
        sa.Column("units", sa.JSON, nullable=False),
    )
    op.create_table(
        "count_sheets",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("state", sa.String, nullable=False),
        sa.Column("started", sa.DateTime, nullable=False),
        sa.Column("submitted", sa.DateTime),
        sa.Column("accepted", sa.DateTime),
        sa.Column("reviewer", sa.String),
        sa.Column("entries", sa.JSON, nullable=False),
        sa.Column("report", sa.JSON),
    )


def downgrade():
    for table in ("count_sheets", "shelf_spots", "stock_events", "stock_items"):
        op.drop_table(table)
