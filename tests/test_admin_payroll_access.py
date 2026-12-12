from io import BytesIO
from datetime import date, datetime, timedelta
from unittest.mock import patch
from html.parser import HTMLParser
from flask import url_for

import hris
from hris import app, ensure_employee_hr_columns
from models import Attendance, Employee, LoanCheck, OTApplication, Payroll, PayslipVerification, db
from pypdf import PdfReader


class PayrollCardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards = {}
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'article' and 'payroll-row' in attrs.get('class', '').split():
            self.current = {
                'attrs': attrs, 'inputs': {}, 'details': [], 'actions': [],
                'text': [],
            }
            self.cards[attrs['data-employee']] = self.current
        if self.current is not None:
            if tag == 'input':
                self.current['inputs'][attrs.get('name')] = attrs
            elif tag == 'details':
                self.current['details'].append(attrs)
            elif tag in ('button', 'a'):
                self.current['actions'].append(attrs)

    def handle_endtag(self, tag):
        if tag == 'article':
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current['text'].append(data)


def log_in(client, employee):
    with client.session_transaction() as session:
        session['_user_id'] = str(employee.id)
        session['_fresh'] = True


def test_split_allowance_persists_and_appears_in_payslip_and_summary():
    start = date(2026, 12, 12)
    with app.app_context():
        admin = Employee(first_name='Split', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Split', last_name='Staff', role='staff', company='Trece-Uno',
            daily_rate=645, rice_allowance_per_day=175, de_minimis_split_start=start,
        )
        db.session.add_all([admin, staff])
        db.session.flush()
        admin_id, staff_id = admin.id, staff.id
        for day in (12, 14, 15, 16, 17, 18):
            db.session.add(Attendance(
                employee_id=staff.id, company='Trece-Uno', date=date(2026, 12, day),
                clock_in=datetime(2026, 12, day, 8), clock_out=datetime(2026, 12, day, 17),
                status='Present',
            ))
        record = Payroll(employee_id=staff.id, cutoff_start=start, cutoff_end=date(2026, 12, 18))
        db.session.add(record)
        db.session.flush()
        values = hris.calculate_payroll_snapshot(staff, record, start, start + timedelta(days=7))
        hris.save_payroll_snapshot(record, values)
        record.is_paid = True
        db.session.commit()
        client = app.test_client()
        log_in(client, admin)
    try:
        page = client.get(f'/payroll/{staff_id}?cutoff_start=2026-12-12')
        assert page.status_code == 200
        for text in ('Rice Subsidy', 'Laundry Allowance', 'Uniform Allowance', '735.00', '115.50', '199.50'):
            assert text in page.get_data(as_text=True)
        summary = client.get('/payroll/summary?company=Trece-Uno&cutoff_start=2026-12-12&view=true')
        assert summary.status_code == 200
        assert 'Laundry Allowance' in summary.get_data(as_text=True)
        pdf = client.get(f'/payroll/{staff_id}?cutoff_start=2026-12-12&download=true')
        assert pdf.status_code == 200
        text = ''.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf.data)).pages)
        assert all(label in text for label in ('Rice Subsidy', 'Laundry Allowance', 'Uniform Allowance'))
        with app.app_context():
            saved = Payroll.query.filter_by(employee_id=staff_id).one()
            assert saved.is_paid and saved.withholding_tax == 0
            assert hris.build_payslip_breakdown(db.session.get(Employee, staff_id), saved)['allowance_split']['categories'] == {
                'rice': 735, 'laundry': 115.5, 'uniform': 199.5,
            }
    finally:
        with app.app_context():
            PayslipVerification.query.filter_by(employee_id=staff_id).delete()
            Payroll.query.filter_by(employee_id=staff_id).delete()
            Attendance.query.filter_by(employee_id=staff_id).delete()
            Employee.query.filter(Employee.id.in_([admin_id, staff_id])).delete(synchronize_session=False)
            db.session.commit()


def test_allowance_split_activation_requires_admin_and_blocks_existing_finalized_payroll():
    with app.app_context():
        admin = Employee(first_name='Split', last_name='Admin', role='admin')
        staff = Employee(first_name='Split', last_name='Staff', role='staff',
                         company='Trece-Uno', rice_allowance_per_day=175)
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id
        client = app.test_client()
        log_in(client, admin)
    try:
        with client.session_transaction() as session:
            session['allowance_split_csrf'] = 'split-test-token'
            session['_user_id'] = str(staff_id)
        denied = client.post(
            f'/payroll/{staff_id}/enable-allowance-split',
            data={'allowance_split_csrf': 'split-test-token'},
        )
        assert denied.status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post(f'/payroll/{staff_id}/enable-allowance-split').status_code == 400
        response = client.post(
            f'/payroll/{staff_id}/enable-allowance-split',
            data={'allowance_split_csrf': 'split-test-token', 'cutoff_start': '2026-12-12'},
        )
        assert response.status_code == 302
        with app.app_context():
            employee = db.session.get(Employee, staff_id)
            assert employee.de_minimis_split_start == date(2026, 12, 12)
            employee.de_minimis_split_start = None
            db.session.add(Payroll(employee_id=staff_id, cutoff_start=date(2026, 12, 12),
                                   cutoff_end=date(2026, 12, 18), is_paid=True))
            db.session.commit()
        response = client.post(
            f'/payroll/{staff_id}/enable-allowance-split',
            data={'allowance_split_csrf': 'split-test-token', 'cutoff_start': '2026-12-12'},
            follow_redirects=True,
        )
        assert b'Finalized payroll exists' in response.data
        with app.app_context():
            assert db.session.get(Employee, staff_id).de_minimis_split_start is None
    finally:
        with app.app_context():
            Payroll.query.filter_by(employee_id=staff_id).delete()
            Employee.query.filter(Employee.id.in_([admin_id, staff_id])).delete(synchronize_session=False)
            db.session.commit()


