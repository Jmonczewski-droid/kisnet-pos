from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AuditEntry(Base):
    """One line of the audit log: who did what, and when. Entries are only ever added, never changed or removed."""
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, index=True)
    actor_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # employee id, when an employee did it
    actor: Mapped[str] = mapped_column(String)  # who, as it read at the time: "ADM1 Linda Park", "Monitor: Hot line", "Server console"
    action: Mapped[str] = mapped_column(String, index=True)  # "area.event", e.g. "employee.access", "order.void"
    summary: Mapped[str] = mapped_column(String)  # one plain sentence
    detail: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # what changed, old -> new
