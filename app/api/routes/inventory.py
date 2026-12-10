import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_employee, get_db, require_roles
from app.core.time import utcnow
from app.models import Order, OrderItem, OrderItemIngredient, RecipeLine
from app.models.inventory import CountSheet, ShelfSpot, StockEvent, StockItem

router = APIRouter(prefix="/inventory")
staff = Depends(get_current_employee)
manager = Depends(require_roles("admin"))
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Quantity = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=6)]


def require(condition, message, status=422):
    if not condition:
        raise HTTPException(status, message)


def lock(db):
    # Serialize count submissions, receipts and approvals before reading their current state.
    sql = (
        "UPDATE count_sheets SET state=state WHERE 1=0"
        if db.get_bind().dialect.name == "sqlite"
        else "LOCK TABLE count_sheets IN SHARE ROW EXCLUSIVE MODE"
    )
    db.execute(text(sql))


def dec(value):
    return Decimal(str(value))


def money(value):
    return (
        None
        if value is None
        else format(value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP), "f")
    )


def latest_price(db, item_id):
    return (
        db.query(StockEvent)
        .filter_by(item_id=item_id)
        .order_by(StockEvent.id.desc())
        .first()
    )


class SpotInput(BaseModel):
    area: Label
    rack: Label
    shelf: Label
    name: Label | None = None
    base: Label | None = None
    factors: dict[Label, Quantity] = Field(default_factory=dict)
    options: list[Label] = Field(default_factory=list)


@router.post("/spots")
def save_spot(data: SpotInput, actor=manager, db: Session = Depends(get_db)):
    lock(db)
    item = None
    if data.name:
        item = (
            db.query(StockItem)
            .filter(func.lower(StockItem.name) == data.name.lower())
            .first()
        )
        require(item or data.base, "Choose the unit used to track this item")
        base = item.base if item else data.base
        require(
            not data.base or data.base == base,
            "The item's base unit is already defined",
        )
        require(
            all(x > 0 for x in data.factors.values()),
            "Unit conversions must be positive",
        )
        factors = dict(item.units) if item else {}
        factors.update({u: str(v) for u, v in data.factors.items()})
        require(
            base not in factors or dec(factors[base]) == 1,
            "The base unit must equal one",
        )
        factors[base] = "1"
        require(
            data.options and all(o in factors for o in data.options),
            "Choose configured count units",
        )
        if not item:
            item = StockItem(name=data.name, base=base, units=factors)
            db.add(item)
        else:
            item.units = factors
        db.flush()
    spot = ShelfSpot(
        area=data.area,
        rack=data.rack,
        shelf=data.shelf,
        item_id=item.id if item else None,
        units=list(dict.fromkeys(data.options)),
    )
    db.add(spot)
    db.commit()
    return {"id": spot.id}


class MoveSpot(BaseModel):
    area: Label
    rack: Label
    shelf: Label


@router.patch("/spots/{ident}")
def move_spot(ident: int, data: MoveSpot, actor=manager, db: Session = Depends(get_db)):
    lock(db)
    spot = db.get(ShelfSpot, ident)
    require(spot, "Unknown shelf spot", 404)
    spot.area, spot.rack, spot.shelf = data.area, data.rack, data.shelf
    db.commit()
    return {"id": ident}


class ReceiptInput(BaseModel):
    request_id: UUID
    item_id: int
    reference: Label
    invoice_date: date
    quantity: Quantity
    unit: Label
    pack_size: Quantity
    unit_price: Quantity
    freight: Quantity = Decimal(0)
    override_price: Quantity | None = None


