from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_employee, get_db, require_owner, require_roles
from app.core.constants import ACCESS_LABELS
from app.models.employee import Employee
from app.models.menu import MenuItem
from app.schemas.admin import EmployeeEdit, EmployeeIn, RecipeIn
from app.services import audit
from app.services.admin import (AdminError, add_employee, add_recipe, archive_employee, archive_recipe,
                                deactivate_employee, deactivate_recipe, force_clock_out, held_positions,
                                list_employees, list_recipes, on_clock, reactivate_employee, reactivate_recipe,
                                roster, update_employee, update_recipe)
from app.services.daily_reports import end_of_day
from app.services.stats import day_stats

router = APIRouter()


def _guard(action, *args, **kwargs):
    """Run a service call, turning AdminError into the matching HTTP error."""
    try:
        return action(*args, **kwargs)
    except AdminError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


def _who(employee) -> str:
    return f"{employee.code} {employee.name}"


def _roster_row(db: Session, employee_id: int) -> dict:
    return next(row for row in roster(db, include_archived=True) if row["id"] == employee_id)


def _recipe_row(db: Session, recipe_id: int) -> dict:
    return next(r for r in list_recipes(db, include_archived=True) if r["id"] == recipe_id)


# --- Floor management (owner and managers) ---------------------------------------------------

@router.get("/employees")
async def get_employees(
    role: str | None = None,
    db: Session = Depends(get_db),
    current_employee=Depends(get_current_employee),
) -> List[dict]:
    """Active employees (id, code, name, role), optionally filtered by role. Used to assign servers."""
    return [{"id": emp.id, "code": emp.code, "name": emp.name, "role": emp.role}
            for emp in list_employees(db, role)]


@router.get("/admin/on-clock")
async def get_on_clock(db: Session = Depends(get_db), current_employee=Depends(require_roles("admin"))) -> List[dict]:
    """Employees currently on the clock."""
    return on_clock(db)


