from datetime import date, datetime, time, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from hris import app, auto_finalize_ready_payroll, build_company_payroll_summary
from models import Attendance, AuditLog, Employee, LeaveRequest, OTApplication, PasswordResetToken, Payroll, db


@pytest.fixture
def accounts():
    with app.app_context():
        admin = Employee(first_name="Archive", last_name="Admin", role="admin", company="Trece-Uno")
        staff = Employee(
            first_name="Archived", last_name="Person", role="staff",
            company="Trece-Uno", email="archive-test@example.test", daily_rate=645,
        )
        staff.set_password("Example!234")
        db.session.add_all([admin, staff])
        db.session.flush()
        db.session.add(Attendance(
            employee_id=staff.id, date=date(2026, 11, 27), status="Present",
            clock_in=datetime(2026, 11, 27, 8), clock_out=datetime(2026, 11, 27, 17),
        ))
        db.session.add(Payroll(
            employee_id=staff.id, cutoff_start=date(2026, 11, 21),
            cutoff_end=date(2026, 11, 27), is_paid=False, gross_income=645,
        ))
        db.session.add(PasswordResetToken(
            employee_id=staff.id, token="archive-test-token",
            expires_at=datetime.utcnow() + timedelta(days=1),
        ))
        db.session.commit()
        ids = {"admin": admin.id, "staff": staff.id}
    yield ids
    with app.app_context():
        db.session.rollback()
        PasswordResetToken.query.filter_by(employee_id=ids["staff"]).delete()
        Attendance.query.filter_by(employee_id=ids["staff"]).delete()
        Payroll.query.filter_by(employee_id=ids["staff"]).delete()
        AuditLog.query.filter(AuditLog.employee_id.in_(list(ids.values()))).delete(synchronize_session=False)
        Employee.query.filter(Employee.id.in_(list(ids.values()))).delete(synchronize_session=False)
        db.session.commit()


def signed_in(client, employee_id, csrf=None):
    with client.session_transaction() as session:
        session["_user_id"] = str(employee_id)
        session["_fresh"] = True
        if csrf:
            session["employee_archive_csrf"] = csrf


def test_archive_blocks_login_existing_sessions_and_preserves_history(accounts):
    admin = app.test_client()
    staff = app.test_client()
    signed_in(admin, accounts["admin"], "token")
    signed_in(staff, accounts["staff"])
    url = f"/admin/delete_employee/{accounts['staff']}"

    assert admin.post(url).status_code == 302
    assert staff.post(url, data={"csrf_token": "token"}).status_code == 403
    response = admin.post(url, data={"csrf_token": "token"})
    assert response.status_code == 302
    with app.app_context():
        employee = db.session.get(Employee, accounts["staff"])
        assert employee.is_archived and employee.archived_at is not None
        assert Attendance.query.filter_by(employee_id=employee.id).count() == 1
        assert Payroll.query.filter_by(employee_id=employee.id, is_paid=False).count() == 1
        assert PasswordResetToken.query.filter_by(employee_id=employee.id).one().used

    response = staff.get(f"/payroll/{accounts['staff']}")
    assert response.status_code == 302 and "/login" in response.location
    staff.get("/logout")
    response = staff.post("/login", data={
        "action": "login", "email": "archive-test@example.test", "password": "Example!234"
    })
    assert b"Invalid email or password" in response.data
    assert staff.get("/reset_password/archive-test-token").status_code == 302

    dashboard = admin.get("/dashboard_admin")
    assert b"Archived accounts" in dashboard.data
    assert f"/admin/restore_employee/{accounts['staff']}".encode() in dashboard.data
    payroll = admin.get("/payroll_dashboard?cutoff_start=2026-11-21")
    assert b"Archived Person" not in payroll.data
    with app.app_context(), patch("hris.payroll_auto_finalize_blockers", return_value=["test"]) as blockers:
        auto_finalize_ready_payroll(date(2026, 11, 27))
        assert all(call.args[0].id != accounts["staff"] for call in blockers.call_args_list)

    response = admin.post(
        f"/admin/restore_employee/{accounts['staff']}", data={"csrf_token": "token"}
    )
    assert response.status_code == 302
    with app.app_context():
        employee = db.session.get(Employee, accounts["staff"])
        assert not employee.is_archived and employee.archived_at is None
        assert Payroll.query.filter_by(employee_id=employee.id, is_paid=False).count() == 1
    assert staff.post("/login", data={
        "action": "login", "email": "archive-test@example.test", "password": "Example!234"
    }).status_code == 302


