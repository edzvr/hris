import json
import importlib
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from hris import app
from models import Employee, JobDescriptionOption, db
from utils.job_duties import JobDutiesGenerationError, generate_job_duties


@pytest.fixture
def people():
    with app.app_context():
        employees = [
            Employee(first_name="Test", last_name="Admin", role="admin"),
            Employee(first_name="Test", last_name="Driver", role="staff", company="Trece-Uno", job_description="Driver"),
            Employee(first_name="Test", last_name="Other", role="staff", company="Trece-Uno", job_description="Driver"),
            Employee(first_name="Test", last_name="Archived", role="staff", job_description="Driver", is_archived=True),
            Employee(first_name="Test", last_name="Pending", role="staff", job_description="Driver", registration_pending=True),
        ]
        db.session.add_all(employees)
        db.session.commit()
        ids = [employee.id for employee in employees]
    yield ids
    with app.app_context():
        db.session.rollback()
        Employee.query.filter(Employee.id.in_(ids)).delete(synchronize_session=False)
        db.session.commit()


def signed_in(employee_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(employee_id)
        session["_fresh"] = True
        session["job_duties_csrf"] = "test-token"
    return client


def test_admin_draft_publish_and_staff_visibility(people):
    admin_id, staff_id, other_id, archived_id, pending_id = people
    admin, staff, other = (signed_in(person_id) for person_id in (admin_id, staff_id, other_id))
    path = f"/admin/job-descriptions/{staff_id}/duties"
    form = {"csrf_token": "test-token", "job_title": "Driver", "duties": "Deliver safely", "action": "save"}
    listing = admin.get("/admin/job-descriptions")
    assert listing.status_code == 200
    assert b"Test Driver" in listing.data and b"Test Other" in listing.data
    assert b"Test Archived" not in listing.data and b"Test Pending" not in listing.data
    assert staff.get("/admin/job-descriptions").status_code == 403
    assert staff.post(path, data=form).status_code == 403
    assert admin.post(path, data={**form, "csrf_token": ""}).status_code == 400
    assert admin.post(f"/admin/job-descriptions/{archived_id}/duties", data=form).status_code == 404
    assert admin.post(f"/admin/job-descriptions/{pending_id}/duties", data=form).status_code == 404
    assert admin.post(path, data={**form, "duties": ""}, follow_redirects=True).data.find(
        b"1 to 6000 characters"
    ) >= 0
    assert admin.post(path, data=form).status_code == 302
    assert b"Deliver safely" in admin.get("/admin/job-descriptions").data
    assert b"Deliver safely" not in staff.get(f"/profile/{staff_id}").data
    assert b"Deliver safely" not in staff.get("/dashboard_staff").data
    assert admin.post(path, data={**form, "action": "publish"}).status_code == 302
    assert b"Deliver safely" in staff.get(f"/profile/{staff_id}").data
    assert b"Deliver safely" in staff.get("/dashboard_staff").data
    assert b"Deliver safely" not in other.get(f"/profile/{other_id}").data
    assert admin.post(path, data={**form, "duties": "Private new draft"}).status_code == 302
    visible = staff.get(f"/profile/{staff_id}").data
    assert b"Deliver safely" in visible and b"Private new draft" not in visible
    with app.app_context():
        employee = db.session.get(Employee, staff_id)
        employee.job_description = "Office Staff"
        db.session.commit()
    assert b"Deliver safely" not in staff.get("/dashboard_staff").data
    assert admin.post(path, data={**form, "action": "publish"}, follow_redirects=True).data.find(
        b"The job title changed"
    ) >= 0
    assert admin.post(path, data={"csrf_token": "test-token", "action": "unpublish"}).status_code == 302


def test_admin_can_still_add_job_description(people):
    admin = signed_in(people[0])
    name = "Test Maintenance Coordinator"
    try:
        assert admin.post("/admin/job-descriptions", data={"name": name}).status_code == 400
        assert admin.post("/admin/job-descriptions", data={"csrf_token": "test-token", "name": name}).status_code == 302
        with app.app_context():
            assert JobDescriptionOption.query.filter_by(name=name).count() == 1
    finally:
        with app.app_context():
            JobDescriptionOption.query.filter_by(name=name).delete()
            db.session.commit()


def test_generate_endpoint_requires_admin_and_does_not_save(people):
    admin_id, staff_id, *_ = people
    admin, staff = signed_in(admin_id), signed_in(staff_id)
    path = "/admin/job-descriptions/generate-duties"
    data = {"csrf_token": "test-token", "generic_title": "Delivery Driver"}
    assert staff.post(path, data=data).status_code == 403
    assert admin.post(path, data={**data, "csrf_token": ""}).status_code == 400
    assert admin.post(path, data={**data, "generic_title": ""}).status_code == 400
    with patch("hris.generate_job_duties", return_value="Drive safely") as generate:
        response = admin.post(path, data=data)
    assert response.json == {"duties": "Drive safely"}
    assert generate.call_args.args[0] == "Delivery Driver"
    with app.app_context():
        assert db.session.get(Employee, staff_id).job_duties_draft is None
    with patch("hris.generate_job_duties", side_effect=JobDutiesGenerationError("Unavailable")):
        assert admin.post(path, data=data).status_code == 503


def test_gemini_request_contains_only_generic_title():
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return json.dumps({"candidates": [{
                "finishReason": "STOP", "content": {"parts": [{"text": "Drive safely"}]}
            }]}).encode()

    with patch("utils.job_duties.urlopen", return_value=Response()) as urlopen:
        assert generate_job_duties("Driver", "fake-key") == "Drive safely"
    payload = json.loads(urlopen.call_args.args[0].data)
    assert payload["contents"][0]["parts"][0]["text"].endswith("Job title: Driver")
    with pytest.raises(JobDutiesGenerationError, match="not configured"):
        generate_job_duties("Driver", "")
    with patch("utils.job_duties.urlopen", return_value=Response()) as request:
        request.return_value.read = lambda: b'{"candidates":[]}'
        with pytest.raises(JobDutiesGenerationError, match="complete draft"):
            generate_job_duties("Driver", "fake-key")


def test_migration_adds_columns_and_is_idempotent():
    migration = importlib.import_module("migrations.versions.c7f8a9b0c1d2_add_employee_job_duties")
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE employees (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        columns = {column["name"] for column in sa.inspect(connection).get_columns("employees")}
    assert {"job_duties_draft", "job_duties_draft_title",
            "job_duties_published", "job_duties_published_title"} <= columns