def test_admin_can_grant_staff_admin_payroll_access_from_profile():
    with app.app_context():
        admin = Employee(first_name='Payroll', last_name='Owner', role='admin')
        staff = Employee(
            first_name='Payroll',
            last_name='Delegate',
            role='staff',
            company='Trece-Uno',
            job_description='Office Staff',
            employment_status='Regular',
            payroll_attendance_exempt=True,
        )
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id
    try:
        client = app.test_client()
        with app.app_context():
            admin = db.session.get(Employee, admin_id)
            log_in(client, admin)
        profile_page = client.get(f'/profile/{staff_id}')
        assert profile_page.status_code == 200
        assert b'Owner: exclude attendance pay and payroll summaries' not in profile_page.data
        response = client.post(
            f'/profile/{staff_id}',
            data={
                'first_name': 'Payroll',
                'last_name': 'Delegate',
                'job_description': 'Office Staff',
                'employment_status': 'Regular',
                'role': 'staff',
                'company': 'Trece-Uno',
                'admin_payroll_access': '1',
                'payroll_attendance_exempt': '1',
            },
        )
        assert response.status_code == 302
        with app.app_context():
            staff = db.session.get(Employee, staff_id)
            assert staff.admin_payroll_access is True
            assert staff.payroll_attendance_exempt is False
            log_in(client, staff)
        assert client.get('/payroll_dashboard').status_code == 403
        assert client.get('/payroll-loan-review').status_code == 200
        assert client.get(
            '/payroll/summary?company=Trece-Uno&view=true&cutoff_start=2026-10-03'
        ).status_code == 200
        summary_pdf = client.get(
            '/payroll/summary?company=Trece-Uno&cutoff_start=2026-10-03'
        )
        assert summary_pdf.status_code == 200
        assert summary_pdf.mimetype == 'application/pdf'
        assert summary_pdf.data.startswith(b'%PDF-')
        assert summary_pdf.headers['X-HRIS-Downloaded-By'] == 'Payroll Delegate (Staff)'
        downloaded_at = summary_pdf.headers['X-HRIS-Downloaded-At']
        assert datetime.strptime(
            downloaded_at, '%Y-%m-%d %I:%M:%S %p PHT'
        )
        summary_text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(summary_pdf.data)).pages
        )
        assert 'Downloaded at:' in summary_text
        assert 'Downloaded by: Payroll Delegate (Staff)' in summary_text
        assert downloaded_at in summary_text
        with app.app_context():
            verification = PayslipVerification.query.filter_by(
                document_type='payroll_summary',
                employee_id=staff_id,
            ).one()
            assert verification.document_label == 'Trece-Uno-2026-10-03'
        dashboard = client.get('/dashboard_staff').data
        assert b'Review Loan Deductions' in dashboard
        assert b'Cash Payroll Summary' in dashboard
        assert dashboard.index(b'Review Loan Deductions') < dashboard.index(
            b'<details class="dashboard-tools">'
        )
        assert b'Payroll Loan Review' in dashboard
        assert b'Cash Payroll Summary' in dashboard
    finally:
        with app.app_context():
            db.session.rollback()
            PayslipVerification.query.filter_by(employee_id=staff_id).delete()
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_staff_with_shared_payroll_access_are_not_owner_exempt_in_admin_payroll():
    with app.app_context():
        admin = Employee(first_name='Payroll', last_name='Owner', role='admin')
        karl = Employee(
            first_name='Karl',
            last_name='Ronquillo',
            role='staff',
            company='Trece-Uno',
            payroll_preparation_access=True,
            admin_payroll_access=True,
            payroll_attendance_exempt=True,
        )
        keira = Employee(
            first_name='Keira',
            last_name='Ronquillo',
            role='staff',
            company='Trece-Uno',
            payroll_preparation_access=True,
            admin_payroll_access=True,
            payroll_attendance_exempt=True,
        )
        owner = Employee(
            first_name='Payroll',
            last_name='Admin',
            role='admin',
            company='Trece-Uno',
            payroll_attendance_exempt=True,
        )
        db.session.add_all([admin, karl, keira, owner])
        db.session.commit()
        admin_id, karl_id, keira_id, owner_id = (
            admin.id, karl.id, keira.id, owner.id
        )

    try:
        with app.app_context():
            ensure_employee_hr_columns()
            assert db.session.get(Employee, karl_id).payroll_attendance_exempt is False
            assert db.session.get(Employee, keira_id).payroll_attendance_exempt is False
            assert db.session.get(Employee, owner_id).payroll_attendance_exempt is True

        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))
        response = client.get('/payroll_dashboard?cutoff_start=2026-10-03')
        assert response.status_code == 200
        assert b'2. Review and filter employees' in response.data
        assert b'Select all shown' in response.data
        assert b'days worked' in response.data
        assert b'<div class="payroll-amounts">' in response.data
        assert b'class="deduction-cell"' not in response.data
        assert b'SSS / Pag-IBIG loan' in response.data
        for contribution in ('SSS', 'PhilHealth', 'Pag-IBIG'):
            assert f'<dt>{contribution}</dt>'.encode() in response.data
        assert b'Karl Ronquillo' in response.data
        assert b'Keira Ronquillo' in response.data
        assert b'Finalize Payroll' in response.data
        assert b'Payroll Admin' not in response.data
        parser = PayrollCardParser()
        parser.feed(response.get_data(as_text=True))
        for employee_id, name, other_name in (
            (karl_id, 'Karl Ronquillo', 'Keira Ronquillo'),
            (keira_id, 'Keira Ronquillo', 'Karl Ronquillo'),
        ):
            card = parser.cards[str(employee_id)]
            text = ' '.join(card['text'])
            assert name in text
            assert other_name not in text
            assert 'Unpaid preview' in text
            assert all(label in text for label in ('Gross Income', 'Deductions', 'Net Pay'))
            assert 'Quick Edit' in text
            assert 'Advanced Adjustments' in text
            assert 'Payroll Actions' in text
            assert 'Payslip & History' in text
            assert 'Company loan' in text
            assert card['attrs']['data-company'] == 'trece'
            assert all('open' not in details for details in card['details'])
            for field in (
                'daily_rate', 'rice_allowance', 'incentives',
                'sss_loan', 'pagibig_loan', 'withholding_tax', 'liability_deduction',
                'cash_advance', 'other_deductions',
            ):
                assert f'{field}_{employee_id}' in card['inputs']
            assert f'loan_{employee_id}' not in card['inputs']
            assert f'loan_deduction_{employee_id}' not in card['inputs']
            assert card['inputs']['selected_employee_ids']['value'] == str(employee_id)
            with app.test_request_context():
                assert any(
                    action.get('formaction') == url_for(
                        'finalize_payroll', employee_id=employee_id
                    )
                    for action in card['actions']
                )
        assert f'name="loan_deduction_{karl_id}"'.encode() not in response.data
        assert f'name="loan_deduction_{keira_id}"'.encode() not in response.data
        assert response.data.count(b'Company loan') >= 2
        assert response.data.count(b'<section class="advanced-edit"') >= 2
        assert b'.payroll-cards { display:grid; grid-template-columns:minmax(0,1fr);' in response.data
        assert b'min-height:184px' in response.data
        assert b'grid-template-columns:repeat(3,minmax(0,1fr)); gap:4px;' in response.data
        assert b'<h3>Earnings</h3>' in response.data
        assert b'<h3>Deductions</h3>' in response.data
        assert b'.payroll-breakdown section:nth-child(2) dd { color: #b42318; }' in response.data
    finally:
        with app.app_context():
            db.session.rollback()
            for employee_id in (karl_id, keira_id, owner_id, admin_id):
                employee = db.session.get(Employee, employee_id)
                if employee:
                    db.session.delete(employee)
            db.session.commit()


