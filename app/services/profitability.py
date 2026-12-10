"""Monthly owner estimate using recorded check, recipe, timecard and rate data."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from sqlalchemy.orm import selectinload
from app.core.config import settings
from app.core.time import utcnow
from app.models import CostRate, Employee, Obligation, Order, OrderItem, TimeEntry
from app.services.reports import resolve_range


def cents(value):
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def monthly_estimate(db, month):
    first = month.replace(day=1)
    days = monthrange(first.year, first.month)[1]
    last = first.replace(day=days)
    start, end = resolve_range(first, last)
    zone = ZoneInfo(settings.BUSINESS_TIMEZONE)

    def local_day(moment):
        return moment.replace(tzinfo=timezone.utc).astimezone(zone).date()

    rates = {}
    for r in (
        db.query(CostRate)
        .filter(CostRate.effective <= last)
        .order_by(CostRate.effective.desc())
    ):
        rates.setdefault((r.kind, r.name, r.unit), []).append(r)
    missing = set()

    def rate(kind, name, unit, day):
        for r in rates.get((kind, name, unit), []):
            if r.effective <= day:
                return r.dollars
        missing.add(f"{kind}: {name} ({unit})")
        return Decimal(0)

    sales = (
        db.query(OrderItem)
        .join(Order)
        .filter(
            Order.status == "completed",
            Order.completed_at >= start,
            Order.completed_at < end,
            OrderItem.voided.is_(False),
        )
    )
    from sqlalchemy import func

    revenue = (
        sales.with_entities(
            func.sum(OrderItem.qty * OrderItem.unit_price_cents)
        ).scalar()
        or 0
    )
    food = Decimal(0)
    lines = (
        db.query(OrderItem)
        .join(Order)
        .options(selectinload(OrderItem.ingredients))
        .filter(
            OrderItem.sent_at >= start,
            OrderItem.sent_at < end,
            OrderItem.voided.is_(False),
            (Order.status != "canceled") | OrderItem.bumped_at.isnot(None),
        )
    )
    for line in lines:
        if not line.ingredients:
            missing.add(f"Recipe: {line.name}")
        for ing in line.ingredients:
            food += (
                rate("ingredient", ing.ingredient, ing.unit, local_day(line.sent_at))
                * Decimal(str(ing.qty))
                * line.qty
            )
    food_complete = not missing
    labor = Decimal(0)
    missing_pay = False
    shifts = (
        db.query(TimeEntry, Employee.code)
        .join(Employee, Employee.id == TimeEntry.employee_id)
        .filter(
            TimeEntry.clocked_in_at < end,
            (TimeEntry.clocked_out_at.is_(None)) | (TimeEntry.clocked_out_at > start),
        )
    )
    for shift, code in shifts:
        cursor = max(start, shift.clocked_in_at)
        stop = min(end, shift.clocked_out_at or utcnow())
        while cursor < stop:
            day = local_day(cursor)
            midnight = datetime.combine(day + timedelta(days=1), time.min, zone)
            until = min(stop, midnight.astimezone(timezone.utc).replace(tzinfo=None))
            hourly = rate("wage", code, "hour", day)
            missing_pay |= f"wage: {code} (hour)" in missing
            labor += hourly * Decimal(str((until - cursor).total_seconds())) / 3600
            cursor = until
    fixed = Decimal(0)
    cash_due = 0
    obligations = []
    for o in db.query(Obligation).order_by(Obligation.name):
        begins = o.due.replace(day=1)
        if begins > last or (o.ends and o.ends < first):
            continue
        active_days = (min(last, o.ends or last) - first).days + 1
        fixed += (
            Decimal(o.amount_cents - o.principal_cents)
            * active_days
            / (days * o.months)
        )
        elapsed = (first.year - begins.year) * 12 + first.month - begins.month
        due = first.replace(day=min(days, o.due.day))
        payable = elapsed % o.months == 0 and (not o.ends or due <= o.ends)
        if payable:
            cash_due += o.amount_cents
        obligations.append(
            {
                "id": o.id,
                "name": o.name,
                "category": o.category,
                "amount_cents": o.amount_cents,
                "months": o.months,
                "principal_cents": o.principal_cents,
                "due": o.due,
                "ends": o.ends,
                "due_this_month": due if payable else None,
            }
        )
    food_cents, wage_cents, fixed_cents = (
        cents(food * 100),
        cents(labor * 100),
        cents(fixed),
    )
    profit = None if missing else revenue - food_cents - wage_cents - fixed_cents
    return {
        "month": first,
        "sales_cents": revenue,
        "food_cents": food_cents if food_complete else None,
        "labor_cents": wage_cents if not missing_pay else None,
        "overhead_cents": fixed_cents,
        "obligations_due_cents": cash_due,
        "profit_cents": profit,
        "margin_percent": round(profit * 100 / revenue, 2)
        if profit is not None and revenue
        else None,
        "missing": sorted(missing),
        "obligations": obligations,
    }
