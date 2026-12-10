from datetime import date, datetime
from sqlalchemy import Date, DateTime, Integer, JSON, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from decimal import Decimal
from app.db.base import Base


class Cancellation(Base):
    __tablename__ = "order_cancellations"
    order_id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    actor: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(String)
    amount_cents: Mapped[int] = mapped_column(Integer)
    lines: Mapped[list] = mapped_column(JSON)


class Obligation(Base):
    __tablename__ = "recurring_obligations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    amount_cents: Mapped[int] = mapped_column(Integer)
    principal_cents: Mapped[int] = mapped_column(Integer)
    months: Mapped[int] = mapped_column(Integer)
    due: Mapped[date] = mapped_column(Date)
    ends: Mapped[date | None] = mapped_column(Date)


class CostRate(Base):
    __tablename__ = "cost_rates"
    __table_args__ = (UniqueConstraint("kind", "name", "unit", "effective"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    unit: Mapped[str] = mapped_column(String)
    effective: Mapped[date] = mapped_column(Date)
    dollars: Mapped[Decimal] = mapped_column(Numeric(14, 6))