@router.post("/admin/clock-out/{employee_id}")
async def clock_out(employee_id: int, db: Session = Depends(get_db),
                    actor=Depends(require_roles("admin"))) -> dict:
    """Clock an employee out (for someone who forgot, or left)."""
    try:
        force_clock_out(db, employee_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Employee is not on clock")
    target = db.get(Employee, employee_id)
    audit.record(db, actor, "labor.force_clock_out", f"Clocked out {_who(target)}")
    return {"clocked_out": True}


@router.get("/admin/stats")
def get_day_stats(
    day: Optional[date] = Query(None, alias="date", description="Business day (default today)"),
    _: Employee = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Sales, active tickets, and labor by hour for one business day."""
    return day_stats(db, day)


@router.post("/admin/end-of-day")
def run_end_of_day(
    day: Optional[date] = Query(None, alias="date", description="Business day (default today)"),
    actor: Employee = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    """Export the business day's summary, item sales and hourly figures to CSV files on the server."""
    result = end_of_day(db, day)
    reset = result.get("reset", {})
    audit.record(db, actor, "day.end_of_day", f"Ran end of day for {result['date']}",
                 f"clocked out {reset.get('clocked_out', 0)}, orders completed {reset.get('orders_completed', 0)}, "
                 f"tables closed {reset.get('tables_closed', 0)}")
    return result


# --- KISoffice: the employee database (owner only) -------------------------------------------

def _card(employee: Employee) -> dict:
    """The fields of an employee card that the audit log compares before and after an edit."""
    return {"name": employee.name, "access": ACCESS_LABELS.get(employee.access, employee.access),
            "positions": ", ".join(held_positions(employee)), "address": employee.address,
            "date_of_birth": employee.dob, "hire_date": employee.hire_date}


@router.get("/admin/roster")
def get_roster(include_archived: bool = False, _: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    """Every employee with positions, access level, on-clock status and hours this week. Owner only."""
    return roster(db, include_archived=include_archived)


@router.post("/admin/employees", status_code=201)
def create_employee(data: EmployeeIn, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    """Add an employee card. The code is assigned from the main position; the PIN is a starter PIN."""
    employee = _guard(add_employee, db, data)
    audit.record(db, actor, "employee.create", f"Created the card for {_who(employee)}",
                 f"access: {ACCESS_LABELS[employee.access]}; positions: {', '.join(held_positions(employee))}; starter PIN issued")
    return {"id": employee.id, "code": employee.code, "name": employee.name, "positions": employee.positions,
            "access": employee.access}


@router.patch("/admin/employees/{employee_id}")
def update_employee_endpoint(employee_id: int, data: EmployeeEdit, actor: Employee = Depends(require_owner),
                             db: Session = Depends(get_db)):
    """Update an employee's card. Changing the access level is how permissions are granted and removed."""
    existing = db.get(Employee, employee_id)
    before = _card(existing) if existing else {}
    old_access = existing.access if existing else None
    employee = _guard(update_employee, db, employee_id, data, actor_id=actor.id)
    after = _card(employee)
    # A change of access level is its own entry (the positions that move with it are part of that entry)
    skip = ("access",)
    if employee.access != old_access:
        skip = ("access", "positions")
        audit.record(db, actor, "employee.access", f"Changed {_who(employee)} to {ACCESS_LABELS[employee.access]}",
                     audit.changes({k: before[k] for k in skip}, {k: after[k] for k in skip}))
    other = audit.changes({k: v for k, v in before.items() if k not in skip},
                          {k: v for k, v in after.items() if k not in skip}, private=("address", "date_of_birth"))
    if data.model_dump(exclude_unset=True).get("pin"):
        other = "; ".join(part for part in (other, "starter PIN issued" if employee.must_change_pin else "PIN changed") if part)
    if other:
        audit.record(db, actor, "employee.update", f"Edited the card for {_who(employee)}", other)
    return _roster_row(db, employee_id)


@router.post("/admin/employees/{employee_id}/deactivate")
def deactivate_employee_endpoint(employee_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    employee = _guard(deactivate_employee, db, employee_id)
    audit.record(db, actor, "employee.deactivate", f"Deactivated {_who(employee)}")
    return _roster_row(db, employee_id)


@router.post("/admin/employees/{employee_id}/reactivate")
def reactivate_employee_endpoint(employee_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    employee = _guard(reactivate_employee, db, employee_id)
    audit.record(db, actor, "employee.reactivate", f"Reactivated {_who(employee)}")
    return _roster_row(db, employee_id)


@router.post("/admin/employees/{employee_id}/archive")
def archive_employee_endpoint(employee_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    employee = _guard(archive_employee, db, employee_id)
    audit.record(db, actor, "employee.archive", f"Archived {_who(employee)}")
    return _roster_row(db, employee_id)


# --- KISoffice: recipes (owner only) ---------------------------------------------------------

def _recipe_card(item: MenuItem) -> dict:
    return {"name": item.name, "category": item.category, "price": f"${item.price_cents / 100:.2f}",
            "ingredients": ", ".join(f"{line.qty:g} {line.unit} {line.ingredient}" for line in item.recipe_lines)}


@router.get("/admin/recipes")
def get_recipes(include_archived: bool = False, _: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    return list_recipes(db, include_archived=include_archived)


@router.put("/admin/recipes/{recipe_id}")
def update_recipe_endpoint(recipe_id: int, data: RecipeIn, actor: Employee = Depends(require_owner),
                           db: Session = Depends(get_db)):
    existing = db.get(MenuItem, recipe_id)
    before = _recipe_card(existing) if existing else {}
    item = _guard(update_recipe, db, recipe_id, data)
    changed = audit.changes(before, _recipe_card(item))
    if changed:
        audit.record(db, actor, "recipe.update", f"Edited the recipe {item.name}", changed)
    return _recipe_row(db, recipe_id)


@router.post("/admin/recipes/{recipe_id}/deactivate")
def deactivate_recipe_endpoint(recipe_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    item = _guard(deactivate_recipe, db, recipe_id)
    audit.record(db, actor, "recipe.deactivate", f"Took {item.name} off the menu")
    return _recipe_row(db, recipe_id)


@router.post("/admin/recipes/{recipe_id}/reactivate")
def reactivate_recipe_endpoint(recipe_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    item = _guard(reactivate_recipe, db, recipe_id)
    audit.record(db, actor, "recipe.reactivate", f"Put {item.name} back on the menu")
    return _recipe_row(db, recipe_id)


@router.post("/admin/recipes/{recipe_id}/archive")
def archive_recipe_endpoint(recipe_id: int, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    item = _guard(archive_recipe, db, recipe_id)
    audit.record(db, actor, "recipe.archive", f"Archived the recipe {item.name}")
    return _recipe_row(db, recipe_id)


@router.post("/admin/recipes", status_code=201)
def create_recipe(data: RecipeIn, actor: Employee = Depends(require_owner), db: Session = Depends(get_db)):
    """Add a recipe with its price. Drinks go to the bar; food to the kitchen track of its category."""
    item = _guard(add_recipe, db, data)
    card = _recipe_card(item)
    audit.record(db, actor, "recipe.create", f"Added the recipe {item.name}",
                 f"category: {card['category']}; price: {card['price']}; ingredients: {card['ingredients']}")
    return {"id": item.id, "name": item.name, "category": item.category, "price_cents": item.price_cents}


# --- KISoffice: the audit log (owner only, read only) ----------------------------------------

@router.get("/admin/audit")
def get_audit_log(
    limit: int = Query(100, ge=1, le=500),
    before_id: Optional[int] = Query(None, description="Return entries older than this one (for paging)"),
    area: Optional[str] = Query(None, description="auth, employee, recipe, device, labor, order or day"),
    search: Optional[str] = Query(None, max_length=100),
    _: Employee = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Who did what and when, newest first. There is no way to change or delete an entry."""
    if area and area not in audit.AREAS:
        raise HTTPException(status_code=422, detail=f"area must be one of {', '.join(audit.AREAS)}")
    return {"areas": audit.AREAS, "entries": audit.entries(db, limit=limit, before_id=before_id, area=area, search=search)}
