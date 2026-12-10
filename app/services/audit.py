"""The audit log: a permanent record of who did what. Only the owner can read it; nobody can edit it."""
import logging
from typing import List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.audit import AuditEntry

logger = logging.getLogger(__name__)

# Areas shown as filters on the Audit Log screen: the part of an action before the dot
AREAS = {
    "auth": "Sign-in and security",
    "employee": "Employees and permissions",
    "recipe": "Recipes and menu",
    "device": "Devices",
    "labor": "Labor",
    "order": "Orders",
    "day": "End of day",
}

SERVER_CONSOLE = "Server console"


def _who(actor):
    """(employee id or None, readable name) for an employee, a device, or a plain label."""
    if actor is None:
        return None, "System"
    if isinstance(actor, str):
        return None, actor
    if hasattr(actor, "kind") and hasattr(actor, "jobs"):  # a Device
        return None, f"{'Monitor' if actor.kind == 'monitor' else 'Printer'}: {actor.name}"
    return getattr(actor, "id", None), f"{getattr(actor, 'code', '')} {getattr(actor, 'name', '')}".strip()


def record(session: Session, actor, action: str, summary: str, detail: Optional[str] = None) -> None:
    """Add one entry. A failure to write the log never undoes or blocks the action it describes."""
    try:
        actor_id, name = _who(actor)
        session.add(AuditEntry(at=utcnow(), actor_id=actor_id, actor=name, action=action,
                               summary=summary[:500], detail=(detail or None) and detail[:2000]))
        session.commit()
    except Exception:  # noqa: BLE001 - the action already happened; report and carry on
        session.rollback()
        logger.exception("Could not write audit entry %s: %s", action, summary)


def changes(before: dict, after: dict, private=()) -> str:
    """'field: old -> new' for every field that differs. Fields in `private` are named but their values are not copied."""
    parts = []
    for key in after:
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        label = key.replace("_", " ")
        parts.append(f"{label} changed" if key in private else f"{label}: {old if old not in (None, '') else '-'} -> {new if new not in (None, '') else '-'}")
    return "; ".join(parts)


def entries(session: Session, limit: int = 100, before_id: Optional[int] = None, area: Optional[str] = None,
            search: Optional[str] = None) -> List[dict]:
    """Newest first. `before_id` pages backwards; `area` and `search` narrow the list."""
    query = session.query(AuditEntry)
    if before_id:
        query = query.filter(AuditEntry.id < before_id)
    if area:
        query = query.filter(AuditEntry.action.like(f"{area}.%"))
    if search:
        like = f"%{search.strip()}%"
        query = query.filter(or_(AuditEntry.actor.ilike(like), AuditEntry.summary.ilike(like),
                                 AuditEntry.detail.ilike(like)))
    rows = query.order_by(AuditEntry.id.desc()).limit(max(1, min(limit, 500))).all()
    return [{"id": row.id, "at": row.at, "actor": row.actor, "action": row.action, "area": row.action.split(".")[0],
             "summary": row.summary, "detail": row.detail} for row in rows]
