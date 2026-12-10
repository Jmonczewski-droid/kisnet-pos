from fastapi import APIRouter, Depends, HTTPException, status, Header
from sqlalchemy.orm import Session
from app.db.base import get_db
from app.schemas.auth import ClockInIn, EmployeeOut, TokenOut, ClockedOutOut, PinChangeIn, OtpIn
from app.services.auth import (clock_in, login, clock_out, logout, preview_clock_in, open_entry_for, AuthError,
                               get_employee_by_token, change_pin, totp_status, totp_setup, totp_enable, totp_disable)
from app.core.time import utcnow
from app.api.deps import get_current_employee
from app.models.employee import Employee
from app.models.time_entry import TimeEntry
from app.services import audit


router = APIRouter()


def _http(error: AuthError) -> HTTPException:
    """AuthError as an HTTP error; the reason code travels in a header so the screens can act on it."""
    headers = {"X-Error-Code": error.code} if error.code else None
    return HTTPException(status_code=error.status_code, detail=error.detail, headers=headers)

@router.post("/clock-in")
def clock_in_endpoint(clock_in_data: ClockInIn, db: Session = Depends(get_db)):
    """Clock in without logging in. Returns the employee, the position and the clock-in time."""
    try:
        entry = clock_in(db, clock_in_data.code, clock_in_data.pin, clock_in_data.position)
    except AuthError as e:
        raise _http(e)
    employee = db.get(Employee, entry.employee_id)
    return {"employee": EmployeeOut.model_validate(employee), "position": entry.position,
            "clocked_in_at": entry.clocked_in_at}


@router.post("/login", response_model=TokenOut)
def login_endpoint(clock_in_data: ClockInIn, db: Session = Depends(get_db)):
    """Log in to a station. The person must already be on the clock."""
    try:
        employee, token = login(db, clock_in_data.code, clock_in_data.pin, clock_in_data.otp)
    except AuthError as e:
        raise _http(e)
    audit.record(db, employee, "auth.login", f"Logged in at a station as {employee.role}")
    return TokenOut(token=token, employee=EmployeeOut.model_validate(employee))


@router.post("/preview")
def preview_endpoint(clock_in_data: ClockInIn, db: Session = Depends(get_db)):
    """Check code and PIN and report whether the person is already on the clock. Changes nothing."""
    try:
        info = preview_clock_in(db, clock_in_data.code, clock_in_data.pin)
    except AuthError as e:
        raise _http(e)
    return {
        "employee": EmployeeOut.model_validate(info["employee"]),
        "positions": info["positions"],
        "on_clock": info["on_clock"],
        "clocked_in_at": info["clocked_in_at"],
        "now": utcnow(),
    }


@router.post("/change-pin")
def change_pin_endpoint(data: PinChangeIn, db: Session = Depends(get_db)):
    """An employee sets their own PIN, proving who they are with their code and current PIN."""
    try:
        employee = change_pin(db, data.code, data.pin, data.new_pin)
    except AuthError as e:
        raise _http(e)
    audit.record(db, employee, "auth.pin_change", "Chose a new PIN")
    return {"changed": True}


def _real_employee(db: Session, user) -> Employee:
    return db.get(Employee, user.id)


@router.get("/totp")
def totp_status_endpoint(user=Depends(get_current_employee), db: Session = Depends(get_db)):
    """Whether the signed-in person has two-step sign-in on."""
    return totp_status(_real_employee(db, user))


@router.post("/totp/setup")
def totp_setup_endpoint(user=Depends(get_current_employee), db: Session = Depends(get_db)):
    """Owner only: a new authenticator key (with QR code). Takes effect once confirmed with a code."""
    try:
        return totp_setup(db, _real_employee(db, user))
    except AuthError as e:
        raise _http(e)


@router.post("/totp/enable")
def totp_enable_endpoint(data: OtpIn, user=Depends(get_current_employee), db: Session = Depends(get_db)):
    try:
        result = totp_enable(db, _real_employee(db, user), data.otp)
    except AuthError as e:
        raise _http(e)
    audit.record(db, user, "auth.two_step_on", "Turned on two-step sign-in")
    return result


@router.post("/totp/disable")
def totp_disable_endpoint(data: OtpIn, user=Depends(get_current_employee), db: Session = Depends(get_db)):
    try:
        result = totp_disable(db, _real_employee(db, user), data.otp)
    except AuthError as e:
        raise _http(e)
    audit.record(db, user, "auth.two_step_off", "Turned off two-step sign-in")
    return result


@router.post("/logout")
def logout_endpoint(employee: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    """End the session. The employee stays on the clock until they clock out from the Time Card."""
    logout(db, employee)
    return {"logged_out": True}


@router.post("/clock-out")
def clock_out_endpoint(authorization: str = Header(None), db: Session = Depends(get_db)):
    # Extract token
    if not authorization:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authorization header")
    
    try:
        token = authorization.split(" ")[1]
    except (IndexError, AttributeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authorization format")
    
    # Get employee by token
    employee = get_employee_by_token(db, token)
    
    if not employee:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        
    # Check if employee has an open time entry
    time_entry = db.query(TimeEntry).filter_by(employee_id=employee.id, clocked_out_at=None).first()
    
    if not time_entry:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Employee not clocked in")
        
    try:
        # Perform clock out
        clock_out(db, employee)
        return ClockedOutOut(clocked_out=True)
    except AuthError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.get("/me", response_model=EmployeeOut)
def get_me(authorization: str = Header(None), db: Session = Depends(get_db)):
    if not authorization:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authorization header")
    
    try:
        token = authorization.split(" ")[1]
    except (IndexError, AttributeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authorization format")
    
    employee = get_employee_by_token(db, token)
    if not employee:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
        
    return employee