def test_finalized_payroll_card_keeps_saved_amounts_and_locked_deductions():
    with app.app_context():
        admin = Employee(first_name='Card', last_name='Manager', role='admin')
        staff = Employee(
            first_name='Card', last_name='Employee', role='staff',
            company='Auto Expert', daily_rate=700,
        )
        record = Payroll(
            employee=staff, cutoff_start=date(2026, 10, 3),
            cutoff_end=date(2026, 10, 9), is_paid=True,
            gross_income=4200, total_deductions=500, net_pay=3700,
        )
        db.session.add_all([admin, staff, record])
        db.session.commit()
        admin_id, staff_id, record_id = admin.id, staff.id, record.id
        client = app.test_client()
        log_in(client, admin)
    try:
        response = client.get('/payroll_dashboard?cutoff_start=2026-10-03')
        assert response.status_code == 200
        assert b'Previous Finalized Payroll' in response.data
        assert b'No finalized payroll found for the previous cutoff.' in response.data
        parser = PayrollCardParser()
        parser.feed(response.get_data(as_text=True))
        card = parser.cards[str(staff_id)]
        text = ' '.join(card['text'])
        assert 'Finalized' in text
        for amount in ('4,200.00', '3,700.00'):
            assert amount in text
        assert '500.00' not in text
        assert card['attrs']['data-company'] == 'auto'
        for field in (
            'sss_loan', 'pagibig_loan', 'withholding_tax', 'liability_deduction',
            'cash_advance', 'other_deductions', 'loan', 'loan_deduction',
        ):
            assert f'{field}_{staff_id}' not in card['inputs']
        with app.test_request_context():
            assert any(
                action.get('formaction') == url_for('reopen_payroll', employee_id=staff_id)
                for action in card['actions']
            )
            assert any(
                action.get('href') == url_for('payroll', employee_id=staff_id, cutoff_start='2026-10-03')
                for action in card['actions']
            )
        payslip_page = client.get(
            f'/payroll/{staff_id}?cutoff_start=2026-10-03'
        )
        assert b'Download PDF' in payslip_page.data
        with app.app_context():
            saved = db.session.get(Payroll, record_id)
            assert (saved.gross_income, saved.total_deductions, saved.net_pay) == (4200, 500, 3700)
            assert saved.is_paid is True
    finally:
        with app.app_context():
            db.session.rollback()
            db.session.delete(db.session.get(Payroll, record_id))
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_company_loan_can_be_saved_from_reopened_detailed_payslip(monkeypatch):
    cutoff_start = date(2026, 10, 3)
    cutoff_end = cutoff_start + timedelta(days=6)
    with app.app_context():
        admin = Employee(first_name='Payroll', last_name='Editor', role='admin')
        staff = Employee(
            first_name='Payroll',
            last_name='Loan Staff',
            role='staff',
            company='Trece-Uno',
            daily_rate=600,
            loan_balance=1000,
        )
        payroll = Payroll(
            employee=staff,
            cutoff_start=cutoff_start,
            cutoff_end=cutoff_end,
            loan=500,
        )
        db.session.add_all([admin, staff, payroll])
        db.session.commit()
        admin_id, staff_id, payroll_id = admin.id, staff.id, payroll.id

    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))

        payroll_url = f'/payroll/{staff_id}?cutoff_start={cutoff_start.isoformat()}'
        response = client.get(payroll_url)
        assert response.status_code == 200
        assert b'name="loan_deduction"' in response.data
        assert b'name="sss_loan"' in response.data
        assert b'name="pagibig_loan"' in response.data
        assert b'Save Inputs & Preview Recalculation' in response.data

        response = client.post(
            f'/payroll/{staff_id}',
            data={
                'cutoff_start': cutoff_start.isoformat(),
                'save_payroll': '1',
                'loan_deduction': '300',
                'sss_loan': '25',
                'pagibig_loan': '20',
            },
            follow_redirects=True,
        )
        assert response.status_code == 200
        assert b'Draft Payroll Recalculation Preview' in response.data
        assert b'class="summary"' in response.data
        assert b'aria-labelledby="earnings-title"' in response.data
        assert b'aria-labelledby="deductions-title"' in response.data
        assert b'Save Draft' in response.data
        with client.session_transaction() as session:
            token = session['payroll_recalculation_csrf']
        response = client.post(
            f'/payroll/{staff_id}/recalculate',
            data={'cutoff_start': cutoff_start.isoformat(), 'csrf_token': token, 'approved': 'yes'},
        )
        assert response.status_code == 302
        with app.app_context():
            payroll = db.session.get(Payroll, payroll_id)
            assert payroll.loan == 300
            assert payroll.sss_loan == 25
            assert payroll.pagibig_loan == 20
            assert payroll.total_deductions == 345
            assert payroll.net_pay == -345
            assert payroll.is_paid is False

        response = client.post(
            f'/payroll/{staff_id}/finalize',
            data={'cutoff_start': cutoff_start.isoformat()}, follow_redirects=True,
        )
        assert response.status_code == 200
        assert b'name="loan_deduction"' not in response.data
        assert b'name="sss_loan"' not in response.data
        assert b'name="pagibig_loan"' not in response.data
        assert b'Reopen this finalized payroll to edit and save' in response.data

        monkeypatch.setattr(
            hris,
            'completed_cutoff',
            lambda: (cutoff_start, cutoff_start + timedelta(days=7)),
        )
        response = client.post(f'/payroll/{staff_id}/reopen')
        assert response.status_code == 302
        response = client.get(payroll_url)
        assert response.status_code == 200
        assert b'name="loan_deduction"' in response.data

        client.post(
            f'/payroll/{staff_id}',
            data={
                'cutoff_start': cutoff_start.isoformat(),
                'save_payroll': '1',
                'loan_deduction': '450',
            },
            follow_redirects=True,
        )
        with client.session_transaction() as session:
            token = session['payroll_recalculation_csrf']
        client.post(
            f'/payroll/{staff_id}/recalculate',
            data={'cutoff_start': cutoff_start.isoformat(), 'csrf_token': token, 'approved': 'yes'},
        )
        with app.app_context():
            payroll = db.session.get(Payroll, payroll_id)
            assert payroll.loan == 450
            assert payroll.sss_loan == 25
            assert payroll.pagibig_loan == 20
            assert payroll.total_deductions == 495
            assert payroll.net_pay == -495
            assert payroll.is_paid is False
        for user_id, downloader in (
            (staff_id, 'Payroll Loan Staff (Staff)'),
            (admin_id, 'Payroll Editor (Admin)'),
        ):
            with app.app_context():
                log_in(client, db.session.get(Employee, user_id))
            response = client.get(f'/payslip/{staff_id}/{payroll_id}/download')
            assert response.status_code == 200
            reader = PdfReader(BytesIO(response.data))
            pdf_text = '\n'.join(page.extract_text() or '' for page in reader.pages)
            assert f'Downloaded by: {downloader}' in pdf_text
            assert response.headers['X-HRIS-Downloaded-At'] in pdf_text
            assert 'Scan QR to verify.' in pdf_text
            assert any(
                obj.get_object().get('/Subtype') == '/Image'
                for obj in reader.pages[-1]['/Resources']['/XObject'].values()
            )
        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))
        response = client.get(payroll_url + '&download=true')
        assert response.status_code == 200
        reader = PdfReader(BytesIO(response.data))
        pdf_text = '\n'.join(page.extract_text() or '' for page in reader.pages)
        assert 'Downloaded by: Payroll Editor (Admin)' in pdf_text
        assert response.headers['X-HRIS-Downloaded-At'] in pdf_text
        assert 'Scan QR to verify' in pdf_text
    finally:
        with app.app_context():
            db.session.rollback()
            PayslipVerification.query.filter_by(payroll_id=payroll_id).delete()
            payroll = db.session.get(Payroll, payroll_id)
            staff = db.session.get(Employee, staff_id)
            admin = db.session.get(Employee, admin_id)
            if payroll:
                db.session.delete(payroll)
            if staff:
                db.session.delete(staff)
            if admin:
                db.session.delete(admin)
            db.session.commit()