@router.post("/receipts")
def receipt(data: ReceiptInput, actor=manager, db: Session = Depends(get_db)):
    lock(db)
    key = str(data.request_id)
    details = data.model_dump(mode="json")
    old = db.query(StockEvent).filter_by(request_id=key).first()
    if old:
        require(
            old.details == details,
            "This entry identifier already belongs to a different receipt",
            409,
        )
        return {"id": old.id}
    item = db.get(StockItem, data.item_id)
    require(item, "Unknown stock item", 404)
    require(
        data.quantity > 0 and data.pack_size > 0,
        "Enter a positive quantity and pack conversion",
    )
    require(
        data.unit != item.base or data.pack_size == 1, "The base unit must equal one"
    )
    qty = data.quantity * data.pack_size
    cost = (
        (data.quantity * data.unit_price + data.freight) / qty
        if data.override_price is None
        else data.override_price
    )
    require(qty < 10**14 and cost < 10**12, "Receipt exceeds supported amount")
    item.units = {**item.units, data.unit: str(data.pack_size)}
    event = StockEvent(
        item_id=item.id,
        at=utcnow(),
        actor=actor.code,
        source="invoice",
        reference=data.reference,
        quantity=qty,
        price=cost,
        details=details,
        request_id=key,
    )
    db.add(event)
    db.commit()
    return {"id": event.id}


class PriceInput(BaseModel):
    item_id: int
    price: Quantity


@router.post("/price")
def change_price(data: PriceInput, actor=manager, db: Session = Depends(get_db)):
    from uuid import uuid4

    lock(db)
    require(db.get(StockItem, data.item_id), "Unknown stock item", 404)
    db.add(
        StockEvent(
            item_id=data.item_id,
            at=utcnow(),
            actor=actor.code,
            source="manual",
            reference="Cost adjustment",
            quantity=0,
            price=data.price,
            details={},
            request_id=str(uuid4()),
        )
    )
    db.commit()
    return {"saved": True}


def route_entries(db):
    rows = (
        db.query(ShelfSpot, StockItem)
        .outerjoin(StockItem, StockItem.id == ShelfSpot.item_id)
        .order_by(ShelfSpot.id)
    )
    entries = []
    for spot, item in rows:
        entries.append(
            {
                "spot": spot.id,
                "area": spot.area,
                "rack": spot.rack,
                "shelf": spot.shelf,
                "item": spot.item_id,
                "name": item.name if item else None,
                "base": item.base if item else None,
                "units": {u: item.units[u] for u in spot.units} if item else {},
                "count": None,
                "revision": 0,
            }
        )
    # Group repeated visits to a shelf in the original walk order.
    order = {}
    for e in entries:
        order.setdefault((e["area"], e["rack"], e["shelf"]), len(order))
    return sorted(entries, key=lambda e: order[(e["area"], e["rack"], e["shelf"])])


def active(db):
    return db.query(CountSheet).filter(CountSheet.state != "accepted").first()


@router.get("")
def overview(actor=staff, db: Session = Depends(get_db)):
    sheet = active(db)
    result = {
        "active": sheet.id if sheet else None,
        "state": sheet.state if sheet else None,
    }
    if actor.role == "admin":
        items = []
        prior = (
            db.query(CountSheet)
            .filter_by(state="accepted")
            .order_by(CountSheet.id.desc())
            .first()
        )
        for item in db.query(StockItem).order_by(StockItem.name):
            cost = latest_price(db, item.id)
            verified = (
                next((r for r in prior.report if r["item"] == item.id), None)
                if prior
                else None
            )
            on_hand = None
            if verified:
                purchased, used, missing = period_activity(
                    db, item, prior.submitted, utcnow()
                )
                if not missing:
                    on_hand = str(dec(verified["closing"]) + purchased - used)
            items.append(
                {
                    "on_hand": on_hand,
                    "id": item.id,
                    "name": item.name,
                    "base": item.base,
                    "units": item.units,
                    "price": str(cost.price) if cost else None,
                }
            )
        history = [
            {
                "at": e.at,
                "item": n,
                "reference": e.reference,
                "source": e.source,
                "quantity": str(e.quantity),
                "base": b,
                "price": str(e.price),
                "details": e.details,
            }
            for e, n, b in db.query(StockEvent, StockItem.name, StockItem.base)
            .join(StockItem, StockItem.id == StockEvent.item_id)
            .order_by(StockEvent.id.desc())
            .limit(50)
        ]
        result.update(
            items=items,
            history=history,
            spots=route_entries(db),
            recipes=[
                {"name": n, "unit": u}
                for n, u in db.query(RecipeLine.ingredient, RecipeLine.unit)
                .distinct()
                .order_by(RecipeLine.ingredient)
            ],
            reports=[
                {"id": s.id, "at": s.accepted}
                for s in db.query(CountSheet)
                .filter_by(state="accepted")
                .order_by(CountSheet.id.desc())
            ],
        )
    return result


