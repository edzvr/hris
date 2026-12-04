import importlib
from datetime import date, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from unittest.mock import patch

from hris import (
    app,
    regular_day_pay,
    seed_ph_holidays,
    unworked_regular_holiday_dates,
)
from models import Attendance, AuditLog, Employee, db


@pytest.fixture
def nov30_records():
    with app.app_context():
        admin = Employee(
            first_name="Review", last_name="Admin", role="admin",
            company="Auto Expert", email="nov30-review-admin@example.test",
        )
        staff = Employee(
            first_name="Holiday", last_name="Staff", role="staff",
            company="Auto Expert", email="nov30-review-staff@example.test",
            daily_rate=600,
        )
        db.session.add_all([admin, staff])
        db.session.flush()
        attendance = Attendance(
            employee_id=staff.id, company=staff.company,
            date=date(2026, 11, 30), status="Present", hours=8,
            clock_in=datetime(2026, 11, 30, 8),
            clock_out=datetime(2026, 11, 30, 17),
        )
        db.session.add(attendance)
        db.session.commit()
        ids = admin.id, staff.id, attendance.id
    yield ids
    with app.app_context():
        db.session.rollback()
        AuditLog.query.filter(
            AuditLog.action.like(f"%employee #{ids[1]}")
        ).delete(synchronize_session=False)
        Attendance.query.filter_by(employee_id=ids[1]).delete(synchronize_session=False)
        Employee.query.filter(Employee.id.in_(ids[:2])).delete(synchronize_session=False)
        db.session.commit()


def signed_in(employee_id, *, csrf=None):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(employee_id)
        session["_fresh"] = True
        if csrf is not None:
            session["nov30_attendance_review_csrf"] = csrf
    return client


def test_admin_can_review_nov30_attendance_without_changing_payroll(nov30_records):
    admin_id, staff_id, attendance_id = nov30_records
    client = signed_in(admin_id, csrf="nov30-token")
    dashboard = client.get("/payroll_dashboard?cutoff_start=2026-11-28")
    assert dashboard.status_code == 200
    assert b"Nov. 30, 2026 Attendance Review" in dashboard.data
    assert b"Holiday Staff" in dashboard.data
    assert b"Approve Attendance" in dashboard.data

    response = client.post(
        f"/admin/attendance/nov-30-2026/{attendance_id}/approve",
        data={"csrf_token": "nov30-token", "cutoff_start": "2026-11-28"},
    )
    assert response.status_code == 302
    with app.app_context():
        attendance = db.session.get(Attendance, attendance_id)
        assert attendance.nov30_work_approved
        assert attendance.nov30_work_approved_by == admin_id
        assert attendance.nov30_work_approved_at is not None
        assert AuditLog.query.filter_by(
            employee_id=admin_id,
            action=f"Approved Nov. 30, 2026 attendance for employee #{staff_id}",
        ).count() == 1

    reviewed = client.get("/payroll_dashboard?cutoff_start=2026-11-28")
    assert b"Approved by Review Admin" in reviewed.data
    attendance_row = SimpleNamespace(
        date=date(2026, 11, 30),
        clock_in=datetime(2026, 11, 30, 8),
        clock_out=datetime(2026, 11, 30, 17),
        hours=8,
        nov30_work_approved=True,
    )
    with app.app_context(), patch(
        "hris.Holiday.query"
    ) as holidays, patch("hris.eligible_for_regular_holiday_pay", return_value=True):
        holidays.filter_by.return_value.first.return_value = SimpleNamespace(
            holiday_type="Regular Holiday"
        )
        assert regular_day_pay(attendance_row, 600) == 1200


def test_nov30_review_is_admin_only_and_scoped_to_the_date(nov30_records):
    admin_id, staff_id, attendance_id = nov30_records
    staff = signed_in(staff_id, csrf="nov30-token")
    endpoint = f"/admin/attendance/nov-30-2026/{attendance_id}/approve"
    form = {"csrf_token": "nov30-token", "cutoff_start": "2026-11-28"}
    assert staff.post(endpoint, data=form).status_code == 403

    admin = signed_in(admin_id, csrf="nov30-token")
    assert admin.post(endpoint, data={**form, "csrf_token": ""}).status_code == 400
    assert admin.post(endpoint, data={**form, "cutoff_start": "2026-11-21"}).status_code == 400
    assert admin.post(endpoint, data={**form, "cutoff_start": "2026-11-29"}).status_code == 400
    assert admin.get("/payroll_dashboard?cutoff_start=2026-11-21").status_code == 200
    assert b"Nov. 30, 2026 Attendance Review" not in admin.get(
        "/payroll_dashboard?cutoff_start=2026-11-21"
    ).data
    with app.app_context():
        attendance = db.session.get(Attendance, attendance_id)
        assert not attendance.nov30_work_approved


def test_migration_adds_approval_columns_idempotently():
    migration = importlib.import_module(
        "migrations.versions.d8a9b0c1d2e3_add_nov30_attendance_approval"
    )
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE employees (id INTEGER PRIMARY KEY)"))
        connection.execute(sa.text(
            "CREATE TABLE attendances (id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL)"
        ))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        columns = {
            column["name"]
            for column in sa.inspect(connection).get_columns("attendances")
        }
    assert {
        "nov30_work_approved",
        "nov30_work_approved_by",
        "nov30_work_approved_at",
    } <= columns


def test_unworked_nov30_holiday_pay_keeps_before_and_after_rule():
    with app.app_context():
        seed_ph_holidays()
        staff = Employee(
            first_name="Unworked", last_name="Holiday", role="staff",
            company="Auto Expert", daily_rate=600,
        )
        db.session.add(staff)
        db.session.flush()
        before = Attendance(
            employee_id=staff.id, company=staff.company,
            date=date(2026, 11, 28), status="Present",
            clock_in=datetime(2026, 11, 28, 8),
            clock_out=datetime(2026, 11, 28, 17),
        )
        after = Attendance(
            employee_id=staff.id, company=staff.company,
            date=date(2026, 12, 1), status="Present",
            clock_in=datetime(2026, 12, 1, 8),
            clock_out=datetime(2026, 12, 1, 17),
        )
        db.session.add_all([before, after])
        db.session.commit()
        staff_id = staff.id
        try:
            assert unworked_regular_holiday_dates(
                staff, date(2026, 11, 28), date(2026, 12, 5), [before, after]
            ) == [date(2026, 11, 30)]
            db.session.delete(after)
            db.session.commit()
            assert unworked_regular_holiday_dates(
                staff, date(2026, 11, 28), date(2026, 12, 5), [before]
            ) == []
        finally:
            db.session.rollback()
            Attendance.query.filter_by(employee_id=staff_id).delete(synchronize_session=False)
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.commit()