def test_attendance_cutoff_report_searches_employee_and_includes_missing_punches():
    cutoff_start = date(2026, 10, 3)
    with app.app_context():
        admin = Employee(first_name='Attendance', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Attendance',
            last_name='Report Staff',
            role='staff',
            company='Trece-Uno',
        )
        complete = Attendance(
            employee=staff,
            date=cutoff_start,
            clock_in=datetime(2026, 10, 3, 8, 25),
            clock_out=datetime(2026, 10, 3, 12, 0),
            status='Late',
            hours=3.58,
        )
        missing_punch = Attendance(
            employee=staff,
            date=cutoff_start + timedelta(days=3),
            clock_in=None,
            clock_out=None,
            status='No In / No Out',
            hours=0,
        )
        rejected_sunday = Attendance(
            employee=staff,
            date=cutoff_start + timedelta(days=1),
            clock_in=datetime(2026, 10, 4, 7, 30),
            clock_out=datetime(2026, 10, 4, 12, 23),
            status='Present',
            hours=4.49,
            overtime_hours=0,
            ot_status='Rejected',
            is_restday_ot=False,
            is_holiday_ot=False,
            is_weekday_ot=False,
        )
        lunch_punch = Attendance(
            employee=staff,
            date=cutoff_start + timedelta(days=2),
            clock_in=datetime(2026, 10, 5, 7, 34),
            clock_out=datetime(2026, 10, 5, 12, 46),
            status='Present',
            hours=4.43,
        )
        db.session.add_all([
            admin, staff, complete, missing_punch, rejected_sunday, lunch_punch
        ])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id

    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))
        response = client.get(
            '/holiday_overtime?cutoff_start=2026-10-03&employee_search=Report'
        )
        assert response.status_code == 200
        assert b'Attendance Report by Cutoff' in response.data
        assert b'Attendance Report Staff' in response.data
        assert b'15' in response.data
        assert b'<td>4.00</td>' in response.data
        assert b'<td>Approved</td>' in response.data
        assert b'Rest Day' in response.data
        assert b'<td>Yes</td>' in response.data
        assert b'No In / No Out' not in response.data
        assert b'No In' in response.data
        assert b'No Out' in response.data
        assert b'Select all pending OT' not in response.data
        assert b'selected_attendance_ids' not in response.data

        csv_response = client.get(
            '/holiday_overtime?cutoff_start=2026-10-03'
            '&employee_search=Report&export=attendance_csv'
        )
        assert csv_response.status_code == 200
        assert b'Missing Clock In' in csv_response.data
        assert b'Attendance Report Staff' in csv_response.data
    finally:
        with app.app_context():
            db.session.rollback()
            staff = db.session.get(Employee, staff_id)
            admin = db.session.get(Employee, admin_id)
            if staff:
                Attendance.query.filter_by(employee_id=staff_id).delete()
                db.session.delete(staff)
            if admin:
                db.session.delete(admin)
            db.session.commit()