@router.post("/counts")
def start(actor=staff, db: Session = Depends(get_db)):
    lock(db)
    current = active(db)
    if current:
        return {"id": current.id}
    entries = [r for r in route_entries(db) if r["item"]]
    require(entries, "Set up at least one shelf item first", 409)
    sheet = CountSheet(started=utcnow(), state="counting", entries=entries)
    db.add(sheet)
    db.commit()
    return {"id": sheet.id}


def get_sheet(db, ident):
    sheet = db.get(CountSheet, ident)
    require(sheet, "Count sheet not found", 404)
    return sheet


@router.get("/counts/{ident}")
def read_sheet(ident: int, actor=staff, db: Session = Depends(get_db)):
    sheet = get_sheet(db, ident)
    return {
        "id": sheet.id,
        "state": sheet.state,
        "entries": sheet.entries,
        "report": sheet.report if actor.role == "admin" else None,
    }


class EntryInput(BaseModel):
    revision: int
    amounts: dict[Label, Quantity]


@router.put("/counts/{ident}/entries/{spot}")
def save_entry(
    ident: int, spot: int, data: EntryInput, actor=staff, db: Session = Depends(get_db)
):
    lock(db)
    sheet = get_sheet(db, ident)
    require(sheet.state == "counting", "Count is closed for entry", 409)
    entries = list(sheet.entries)
    i = next((i for i, e in enumerate(entries) if e["spot"] == spot), None)
    require(i is not None, "Spot not on sheet", 404)
    e = entries[i]
    require(
        data.amounts and all(u in e["units"] for u in data.amounts),
        "Use the displayed count units",
    )
    amounts = {u: str(n) for u, n in data.amounts.items()}
    if data.revision != e["revision"]:
        require(
            e["count"] == amounts, "Someone changed this count. Reload to review.", 409
        )
        return {"revision": e["revision"]}
    entries[i] = {
        **e,
        "count": amounts,
        "revision": e["revision"] + 1,
        "counter": actor.code,
        "at": utcnow().isoformat(),
    }
    sheet.entries = entries
    db.commit()
    return {"revision": entries[i]["revision"]}


def period_activity(db, item, start, end):
    receipts = db.query(func.sum(StockEvent.quantity)).filter(
        StockEvent.item_id == item.id, StockEvent.at <= end
    )
    usage = (
        db.query(
            OrderItemIngredient.unit, func.sum(OrderItemIngredient.qty * OrderItem.qty)
        )
        .join(OrderItem, OrderItem.id == OrderItemIngredient.order_item_id)
        .join(Order, Order.id == OrderItem.order_id)
        .filter(
            func.lower(OrderItemIngredient.ingredient) == item.name.lower(),
            OrderItem.sent_at <= end,
            OrderItem.voided.is_(False),
            (Order.status != "canceled") | OrderItem.bumped_at.isnot(None),
        )
    )
    if start:
        receipts = receipts.filter(StockEvent.at > start)
        usage = usage.filter(OrderItem.sent_at > start)
    received = dec(receipts.scalar() or 0)
    used = Decimal(0)
    missing = []
    for unit, qty in usage.group_by(OrderItemIngredient.unit):
        if unit not in item.units:
            missing.append(unit)
        else:
            used += dec(qty) * dec(item.units[unit])
    return received, used, missing