def test_admin_cannot_archive_own_account(accounts):
    admin = app.test_client()
    signed_in(admin, accounts["admin"], "token")
    response = admin.post(
        f"/admin/delete_employee/{accounts['admin']}", data={"csrf_token": "token"}
    )
    assert response.status_code == 302
    with app.app_context():
        assert not db.session.get(Employee, accounts["admin"]).is_archived


def test_archive_failure_rolls_back_access_and_reset_token(accounts):
    admin = app.test_client()
    signed_in(admin, accounts["admin"], "token")
    with patch("hris.db.session.commit", side_effect=[SQLAlchemyError("test failure"), None]):
        response = admin.post(
            f"/admin/delete_employee/{accounts['staff']}", data={"csrf_token": "token"}
        )
    assert response.status_code == 302
    with app.app_context():
        assert not db.session.get(Employee, accounts["staff"]).is_archived
        assert not PasswordResetToken.query.filter_by(employee_id=accounts["staff"]).one().used
        assert Payroll.query.filter_by(employee_id=accounts["staff"]).count() == 1


def test_archived_employee_history_is_visible_but_cannot_be_marked_paid(accounts):
    with app.app_context():
        employee = db.session.get(Employee, accounts["staff"])
        employee.is_archived = True
        employee.archived_at = datetime(2026, 12, 1)
        db.session.commit()
        start, end = date(2026, 11, 21), date(2026, 11, 28)
        assert accounts["staff"] in [
            row["employee"].id for row in build_company_payroll_summary("Trece-Uno", start, end)
        ]
        assert accounts["staff"] not in [
            row["employee"].id for row in build_company_payroll_summary(
                "Trece-Uno", start, end, active_only=True
            )
        ]
        assert accounts["staff"] not in [
            row["employee"].id for row in build_company_payroll_summary(
                "Trece-Uno", date(2026, 11, 28), date(2026, 12, 5)
            )
        ]
    admin = app.test_client()
    signed_in(admin, accounts["admin"])
    with patch("hris.completed_cutoff", return_value=(start, end)), \
            patch("hris.finalize_payroll_record") as finalize:
        assert admin.post("/payroll/summary/mark-paid", data={"company": "Trece-Uno"}).status_code == 302
        finalize.assert_not_called()
    with app.app_context():
        assert not Payroll.query.filter_by(employee_id=accounts["staff"]).one().is_paid


def test_archived_leave_history_remains_but_pending_cannot_be_reviewed(accounts):
    with app.app_context():
        pending = LeaveRequest(
            employee_id=accounts['staff'], leave_type='Vacation', days=1,
            start_date=date(2026, 11, 25), end_date=date(2026, 11, 25),
            status='Pending', reason='Pending archived leave',
        )
        approved = LeaveRequest(
            employee_id=accounts['staff'], leave_type='Vacation', days=1,
            start_date=date(2026, 11, 20), end_date=date(2026, 11, 20),
            status='Approved', reason='Historical archived leave',
        )
        employee = db.session.get(Employee, accounts['staff'])
        employee.is_archived = True
        employee.archived_at = datetime(2026, 12, 1)
        db.session.add_all([pending, approved])
        db.session.commit()
        pending_id = pending.id
    client = app.test_client()
    signed_in(client, accounts['admin'])
    try:
        page = client.get('/leave')
        assert page.status_code == 200
        assert b'Pending archived leave' not in page.data
        assert b'Historical archived leave' in page.data
        assert client.get(f'/approve_leave/{pending_id}').status_code == 302
        assert client.post(f'/reject_leave/{pending_id}', data={'reason': 'test'}).status_code == 302
        with app.app_context():
            assert db.session.get(LeaveRequest, pending_id).status == 'Pending'
    finally:
        with app.app_context():
            LeaveRequest.query.filter_by(employee_id=accounts['staff']).delete()
            db.session.commit()