def test_trece_sunday_ot_application_must_start_after_scheduled_4_hour_shift():
    with app.app_context():
        staff = Employee(
            first_name='Sunday',
            last_name='Applicant',
            role='staff',
            company='Trece-Uno',
            email='sunday.applicant@example.com',
        )
        admin = Employee(first_name='Sunday', last_name='Admin', role='admin')
        db.session.add_all([staff, admin])
        db.session.commit()
        staff_id, admin_id = staff.id, admin.id

    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, staff_id))

        rejected = client.post(
            '/apply_ot',
            data={
                'ot_date': '2026-10-04',
                'start_time': '08:00',
                'end_time': '10:00',
                'reason': 'Regular Sunday hours',
            },
            follow_redirects=True,
        )
        assert rejected.status_code == 200
        with app.app_context():
            assert OTApplication.query.filter_by(employee_id=staff_id).count() == 0

        accepted = client.post(
            '/apply_ot',
            data={
                'ot_date': '2026-10-04',
                'start_time': '12:00',
                'end_time': '13:00',
                'reason': 'Approved overtime after the shift',
            },
        )
        assert accepted.status_code == 302
        with app.app_context():
            application = OTApplication.query.filter_by(employee_id=staff_id).first()
            assert application is not None
            assert application.start_time.strftime('%H:%M') == '12:00'
            application_id = application.id
            log_in(client, db.session.get(Employee, admin_id))
        with patch('hris.send_notification_email') as send_email:
            decision = client.post(
                f'/admin/ot_applications/{application_id}/approve'
            )
        assert decision.status_code == 302
        send_email.assert_called_once()
        assert send_email.call_args.args[0] == ['sunday.applicant@example.com']
        assert send_email.call_args.args[1] == 'OT application approved'
    finally:
        with app.app_context():
            db.session.rollback()
            OTApplication.query.filter_by(employee_id=staff_id).delete()
            employee = db.session.get(Employee, staff_id)
            if employee:
                db.session.delete(employee)
            admin = db.session.get(Employee, admin_id)
            if admin:
                db.session.delete(admin)
            db.session.commit()