def build_report(db, sheet):
    previous = (
        db.query(CountSheet)
        .filter_by(state="accepted")
        .order_by(CountSheet.id.desc())
        .first()
    )
    prior = {r["item"]: dec(r["closing"]) for r in previous.report} if previous else {}
    totals = defaultdict(Decimal)
    for e in sheet.entries:
        for unit, n in e["count"].items():
            totals[e["item"]] += dec(n) * dec(e["units"][unit])
    report = []
    for ident, closing in totals.items():
        item = db.get(StockItem, ident)
        received, used, missing = period_activity(
            db, item, previous.submitted if previous else None, sheet.submitted
        )
        opening = prior.get(ident)
        actual = opening + received - closing if opening is not None else None
        variance = used - actual if actual is not None and not missing else None
        report.append(
            {
                "item": ident,
                "name": item.name,
                "unit": item.base,
                "opening": None if opening is None else str(opening),
                "received": str(received),
                "closing": str(closing),
                "actual": None if actual is None else str(actual),
                "recipe": None if missing or opening is None else str(used),
                "missing_units": missing,
                "variance": None if variance is None else str(variance),
            }
        )
    return report


@router.post("/counts/{ident}/submit")
def submit(ident: int, actor=staff, db: Session = Depends(get_db)):
    lock(db)
    sheet = get_sheet(db, ident)
    if sheet.state == "counting":
        require(
            all(e["count"] is not None for e in sheet.entries),
            "Count every spot, including zeros",
            409,
        )
        sheet.submitted = utcnow()
        sheet.report = build_report(db, sheet)
        sheet.state = "review"
        db.commit()
    return {"state": sheet.state}


@router.post("/counts/{ident}/reopen")
def reopen(ident: int, actor=manager, db: Session = Depends(get_db)):
    lock(db)
    sheet = get_sheet(db, ident)
    require(sheet.state == "review", "Only a submitted count can be returned", 409)
    sheet.state = "counting"
    sheet.submitted = None
    sheet.report = None
    db.commit()
    return {"state": sheet.state}


@router.post("/counts/{ident}/accept")
def accept(ident: int, actor=manager, db: Session = Depends(get_db)):
    lock(db)
    sheet = get_sheet(db, ident)
    require(sheet.state in ("review", "accepted"), "Submit the count first", 409)
    if sheet.state == "review":
        rows = []
        for row in sheet.report:
            event = latest_price(db, row["item"])

            def value(field):
                return (
                    money(dec(row[field]) * event.price)
                    if event and row[field] is not None
                    else None
                )

            rows.append(
                {
                    **row,
                    "cost": str(event.price) if event else None,
                    "cost_source": event.source if event else None,
                    "cost_at": event.at.isoformat() if event else None,
                    "usage_value": value("actual"),
                    "variance_value": value("variance"),
                }
            )
        sheet.report = rows
        sheet.state = "accepted"
        sheet.accepted = utcnow()
        sheet.reviewer = actor.code
        db.commit()
    return {"state": sheet.state}


@router.get("/counts/{ident}/export")
def export(ident: int, actor=manager, db: Session = Depends(get_db)):
    sheet = get_sheet(db, ident)
    require(sheet.state == "accepted", "Accept this count first", 409)
    fields = [
        "name",
        "unit",
        "opening",
        "received",
        "closing",
        "actual",
        "recipe",
        "variance",
        "cost",
        "usage_value",
        "variance_value",
        "cost_source",
        "cost_at",
        "missing_units",
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(fields)
    for row in sheet.report:
        values = [row.get(k) for k in fields]
        for i in (0, 1):
            if values[i].lstrip().startswith(("=", "+", "-", "@")):
                values[i] = "'" + values[i]
        values[-1] = ", ".join(values[-1])
        writer.writerow(values)
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="inventory-usage-{ident}.csv"'
        },
    )