def test_archived_pending_overtime_is_not_reviewable(accounts):
    with app.app_context():
        employee = db.session.get(Employee, accounts['staff'])
        employee.is_archived = True
        employee.archived_at = datetime(2026, 12, 1)
        application = OTApplication(
            employee_id=employee.id, ot_date=date(2026, 11, 27),
            start_time=time(17, 1), end_time=time(19), reason='Archived pending OT',
            status='Pending',
        )
        db.session.add(application)
        db.session.commit()
        application_id = application.id
    client = app.test_client()
    signed_in(client, accounts['admin'])
    try:
        page = client.get('/holiday_overtime?cutoff_start=2026-11-21')
        assert page.status_code == 200
        assert b'Archived pending OT' not in page.data
        assert client.post(f'/admin/ot_applications/{application_id}/approve').status_code == 302
        assert client.post('/admin/ot_applications/bulk', data={
            'action': 'approve', 'cutoff_start': '2026-11-21',
            'application_ids': str(application_id),
        }).status_code == 302
        with app.app_context():
            assert db.session.get(OTApplication, application_id).status == 'Pending'
    finally:
        with app.app_context():
            OTApplication.query.filter_by(employee_id=accounts['staff']).delete()
            db.session.commit()


def test_pending_archived_accounts_require_approval_after_restore(accounts):
    with app.app_context():
        db.session.get(Employee, accounts["staff"]).registration_pending = True
        db.session.commit()
    admin = app.test_client()
    staff = app.test_client()
    signed_in(admin, accounts["admin"], "token")
    signed_in(staff, accounts["staff"])
    assert staff.get(f"/payroll/{accounts['staff']}").status_code == 302
    assert staff.get("/reset_password/archive-test-token").status_code == 302
    with app.app_context():
        assert accounts["staff"] not in [
            row["employee"].id for row in build_company_payroll_summary(
                "Trece-Uno", date(2026, 11, 21), date(2026, 11, 28), include_admins=True
            )
        ]
        with patch("hris.payroll_auto_finalize_blockers", return_value=["test"]) as blockers:
            auto_finalize_ready_payroll(date(2026, 11, 27))
            assert all(call.args[0].id != accounts["staff"] for call in blockers.call_args_list)
    assert admin.post(
        f"/admin/delete_employee/{accounts['staff']}", data={"csrf_token": "token"}
    ).status_code == 302
    approve_path = f"/admin/approve_employee/{accounts['staff']}"
    assert admin.post(approve_path, data={"csrf_token": "token"}).status_code == 302
    with app.app_context():
        assert db.session.get(Employee, accounts["staff"]).registration_pending
    assert admin.post(
        f"/admin/restore_employee/{accounts['staff']}", data={"csrf_token": "token"}
    ).status_code == 302
    with patch("hris.db.session.commit", side_effect=[SQLAlchemyError("test failure"), None]):
        assert admin.post(approve_path, data={"csrf_token": "token"}).status_code == 302
    with app.app_context():
        employee = db.session.get(Employee, accounts["staff"])
        assert not employee.is_archived and employee.registration_pending
        assert not AuditLog.query.filter_by(
            employee_id=accounts["admin"],
            action=f"Approved staff registration #{accounts['staff']}",
        ).count()