def test_unselected_staff_cannot_open_admin_payroll_routes():
    with app.app_context():
        staff = Employee(
            first_name='Payroll',
            last_name='Unselected',
            role='staff',
            company='Auto Expert',
            admin_payroll_access=False,
        )
        db.session.add(staff)
        db.session.commit()
        staff_id = staff.id
    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, staff_id))
        assert client.get('/payroll_dashboard').status_code == 403
        assert client.get('/payroll-loan-review').status_code == 403
        assert client.get('/admin/payroll-history').status_code == 403
        assert client.post(
            '/payroll/bulk-finalize',
            data={'cutoff_start': '2026-10-03', 'selected_employee_ids': ['1']},
        ).status_code == 403
    finally:
        with app.app_context():
            db.session.rollback()
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.commit()


def test_payroll_preparer_sees_only_company_summary_and_admin_summary_is_grouped():
    with app.app_context():
        preparer = Employee(
            first_name='Payroll',
            last_name='Preparer',
            role='staff',
            company='Auto Expert',
            payroll_preparation_access=True,
        )
        staff = Employee(
            first_name='Company',
            last_name='Staff',
            role='staff',
            company='Auto Expert',
        )
        admin = Employee(
            first_name='Company',
            last_name='Admin',
            role='admin',
            company='Auto Expert',
            payroll_attendance_exempt=False,
        )
        delegate = Employee(
            first_name='Payroll',
            last_name='LoanReviewer',
            role='staff',
            company='Auto Expert',
            admin_payroll_access=True,
        )
        db.session.add_all([preparer, staff, admin, delegate])
        db.session.commit()
        preparer_id, staff_id, admin_id, delegate_id = (
            preparer.id, staff.id, admin.id, delegate.id
        )
    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, preparer_id))
        own_summary = client.get(
            '/payroll/summary?company=Auto+Expert&view=true&cutoff_start=2026-10-03'
        )
        assert own_summary.status_code == 200
        assert b'AUTO EXPERT PAYROLL SUMMARY' in own_summary.data
        assert b'Company Staff' in own_summary.data
        assert b'Company Admin' not in own_summary.data
        assert b'Payroll Summary' in client.get('/dashboard_staff').data
        assert client.get(
            '/payroll/summary?company=Trece-Uno&view=true&cutoff_start=2026-10-03'
        ).status_code == 403

        with app.app_context():
            log_in(client, db.session.get(Employee, delegate_id))
        delegate_summary = client.get(
            '/payroll/summary?company=Auto+Expert&view=true&cutoff_start=2026-10-03'
        )
        assert delegate_summary.status_code == 200
        assert b'Company Staff' in delegate_summary.data
        assert b'Company Admin' in delegate_summary.data
        assert b'Admin Payroll' in delegate_summary.data
        assert b'Staff Payroll' in delegate_summary.data
        assert b'Cash Payroll Summary' in client.get('/dashboard_staff').data
        assert b'Payroll Loan Review' in client.get('/dashboard_staff').data
        assert client.get('/payroll_dashboard').status_code == 403
        assert client.get(
            '/payroll/summary?company=Trece-Uno&view=true&cutoff_start=2026-10-03'
        ).status_code == 403
        assert client.post(
            '/payroll/bulk-finalize',
            data={'cutoff_start': '2026-10-03', 'selected_employee_ids': ['1']},
        ).status_code == 403

        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))
        admin_summary = client.get(
            '/payroll/summary?company=Auto+Expert&view=true&cutoff_start=2026-10-03'
        )
        assert admin_summary.status_code == 200
        assert b'Admin Payroll' in admin_summary.data
        assert b'Staff Payroll' in admin_summary.data
        assert admin_summary.data.index(b'Admin Payroll') < admin_summary.data.index(
            b'Staff Payroll'
        )
    finally:
        with app.app_context():
            db.session.rollback()
            db.session.delete(db.session.get(Employee, preparer_id))
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.delete(db.session.get(Employee, delegate_id))
            db.session.commit()


