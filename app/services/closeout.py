from fastapi import HTTPException
from sqlalchemy import text
from app.core.time import utcnow
from app.models import AuditEntry, Cancellation, Order


def lock_orders(db):
    # Older SQLite drivers defer BEGIN until the first write. Obtain the writer
    # lock before reading the state that gates cancellation or closeout.
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("UPDATE orders SET status=status WHERE 1=0"))
    else:
        db.execute(text("LOCK TABLE orders IN SHARE ROW EXCLUSIVE MODE"))


def cancellation_report(db, day):
    return [
        {
            "id": c.order_id,
            "at": c.at,
            "actor": c.actor,
            "reason": c.reason,
            "amount_cents": c.amount_cents,
            "items": c.lines,
        }
        for c in db.query(Cancellation).filter_by(day=day).order_by(Cancellation.at)
    ]


def cancel_check(db, order_id, actor, day, reason):
    reason = reason.strip()
    if not reason:
        raise HTTPException(422, "Enter a cancellation reason")
    lock_orders(db)
    order = db.get(Order, order_id)
    if not order or order.status != "open":
        raise HTTPException(409, "This check is no longer open")
    now = utcnow()
    lines = [
        {
            "id": line.id,
            "name": line.name,
            "qty": line.qty,
            "unit_cents": line.unit_price_cents,
            "voided": line.voided,
            "bumped": line.bumped_at is not None,
        }
        for line in order.items
    ]
    amount = sum(
        line["qty"] * line["unit_cents"] for line in lines if not line["voided"]
    )
    who = f"{actor.code} {actor.name}"
    db.add(
        Cancellation(
            order_id=order.id,
            actor=who,
            day=day,
            at=now,
            reason=reason,
            amount_cents=amount,
            lines=lines,
        )
    )
    db.add(
        AuditEntry(
            at=now,
            actor_id=actor.id,
            actor=who,
            action="order.cancel",
            summary=f"Canceled check #{order.id} at {order.party.seat}",
            detail=reason,
        )
    )
    order.status = "canceled"
    if not any(
        other.id != order.id and other.status == "open" for other in order.party.orders
    ):
        order.party.closed_at = now
    db.commit()
    return {"id": order_id, "amount_cents": amount}
