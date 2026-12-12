from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import template_rendered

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


def test_payroll_dashboard_company_cutoff_and_current_month_totals():
    month = datetime.now(ZoneInfo('Asia/Manila')).date().replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    previous_month = (month - timedelta(days=1)).replace(day=1)
    selected = previous_month + timedelta(days=(5 - previous_month.weekday()) % 7)
    current = month + timedelta(days=(5 - month.weekday()) % 7)
    ids = []
    with app.app_context():
        admin = Employee(first_name='Totals', last_name='Admin', role='admin')
        trece = Employee(first_name='Totals', last_name='Trece', role='staff', company='Trece')
        archived = Employee(first_name='Archived', last_name='Totals', role='staff',
                            company='Trece-Uno', is_archived=True)
        exempt = Employee(first_name='Exempt', last_name='Totals', role='staff',
                          company='Trece-Uno', payroll_attendance_exempt=True)
        auto = Employee(first_name='Totals', last_name='Auto', role='staff', company='Auto-Expert')
        db.session.add_all([admin, trece, archived, exempt, auto])
        db.session.flush()
        ids = [admin.id, trece.id, archived.id, exempt.id, auto.id]
        db.session.add_all([
            Payroll(employee_id=trece.id, cutoff_start=selected, cutoff_end=selected + timedelta(days=6),
                    gross_income=1100, net_pay=900, is_paid=True),
            Payroll(employee_id=archived.id, cutoff_start=selected, cutoff_end=selected + timedelta(days=6),
                    gross_income=500, net_pay=400, is_paid=True),
            Payroll(employee_id=exempt.id, cutoff_start=selected, cutoff_end=selected + timedelta(days=6),
                    gross_income=600, net_pay=500, is_paid=True),
            Payroll(employee_id=auto.id, cutoff_start=selected, cutoff_end=selected + timedelta(days=6),
                    gross_income=1700, net_pay=1400, is_paid=True),
            Payroll(employee_id=trece.id, cutoff_start=current, cutoff_end=current + timedelta(days=6),
                    gross_income=2000, net_pay=1800, is_paid=True),
            Payroll(employee_id=archived.id, cutoff_start=current, cutoff_end=current + timedelta(days=6),
                    gross_income=500, net_pay=400, is_paid=True),
            Payroll(employee_id=auto.id, cutoff_start=current, cutoff_end=current + timedelta(days=6),
                    gross_income=3000, net_pay=2400, is_paid=False),
            Payroll(employee_id=auto.id, cutoff_start=next_month, cutoff_end=next_month + timedelta(days=6),
                    gross_income=9999, net_pay=9999, is_paid=True),
        ])
        db.session.commit()

    captured = []
    def capture(sender, template, context, **extra):
        if template.name == 'payroll_dashboard.html':
            captured.append(context)

    template_rendered.connect(capture, app)
    try:
        client = app.test_client()
        sign_in(client, ids[0])
        response = client.get('/payroll_dashboard', query_string={'cutoff_start': selected.isoformat()})
        assert response.status_code == 200
        rows = {row['company']: row for row in captured[0]['company_payroll_totals']}
        assert captured[0]['payroll_current_month'] == month
        assert rows['Trece-Uno']['cutoff']['finalized'] == {'gross': 2200, 'net': 1800, 'count': 3}
        assert rows['Auto Expert']['cutoff']['finalized'] == {'gross': 1700, 'net': 1400, 'count': 1}
        assert rows['Trece-Uno']['month']['finalized'] == {'gross': 2500, 'net': 2200, 'count': 2}
        assert rows['Auto Expert']['month']['finalized'] == {'gross': 0, 'net': 0, 'count': 0}
        assert rows['Auto Expert']['month']['draft'] == {'gross': 3000, 'net': 2400, 'count': 1}
        html = response.get_data(as_text=True)
        assert 'Total including previews' in html
        assert 'Monthly totals include archived and payroll-exempt accounts' in html
        assert 'Saved drafts are separate; unsaved previews are not included' in html
    finally:
        template_rendered.disconnect(capture, app)
        with app.app_context():
            db.session.rollback()
            Payroll.query.filter(Payroll.employee_id.in_(ids)).delete(synchronize_session=False)
            Employee.query.filter(Employee.id.in_(ids)).delete(synchronize_session=False)
            db.session.commit()
