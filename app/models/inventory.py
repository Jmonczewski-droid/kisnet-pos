from datetime import datetime
from decimal import Decimal
from sqlalchemy import JSON, DateTime, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class StockItem(Base):
    __tablename__ = "stock_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    base: Mapped[str] = mapped_column(String)
    units: Mapped[dict] = mapped_column(JSON)


class StockEvent(Base):
    """An invoice receipt or a price-only owner adjustment."""

    __tablename__ = "stock_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("stock_items.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    source: Mapped[str] = mapped_column(String)
    reference: Mapped[str] = mapped_column(String)
    actor: Mapped[str] = mapped_column(String)
    quantity: Mapped[Decimal] = mapped_column(Numeric(22, 8))
    price: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    details: Mapped[dict] = mapped_column(JSON)
    request_id: Mapped[str] = mapped_column(String, unique=True)


class ShelfSpot(Base):
    __tablename__ = "shelf_spots"
    id: Mapped[int] = mapped_column(primary_key=True)
    area: Mapped[str] = mapped_column(String)
    rack: Mapped[str] = mapped_column(String)
    shelf: Mapped[str] = mapped_column(String)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("stock_items.id"))
    units: Mapped[list] = mapped_column(JSON)


class CountSheet(Base):
    __tablename__ = "count_sheets"
    id: Mapped[int] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String)
    started: Mapped[datetime] = mapped_column(DateTime)
    submitted: Mapped[datetime | None] = mapped_column(DateTime)
    accepted: Mapped[datetime | None] = mapped_column(DateTime)
    reviewer: Mapped[str | None] = mapped_column(String)
    entries: Mapped[list] = mapped_column(JSON)
    report: Mapped[list | None] = mapped_column(JSON)
