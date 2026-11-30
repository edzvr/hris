import io
from unittest.mock import patch

from hris import app
from models import AuditLog, Employee, Payroll, db


def registration_client():
    client = app.test_client()
    with client.session_transaction() as session:
        session["registration_csrf"] = "registration-token"
    return client


def test_registration_saves_job_description_separately_from_system_role():
    app.config["TESTING"] = True
    client = registration_client()
    form_data = {
        "csrf_token": "registration-token",
        "first_name": "Jamie",
        "last_name": "Sample",
        "dob": "1995-01-01",
        "role": "staff",
        "job_description": "Office Staff",
        "employment_status": "Probationary",
        "company": "Trece-Uno",
        "email": "jamie.sample@example.com",
        "password": "StrongPass1!",
        "contact_no": "09123456789",
        "date_started": "2020-01-01",
        "emergency_person": "Alex Sample",
        "emergency_contact": "09987654321",
    }

    with (
        patch("hris.db.session.add") as add,
        patch("hris.db.session.commit"),
    ):
        response = client.post("/register", data=form_data, follow_redirects=False)

    assert response.status_code == 302
    employee = add.call_args.args[0]
    assert employee.role == "staff"
    assert employee.registration_pending
    assert employee.job_description == "Office Staff"
    assert employee.employment_status == "Probationary"


def test_registration_requires_job_description():
    app.config["TESTING"] = True
    client = registration_client()
    form_data = {
        "csrf_token": "registration-token",
        "first_name": "Jamie",
        "last_name": "Sample",
        "dob": "1995-01-01",
        "role": "staff",
        "employment_status": "Regular",
        "company": "Trece-Uno",
        "email": "jamie.sample@example.com",
        "password": "StrongPass1!",
        "contact_no": "09123456789",
        "date_started": "2020-01-01",
        "emergency_person": "Alex Sample",
        "emergency_contact": "09987654321",
    }

    with patch("hris.db.session.add") as add:
        response = client.post("/register", data=form_data, follow_redirects=False)

    assert response.status_code == 302
    assert not add.called


def test_registration_rejects_unknown_employment_status():
    app.config["TESTING"] = True
    client = registration_client()
    form_data = {
        "csrf_token": "registration-token",
        "first_name": "Jamie",
        "last_name": "Sample",
        "dob": "1995-01-01",
        "role": "staff",
        "job_description": "Office Staff",
        "employment_status": "Manager",
        "company": "Trece-Uno",
        "email": "jamie.sample@example.com",
        "password": "StrongPass1!",
        "contact_no": "09123456789",
        "date_started": "2020-01-01",
        "emergency_person": "Alex Sample",
        "emergency_contact": "09987654321",
    }

    with patch("hris.db.session.add") as add:
        response = client.post("/register", data=form_data, follow_redirects=False)

    assert response.status_code == 302
    assert not add.called


def test_registration_requires_approval_and_never_grants_public_admin():
    with app.app_context():
        admin = Employee(first_name="Approval", last_name="Admin", role="admin", company="Trece-Uno")
        staff = Employee(first_name="Approval", last_name="Staff", role="staff", company="Trece-Uno")
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id

    client = registration_client()
    form = {
        "csrf_token": "registration-token",
        "first_name": "Pending", "last_name": "Applicant", "dob": "1995-01-01",
        "role": "staff", "job_description": "Office Staff", "employment_status": "Regular",
        "company": "Trece-Uno", "email": "pending-registration@example.test",
        "password": "StrongPass1!", "contact_no": "09123456789", "date_started": "2020-01-01",
        "emergency_person": "Sample Contact", "emergency_contact": "09987654321",
    }
    applicant_id = None
    try:
        no_token = dict(form, csrf_token="")
        assert client.post("/register", data=no_token).status_code == 400
        assert client.post("/register", data=dict(form, csrf_token="invalid")).status_code == 400
        assert client.post("/register", data=dict(form, role="admin")).status_code == 302
        with app.app_context():
            assert Employee.query.filter_by(email=form["email"]).first() is None

        with patch("werkzeug.datastructures.FileStorage.save") as save:
            assert client.post("/register", data={
                **form, "profile_pic": (io.BytesIO(b"not an image"), "unsafe.html")
            }, content_type="multipart/form-data").status_code == 302
            save.assert_not_called()
        with app.app_context():
            assert Employee.query.filter_by(email=form["email"]).first() is None

        assert client.post("/register", data=form).status_code == 302
        with app.app_context():
            applicant = Employee.query.filter_by(email=form["email"]).one()
            applicant_id = applicant.id
            assert applicant.registration_pending and applicant.role == "staff"

        response = client.post("/login", data={
            "action": "login", "email": form["email"], "password": form["password"]
        })
        assert b"Invalid email or password" in response.data
        with client.session_transaction() as session:
            session["_user_id"] = str(applicant_id)
            session["_fresh"] = True
        assert client.get(f"/payroll/{applicant_id}").status_code == 302

        admin_client = app.test_client()
        staff_client = app.test_client()
        for test_client, employee_id in ((admin_client, admin_id), (staff_client, staff_id)):
            with test_client.session_transaction() as session:
                session["_user_id"] = str(employee_id)
                session["_fresh"] = True
                session["employee_archive_csrf"] = "approval-token"
        path = f"/admin/approve_employee/{applicant_id}"
        assert staff_client.post(path, data={"csrf_token": "approval-token"}).status_code == 403
        assert admin_client.post(path).status_code == 400
        dashboard = admin_client.get("/dashboard_admin")
        assert b"Pending staff registrations (1)" in dashboard.data
        assert path.encode() in dashboard.data
        payroll = admin_client.get("/payroll_dashboard?cutoff_start=2026-11-21")
        assert b"Pending Applicant" not in payroll.data
        assert admin_client.post(path, data={"csrf_token": "approval-token"}).status_code == 302
        with app.app_context():
            approved = db.session.get(Employee, applicant_id)
            assert not approved.registration_pending and approved.role == "staff"
            assert Payroll.query.filter_by(employee_id=applicant_id).count() == 0
            assert AuditLog.query.filter_by(
                employee_id=admin_id, action=f"Approved staff registration #{applicant_id}"
            ).count() == 1
        fresh_client = app.test_client()
        assert fresh_client.post("/login", data={
            "action": "login", "email": form["email"], "password": form["password"]
        }).status_code == 302
        with fresh_client.session_transaction() as session:
            assert session["_user_id"] == str(applicant_id)
    finally:
        with app.app_context():
            db.session.rollback()
            AuditLog.query.filter(AuditLog.employee_id.in_([admin_id, staff_id, applicant_id])).delete(synchronize_session=False)
            Employee.query.filter(Employee.id.in_([admin_id, staff_id, applicant_id])).delete(synchronize_session=False)
            db.session.commit()