def test_payroll_cutoff_picker_shows_date_ranges_and_save_preserves_selection():
    with app.app_context():
        admin = Employee(first_name='Cutoff', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Rice',
            last_name='Default',
            role='staff',
            company='Trece-Uno',
            rice_allowance_per_day=0,
        )
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id
    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, admin_id))
        response = client.get('/payroll_dashboard?cutoff_start=2026-10-03')
        assert response.status_code == 200
        assert b'Select a payroll cutoff' in response.data
        assert b'Oct 03' in response.data
        assert b'Oct 09, 2026' in response.data
        assert b'Payroll allowance note' in response.data
        assert b'not extra salary or an automatic allowance' in response.data
        assert b'value="95"' in response.data
        assert b'Rice Ceiling / Month' not in response.data
        assert b'Rice De Minimis' not in response.data

        response = client.post(
            '/payroll_dashboard',
            data={'cutoff_start': '2026-10-03'},
        )
        assert response.status_code == 302
        assert response.location.endswith(
            '/payroll_dashboard?cutoff_start=2026-10-03'
        )
    finally:
        with app.app_context():
            db.session.rollback()
            admin = db.session.get(Employee, admin_id)
            staff = db.session.get(Employee, staff_id)
            if admin:
                db.session.delete(admin)
            if staff:
                db.session.delete(staff)
            if admin or staff:
                db.session.commit()


