from datetime import date

from hris import app
from models import Employee, Payroll, db


def sign_in(client, employee_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(employee_id)
        session["_fresh"] = True


def test_payroll_history_shows_funding_and_cutoff_company_staff_comparisons():
    employee_ids = []
    with app.app_context():
        admin = Employee(
            first_name="History", last_name="Admin", role="admin",
            email="history-admin@example.test",
        )
        trece = Employee(
            first_name="Trece", last_name="Staff", role="staff",
            company="Trece-Uno", email="history-trece@example.test",
        )
        auto = Employee(
            first_name="Auto", last_name="Staff", role="staff",
            company="Auto-Expert", email="history-auto@example.test",
        )
        db.session.add_all([admin, trece, auto])
        db.session.flush()
        db.session.add_all([
            Payroll(
                employee_id=trece.id, cutoff_start=date(2026, 11, 21),
                cutoff_end=date(2026, 11, 27), gross_income=1100,
                total_deductions=250, net_pay=850, is_paid=True,
            ),
            Payroll(
                employee_id=auto.id, cutoff_start=date(2026, 11, 21),
                cutoff_end=date(2026, 11, 27), gross_income=900,
                total_deductions=200, net_pay=700, is_paid=True,
            ),
            Payroll(
                employee_id=trece.id, cutoff_start=date(2026, 11, 28),
                cutoff_end=date(2026, 12, 4), gross_income=1200,
                total_deductions=300, net_pay=900, is_paid=True,
            ),
            Payroll(
                employee_id=auto.id, cutoff_start=date(2026, 11, 28),
                cutoff_end=date(2026, 12, 4), gross_income=1100,
                total_deductions=300, net_pay=800, is_paid=False,
            ),
            Payroll(
                employee_id=trece.id, cutoff_start=date(2025, 12, 27),
                cutoff_end=date(2026, 1, 2), gross_income=1000,
                total_deductions=200, net_pay=800, is_paid=True,
            ),
        ])
        db.session.commit()
        admin_id = admin.id
        employee_ids = [admin.id, trece.id, auto.id]
    try:
        client = app.test_client()
        sign_in(client, admin_id)
        response = client.get("/admin/payroll-history")

        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Cash to prepare for staff pay" in html
        assert "Latest cutoff snapshot" in html
        assert "Per-employee cutoff comparison" in html
        assert "Monthly payroll totals" in html
        assert "Annual payroll totals" in html
        assert "Every cutoff by company" in html
        assert "1,700.00" in html
        assert "Trece-Uno" in html and "Auto Expert" in html
        assert "Draft net estimate" in html
        assert "1 finalized \u00b7 1 draft" in html
        assert "Trece Staff" in html and "Auto Staff" in html
        assert "850.00" in html
        assert "900.00" in html
        assert "800.00" in html
        assert "2025" in html and "2026" in html
        assert 'data-count-up="1700.00"' in html
    finally:
        with app.app_context():
            Payroll.query.filter(Payroll.employee_id.in_(employee_ids)).delete(synchronize_session=False)
            Employee.query.filter(Employee.id.in_(employee_ids)).delete(synchronize_session=False)
            db.session.commit()
