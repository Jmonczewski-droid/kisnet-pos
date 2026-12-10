import csv
import io
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.deps import get_db, require_owner, require_roles
from app.models import CostRate, Employee, Obligation, Order
from app.services.closeout import cancel_check, cancellation_report
from app.services.profitability import monthly_estimate

router = APIRouter()
owner = Depends(require_owner)
manager = Depends(require_roles("admin"))


class CancelIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    day: date


@router.post("/admin/checks/{order_id}/cancel")
def cancel(order_id: int, data: CancelIn, actor=manager, db: Session = Depends(get_db)):
    return cancel_check(db, order_id, actor, data.day, data.reason)


@router.get("/admin/checks/{order_id}")
def detail(order_id: int, actor=manager, db: Session = Depends(get_db)):
    order = db.get(Order, order_id)
    if not order:
        raise HTTPException(404, "Unknown check")
    return {
        "seat": order.party.seat,
        "status": order.status,
        "items": [
            {
                "name": i.name,
                "qty": i.qty,
                "voided": i.voided,
                "total": i.qty * i.unit_price_cents,
            }
            for i in order.items
        ],
    }


@router.get("/admin/cancellations")
def cancellations(day: date, actor=manager, db: Session = Depends(get_db)):
    return cancellation_report(db, day)


class ObligationIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    category: Literal["Utilities", "Insurance", "Rent", "Debt", "Other"]
    amount_cents: int = Field(ge=0, le=100000000000)
    principal_cents: int = Field(default=0, ge=0)
    months: Literal[1, 3, 12]
    due: date
    ends: date | None = None


@router.post("/owner/obligations")
def obligation(data: ObligationIn, actor=owner, db: Session = Depends(get_db)):
    if (
        not data.name.strip()
        or data.principal_cents > data.amount_cents
        or (data.principal_cents and data.category != "Debt")
        or (data.ends and data.ends < data.due)
    ):
        raise HTTPException(422, "Check the obligation name, dates and principal")
    db.add(Obligation(**data.model_dump()))
    db.commit()
    return {"saved": True}


@router.patch("/owner/obligations/{obligation_id}/end")
def end_obligation(
    obligation_id: int, ends: date, actor=owner, db: Session = Depends(get_db)
):
    row = db.get(Obligation, obligation_id)
    if row is None:
        raise HTTPException(404, "Unknown obligation")
    if ends < row.due:
        raise HTTPException(422, "End date must be on or after the first due date")
    row.ends = ends
    db.commit()
    return {"saved": True}


class RateIn(BaseModel):
    kind: Literal["ingredient", "wage"]
    name: str = Field(min_length=1, max_length=100)
    unit: str = Field(min_length=1, max_length=50)
    effective: date
    dollars: Decimal = Field(ge=0, max_digits=14, decimal_places=6)


@router.put("/owner/cost-rate")
def save_rate(data: RateIn, actor=owner, db: Session = Depends(get_db)):
    if data.kind == "wage" and (
        data.unit != "hour" or not db.query(Employee).filter_by(code=data.name).first()
    ):
        raise HTTPException(422, "Use the employee code and unit hour")
    key = data.model_dump(exclude={"dollars"})
    row = db.query(CostRate).filter_by(**key).first()
    if row:
        row.dollars = data.dollars
    else:
        db.add(CostRate(**data.model_dump()))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Rate changed concurrently; reload and try again")
    return {"saved": True}


@router.get("/owner/profitability")
def profitability(
    month: date, export: bool = False, actor=owner, db: Session = Depends(get_db)
):
    report = monthly_estimate(db, month)
    if not export:
        return report
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["Estimated monthly P&L", report["month"].isoformat()])
    writer.writerow(["Measure", "Dollars"])
    for key in ("sales", "food", "labor", "overhead", "profit", "obligations_due"):
        value = report[key + "_cents"]
        writer.writerow([key, "Incomplete" if value is None else f"{value / 100:.2f}"])
    writer.writerow(
        [
            "Estimated margin (%)",
            report["margin_percent"]
            if report["margin_percent"] is not None
            else "Unavailable",
        ]
    )
    for entry in report["missing"]:
        writer.writerow(["Missing cost record", entry])
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f"attachment; filename=estimated-pl-{month:%Y-%m}.csv"
        },
    )