def test_loan_reviewer_only_sees_and_updates_loan_fields():
    with app.app_context():
        delegate = Employee(
            first_name='Loan',
            last_name='Reviewer',
            role='staff',
            company='Trece-Uno',
            admin_payroll_access=True,
            loan_balance=900,
        )
        owner = Employee(
            first_name='Private',
            last_name='Owner',
            role='admin',
            company='Trece-Uno',
            payroll_attendance_exempt=True,
            loan_balance=5000,
        )
        trece_admin_staff = Employee(
            first_name='Trece',
            last_name='AdminRole',
            role='admin',
            company='Trece-Uno',
            payroll_attendance_exempt=False,
        )
        other_company_staff = Employee(
            first_name='Auto',
            last_name='ExpertStaff',
            role='staff',
            company='Auto Expert',
            loan_balance=1200,
        )
        db.session.add_all([
            delegate, owner, trece_admin_staff, other_company_staff
        ])
        db.session.flush()
        payroll = Payroll(
            employee_id=delegate.id,
            cutoff_start=date(2026, 10, 3),
            cutoff_end=date(2026, 10, 9),
            loan=150,
            gross_income=12345,
            net_pay=10000,
        )
        owner_payroll = Payroll(
            employee_id=owner.id,
            cutoff_start=date(2026, 10, 3),
            cutoff_end=date(2026, 10, 9),
            loan=200,
            gross_income=54321,
            net_pay=50000,
        )
        db.session.add_all([payroll, owner_payroll])
        db.session.commit()
        delegate_id, owner_id, trece_admin_staff_id, other_company_staff_id = (
            delegate.id, owner.id, trece_admin_staff.id, other_company_staff.id
        )
        payroll_id, owner_payroll_id = payroll.id, owner_payroll.id

    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, delegate_id))
        response = client.get('/payroll-loan-review?cutoff_start=2026-10-03')
        assert response.status_code == 200
        assert b'Loan Reviewer' in response.data
        assert b'900.00' in response.data
        assert b'Auto Expertstaff' not in response.data
        assert b'1,200.00' not in response.data
        assert b'12,345' not in response.data
        assert b'Private Owner' not in response.data
        assert b'Trece Adminrole' not in response.data
        assert b'Admin Payroll' not in response.data
        assert client.get('/admin/payroll-history').status_code == 403
        summary = client.get(
            '/payroll/summary?company=Trece-Uno&view=true&cutoff_start=2026-10-03'
        )
        assert summary.status_code == 200
        assert b'Loan Reviewer' in summary.data
        assert b'Private Owner' not in summary.data
        assert b'Trece Adminrole' in summary.data
        assert b'Admin Payroll' in summary.data
        assert client.get(
            '/payroll/summary?company=Auto+Expert&view=true&cutoff_start=2026-10-03'
        ).status_code == 403

        response = client.post(
            '/payroll-loan-review',
            data={
                'cutoff_start': '2026-10-03',
                f'loan_balance_{delegate_id}': '700',
                f'loan_deduction_{delegate_id}': '350',
                f'loan_balance_{other_company_staff_id}': '0',
                f'loan_deduction_{other_company_staff_id}': '1200',
                f'daily_rate_{delegate_id}': '1',
            },
        )
        assert response.status_code == 302
        assert response.location.endswith(
            '/payroll-loan-review?cutoff_start=2026-10-03'
        )
        with app.app_context():
            delegate = db.session.get(Employee, delegate_id)
            other_company_staff = db.session.get(
                Employee, other_company_staff_id
            )
            payroll = db.session.get(Payroll, payroll_id)
            assert delegate.loan_balance == 900
            assert other_company_staff.loan_balance == 1200
            assert delegate.daily_rate == 695
            assert payroll.loan == 150
            assert payroll.gross_income == 12345
            assert payroll.net_pay == 10000
            check = LoanCheck.query.filter_by(employee_id=delegate_id).one()
            assert (check.balance, check.deduction) == (700, 350)
            assert LoanCheck.query.filter_by(employee_id=other_company_staff_id).count() == 0

        locked = client.get('/payroll-loan-review?cutoff_start=2026-10-03').get_data(as_text=True)
        assert f'name="loan_balance_{delegate_id}"' not in locked
        assert '₱350.00 — Submitted' in locked
        client.post('/payroll-loan-review', data={
            'cutoff_start': '2026-10-03',
            f'loan_balance_{delegate_id}': '1',
            f'loan_deduction_{delegate_id}': '1',
        })
        with app.app_context():
            assert LoanCheck.query.filter_by(employee_id=delegate_id).one().balance == 700
        assert client.post(
            f'/payroll-loan-review/check/{delegate_id}/unlock',
            data={'cutoff_start': '2026-10-03'},
        ).status_code == 403

        assert client.post(
            '/payroll/bulk-finalize',
            data={'cutoff_start': '2026-10-03', 'selected_employee_ids': [str(delegate_id)]},
        ).status_code == 403
        assert client.post(
            f'/payroll/{delegate_id}/finalize',
            data={'cutoff_start': '2026-10-03'},
        ).status_code == 403

        admin_client = app.test_client()
        with app.app_context():
            log_in(admin_client, db.session.get(Employee, owner_id))
        admin_payroll = admin_client.get(
            '/payroll_dashboard?cutoff_start=2026-10-03'
        )
        assert admin_payroll.status_code == 200
        assert b'Private Owner' not in admin_payroll.data
        assert b'Owner Monthly Contributions' not in admin_payroll.data
        assert b'Owner payroll is kept' not in admin_payroll.data

        review = admin_client.get('/payroll-loan-review?cutoff_start=2026-10-03').get_data(as_text=True)
        row = review[review.index('Loan Reviewer'):]
        row = row[:row.index('</tr>')]
        assert 'Mismatch' in row
        assert 'Staff: ₱700.00 / ₱350.00' in row
        stale = admin_client.post('/payroll-loan-review', data={
            'cutoff_start': '2026-10-03',
            f'loan_balance_{delegate_id}': '800',
            f'loan_deduction_{delegate_id}': '100',
            f'loan_balance_seen_{delegate_id}': '500.00',
        })
        assert stale.status_code == 302
        with app.app_context():
            assert db.session.get(Employee, delegate_id).loan_balance == 900
        assert admin_client.post(
            f'/payroll-loan-review/check/{delegate_id}/unlock',
            data={'cutoff_start': '2026-10-03'},
        ).status_code == 302
        with app.app_context():
            assert LoanCheck.query.filter_by(employee_id=delegate_id).count() == 0
    finally:
        with app.app_context():
            db.session.rollback()
            LoanCheck.query.filter_by(employee_id=delegate_id).delete()
            db.session.delete(db.session.get(Payroll, payroll_id))
            db.session.delete(db.session.get(Payroll, owner_payroll_id))
            db.session.delete(db.session.get(Employee, delegate_id))
            db.session.delete(db.session.get(Employee, owner_id))
            db.session.delete(db.session.get(Employee, trece_admin_staff_id))
            db.session.delete(db.session.get(Employee, other_company_staff_id))
            db.session.commit()


def test_loan_review_finalized_row_does_not_subtract_applied_deduction_twice():
    with app.app_context():
        reviewer = Employee(
            first_name='Applied', last_name='Loanreview', role='staff',
            company='Trece-Uno', admin_payroll_access=True, loan_balance=550,
        )
        db.session.add(reviewer)
        db.session.flush()
        payroll = Payroll(
            employee_id=reviewer.id, cutoff_start=date(2026, 10, 3),
            cutoff_end=date(2026, 10, 9), loan=450, loan_deduction_applied=True,
            is_paid=True,
        )
        db.session.add(payroll)
        db.session.commit()
        reviewer_id, payroll_id = reviewer.id, payroll.id

    try:
        client = app.test_client()
        with app.app_context():
            log_in(client, db.session.get(Employee, reviewer_id))
        html = client.get('/payroll-loan-review?cutoff_start=2026-10-03').get_data(as_text=True)
        row = html[html.index('Applied Loanreview'):]
        row = row[:row.index('</tr>')]
        assert '1,000.00' in row
        assert '450.00' in row
        assert '550.00' in row
        assert '100.00' not in row.replace('1,000.00', '')
    finally:
        with app.app_context():
            db.session.rollback()
            db.session.delete(db.session.get(Payroll, payroll_id))
            db.session.delete(db.session.get(Employee, reviewer_id))
            db.session.commit()
