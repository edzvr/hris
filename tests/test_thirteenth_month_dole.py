import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from reportlab.pdfbase.pdfmetrics import stringWidth

from hris import (
    TRECE_WAGE_INCREASE_DATE,
    app,
    build_thirteenth_month_rows,
    daily_rate_on,
    peso_amount_in_words,
    record_daily_rate_change,
    seed_trece_minimum_wage_history,
    thirteenth_month_acknowledgment_pdf,
    thirteenth_month_pdf,
    thirteenth_month_report_end,
    thirteenth_month_receipt_body,
    thirteenth_month_review_fingerprint,
)
from models import Attendance, DailyRateHistory, Employee, Holiday, HRDocument, Payroll, PayslipVerification, ThirteenthMonthCommitment, ThirteenthMonthCommitmentRevision, ThirteenthMonthPayment, ThirteenthMonthPaymentRevision, ThirteenthMonthHistoricalBasis, ThirteenthMonthHistoricalRevision, ThirteenthMonthProvisionalTarget, ThirteenthMonthSILProposal, ThirteenthMonthChristmasBonus, db


@pytest.mark.parametrize(('amount', 'words'), [
    ('0.00', 'Zero pesos and zero centavos'),
    ('1.01', 'One peso and one centavo'),
    ('16622.57', 'Sixteen thousand six hundred twenty-two pesos and fifty-seven centavos'),
    ('1000000.00', 'One million pesos and zero centavos'),
    ('9.995', 'Ten pesos and zero centavos'),
])
def test_peso_amount_in_words(amount, words):
    assert peso_amount_in_words(amount) == words


def at(day, hour):
    return datetime.combine(day, datetime.min.time()).replace(hour=hour)


def free_weekday(start, used):
    day = start
    while day.weekday() == 6 or day in used or Holiday.query.filter_by(date=day).first():
        day = date.fromordinal(day.toordinal() + 1)
    return day


def cleanup(employee_id, holiday_id=None):
    db.session.rollback()
    ThirteenthMonthCommitment.query.filter_by(employee_id=employee_id).delete()
    ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=employee_id).delete()
    Payroll.query.filter_by(employee_id=employee_id).delete()
    DailyRateHistory.query.filter_by(employee_id=employee_id).delete()
    Attendance.query.filter_by(employee_id=employee_id).delete()
    if holiday_id:
        db.session.delete(db.session.get(Holiday, holiday_id))
    db.session.delete(db.session.get(Employee, employee_id))
    db.session.commit()


def test_thirteenth_month_uses_rate_in_effect_and_excludes_holiday_premium():
    with app.app_context():
        staff = Employee(first_name='Wage', last_name='History', role='staff',
                         company='Trece-Uno', daily_rate=645)
        db.session.add(staff)
        db.session.flush()
        old_day = free_weekday(date(2026, 10, 19), set())
        half_day = free_weekday(date(2026, 10, 20), {old_day})
        new_day = free_weekday(date(2026, 11, 2), set())
        holiday_day = free_weekday(date(2026, 9, 1), set())
        holiday = Holiday(date=holiday_day, description='Test special day',
                          holiday_type='Special Non-Working Holiday')
        db.session.add(holiday)
        db.session.add_all([
            DailyRateHistory(employee_id=staff.id, daily_rate=600, effective_date=date(2026, 1, 1)),
            DailyRateHistory(employee_id=staff.id, daily_rate=645, effective_date=TRECE_WAGE_INCREASE_DATE),
            Attendance(employee_id=staff.id, date=old_day, clock_in=at(old_day, 8),
                       clock_out=at(old_day, 17), status='Present', company='Trece-Uno'),
            Attendance(employee_id=staff.id, date=half_day, clock_in=at(half_day, 8),
                       clock_out=at(half_day, 12), status='Present', company='Trece-Uno'),
            Attendance(employee_id=staff.id, date=new_day, clock_in=at(new_day, 8),
                       clock_out=at(new_day, 17), status='Present', company='Trece-Uno'),
            Attendance(employee_id=staff.id, date=holiday_day, clock_in=at(holiday_day, 8),
                       clock_out=at(holiday_day, 17), status='Present', company='Trece-Uno'),
        ])
        db.session.commit()
        staff_id, holiday_id = staff.id, holiday.id

    try:
        with app.app_context():
            row = build_thirteenth_month_rows(2026, staff_id)[0]
        lines = {line['rate']: line for line in row['rate_lines']}
        assert lines[600.0]['days'] == 3 and lines[600.0]['amount'] == 1800.0
        assert lines[645.0]['days'] == 1 and lines[645.0]['amount'] == 645.0
        # 600 (full) + 300 (half day) + 600 (holiday at 1x only) + 645 (new rate)
        assert row['basic_pay'] == 2145.0
        assert row['short_deduction'] == 300.0
        assert row['holiday_days'] == 1
        assert row['holiday_excluded'] == 180.0
        assert row['thirteenth_month'] == round(2145.0 / 12, 2)
        assert row['coverage_start'] == holiday_day
    finally:
        with app.app_context():
            cleanup(staff_id, holiday_id)


def test_seed_sets_trece_600_before_oct_28_and_rate_changes_are_recorded():
    with app.app_context():
        trece = Employee(first_name='Seed', last_name='Trece', role='staff',
                         company='Trece-Uno', daily_rate=645)
        auto = Employee(first_name='Seed', last_name='Auto', role='staff',
                        company='Auto Expert', daily_rate=645)
        db.session.add_all([trece, auto])
        db.session.commit()
        trece_id, auto_id = trece.id, auto.id

    try:
        with app.app_context():
            seed_trece_minimum_wage_history()
            seed_trece_minimum_wage_history()
            trece = db.session.get(Employee, trece_id)
            auto = db.session.get(Employee, auto_id)
            assert DailyRateHistory.query.filter_by(employee_id=trece_id).count() == 2
            assert DailyRateHistory.query.filter_by(employee_id=auto_id).count() == 0
            assert daily_rate_on(trece, date(2026, 9, 15)) == 600.0
            assert daily_rate_on(trece, date(2026, 10, 27)) == 600.0
            assert daily_rate_on(trece, date(2026, 10, 28)) == 645.0
            assert daily_rate_on(auto, date(2026, 9, 15)) == 645.0

            record_daily_rate_change(auto, 645, 700, effective_date=date(2026, 12, 1))
            db.session.commit()
            assert daily_rate_on(auto, date(2026, 11, 30)) == 645.0
            assert daily_rate_on(auto, date(2026, 12, 1)) == 700.0
    finally:
        with app.app_context():
            DailyRateHistory.query.filter_by(employee_id=auto_id).delete()
            db.session.commit()
            cleanup(trece_id)
            cleanup(auto_id)


@pytest.fixture
def payroll_staff():
    with app.app_context():
        staff = Employee(first_name='Basic', last_name='Fallback', role='staff',
                         company='Trece-Uno', daily_rate=645)
        db.session.add(staff)
        db.session.commit()
        staff_id = staff.id
    yield staff_id
    with app.app_context():
        cleanup(staff_id)


def test_admin_can_view_and_download_individual_staff_report(payroll_staff):
    with app.app_context():
        admin = Employee(first_name='Report', last_name='Admin', role='admin')
        other = Employee(first_name='Other', last_name='Person', role='staff')
        db.session.add_all([admin, other])
        db.session.commit()
        admin_id, other_id = admin.id, other.id
    client = app.test_client()
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['_fresh'] = True
        overview = client.get('/13th-month?year=2026').get_data(as_text=True)
        assert f'employee_id={payroll_staff}' in overview
        assert 'Manage 13th-Month Records' in overview
        assert 'Unpaid absences, late time, half-day' not in overview

        report = client.get(f'/13th-month?year=2026&employee_id={payroll_staff}')
        assert report.status_code == 200
        assert b'Basic Fallback' in report.data and b'Other Person' not in report.data
        assert b'Manage 13th-Month Records' not in report.data
        assert f'name="employee_id" value="{payroll_staff}"'.encode() in report.data
        pdf = client.get(f'/13th-month?year=2026&employee_id={payroll_staff}&download=true')
        assert pdf.status_code == 200 and pdf.mimetype == 'application/pdf'
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.data)).pages)
        assert 'Basic Fallback' in text and 'Other Person' not in text
        with app.app_context():
            verification = PayslipVerification.query.filter_by(
                employee_id=payroll_staff, document_label=f'13thMonth-2026-{payroll_staff}'
            ).one()
            verification_id = verification.document_id
        verified = client.get(f'/verify-document/{verification_id}')
        assert verified.status_code == 200 and b'Basic Fallback' in verified.data
        assert client.get('/13th-month?year=2026&employee_id=invalid').status_code == 400
        assert client.get('/13th-month?year=2026&employee_id=99999999').status_code == 404

        with client.session_transaction() as session:
            session['_user_id'] = str(other_id)
        assert client.get(f'/13th-month?year=2026&employee_id={payroll_staff}').status_code == 403
        assert client.get(f'/13th-month?year=2026&employee_id={payroll_staff}&download=true').status_code == 403
    finally:
        with app.app_context():
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            PayslipVerification.query.filter_by(
                employee_id=payroll_staff, document_label=f'13thMonth-2026-{payroll_staff}'
            ).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()
            cleanup(other_id)


def saved_earnings(basic_pay):
    return json.dumps({
        'snapshot_version': 1, 'attendance_issues': [],
        'basic_pay': basic_pay, 'attendance_deduction': 0, 'regular_overtime': 800,
        'allowance': 300, 'rice_allowance': 200, 'incentives': 100,
    })


def test_late_cannot_be_offset_by_work_after_shift(payroll_staff):
    with app.app_context():
        day = free_weekday(date(2026, 10, 5), set())
        db.session.add(Attendance(
            employee_id=payroll_staff, date=day, company='Trece-Uno', status='Late',
            clock_in=at(day, 9), clock_out=at(day, 18),
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 564.38
        assert row['thirteenth_month'] == 47.03


def test_snapshot_deduction_reconciles_basic_and_ambiguous_deduction_is_rejected(payroll_staff):
    with app.app_context():
        snapshot = json.loads(saved_earnings(1200))
        snapshot.update(attendance_deduction=100, rest_day_pay=0, special_holiday=0, regular_holiday=0)
        payroll = Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 9, 5),
                          cutoff_end=date(2026, 9, 11), is_paid=True,
                          payslip_snapshot=json.dumps(snapshot))
        db.session.add(payroll)
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 1100
        snapshot['special_holiday'] = 300
        payroll.payslip_snapshot = json.dumps(snapshot)
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 0
        assert row['calculation_warnings']


def test_snapshot_comparison_uses_basic_after_attendance_deduction(payroll_staff):
    with app.app_context():
        day = free_weekday(date(2026, 10, 5), set())
        db.session.add(attended(payroll_staff, day, 12))
        snapshot = json.loads(saved_earnings(645))
        snapshot.update(attendance_deduction=322.5, rest_day_pay=0,
                        special_holiday=0, regular_holiday=0)
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=day,
            cutoff_end=day + timedelta(days=6), is_paid=True,
            payslip_snapshot=json.dumps(snapshot),
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 322.5
        assert not row['calculation_warnings']


@pytest.mark.parametrize('snapshot', [None, saved_earnings(500)])
def test_finalized_payroll_with_attendance_warns_when_unverified_or_lower(payroll_staff, snapshot):
    with app.app_context():
        day = free_weekday(date(2026, 10, 5), set())
        db.session.add(attended(payroll_staff, day))
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=day,
            cutoff_end=day + timedelta(days=6), is_paid=True,
            payslip_snapshot=snapshot,
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 645
        assert row['calculation_warnings']


def test_receipt_is_private_and_contains_computed_amount(payroll_staff, monkeypatch):
    year = datetime.now().year
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(year, 11, 1))
    with app.app_context():
        admin = Employee(first_name='Receipt', last_name='Admin', role='admin')
        other = Employee(first_name='Receipt', last_name='Other', role='staff')
        db.session.add_all([admin, other])
        db.session.add(Attendance(
            employee_id=payroll_staff, date=date(year, 1, 5),
            clock_in=datetime(year, 1, 5, 8), clock_out=datetime(year, 1, 5, 17),
            status='Present', company='Trece-Uno',
        ))
        db.session.commit()
        admin_id, other_id = admin.id, other.id
    client = app.test_client()
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['_fresh'] = True
            session['hr_document_csrf'] = 'receipt-token'
        response = client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': year,
        })
        assert response.status_code == 302
        with app.app_context():
            document = HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').one()
            doc_id = document.id
            assert 'PHP 53.75' in document.body
            assert 'not proof of payment' in document.body
            assert 'Net basic salary earned: PHP 645.00' in document.body
            assert 'Recorded absent:' in document.body and 'Late:' in document.body
            assert 'Payment method:' in document.body and 'Amount received (words):' in document.body
            assert 'Proposed' not in document.body
        assert response.location.endswith(f'#document-{doc_id}')
        page = client.get('/hr-documents').get_data(as_text=True)
        assert f'id="document-{doc_id}"' in page
        monkeypatch.setitem(app.view_functions['hr_documents'].__globals__,
                            'email_hr_document_to_company', lambda document: None)
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        assert client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': year,
        }).status_code == 403
        assert client.get(f'/hr-documents/{doc_id}/download').status_code == 404
        with client.session_transaction() as session:
            session['_user_id'] = str(other_id)
        assert client.get(f'/hr-documents/{doc_id}/download').status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        draft_pdf = client.get(f'/hr-documents/{doc_id}/download')
        assert draft_pdf.status_code == 200
        draft_page = PdfReader(BytesIO(draft_pdf.data)).pages[0]
        assert len(draft_page.images) >= 1
        draft_text = draft_page.extract_text()
        assert 'Net basic salary earned: PHP 645.00' in draft_text
        assert 'Amount received (words):' in draft_text
        assert client.post('/hr-documents', data={'action': 'issue', 'document_id': doc_id}).status_code == 400
        assert client.post('/hr-documents', data={
            'action': 'issue', 'document_id': doc_id, 'csrf_token': 'receipt-token',
        }).status_code == 302
        with app.app_context():
            commitment = ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff, year=year).one()
            assert float(commitment.guaranteed_amount) == 53.75
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        response = client.get(f'/hr-documents/{doc_id}/download')
        assert response.status_code == 200
        text = ''.join(page.extract_text() or '' for page in PdfReader(BytesIO(response.data)).pages)
        assert 'PHP 53.75' in text
        assert 'Authorized Employer Signature' in text
    finally:
        with app.app_context():
            HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').delete()
            PayslipVerification.query.filter_by(employee_id=payroll_staff).delete()
            ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.delete(db.session.get(Employee, other_id))
            db.session.commit()


def test_receipt_creation_rejects_incomplete_calculation(payroll_staff):
    year = datetime.now().year
    with app.app_context():
        admin = Employee(first_name='Incomplete', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=date(year, 1, 3),
            cutoff_end=date(year, 1, 9), is_paid=True, gross_income=500,
        ))
        db.session.commit()
        admin_id = admin.id
    client = app.test_client()
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['_fresh'] = True
            session['hr_document_csrf'] = 'receipt-token'
        response = client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': year,
        })
        assert response.location.endswith('#document-feedback')
        response = client.get(response.location)
        assert b'Receipt not created' in response.data
        assert b'Basic Fallback' in response.data
        assert b'Cutoff' in response.data and b'no completed attendance' in response.data
        assert b'The calculated payment is zero' in response.data
        assert b'13th-month report' in response.data
        with app.app_context():
            assert HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').count() == 0
    finally:
        with app.app_context():
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_group_acknowledgment_is_admin_only_and_marks_unverified_amounts(payroll_staff, monkeypatch):
    year = 2026
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 12))
    with app.app_context():
        admin = Employee(first_name='Sheet', last_name='Admin', role='admin')
        other = Employee(first_name='Other', last_name='Company', role='staff',
                         company='Auto Expert', daily_rate=645)
        db.session.add_all([admin, other])
        db.session.flush()
        admin_id, other_id = admin.id, other.id
        day = free_weekday(date(year, 1, 5), set())
        db.session.add_all([
            attended(payroll_staff, day),
            attended(other_id, day),
            Payroll(employee_id=payroll_staff, cutoff_start=day,
                    cutoff_end=day + timedelta(days=6), is_paid=True),
        ])
        db.session.commit()
    client = app.test_client()
    payload = {'year': year, 'company': 'Trece-Uno', 'employee_id': str(payroll_staff),
               'csrf_token': 'sheet-token', 'action': 'preview'}
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'sheet-token'
        assert client.post('/13th-month/acknowledgment', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        report = client.get(f'/13th-month?year={year}')
        assert report.status_code == 200
        assert b'Group Acknowledgment Sheet' in report.data and b'Needs review' in report.data
        assert b'Select all Trece-Uno staff' in report.data
        assert b'Select all Auto Expert staff' in report.data
        assert client.post('/13th-month/acknowledgment', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/acknowledgment', data={
            **payload, 'employee_id': [str(payroll_staff), str(other_id)],
        }).status_code == 400
        assert client.post('/13th-month/acknowledgment', data={
            **payload, 'employee_id': [str(payroll_staff), 'invalid'],
        }).status_code == 400
        response = client.post('/13th-month/acknowledgment', data=payload)
        assert response.status_code == 200 and response.mimetype == 'application/pdf'
        assert f'13th_Month_Acknowledgment_Trece-Uno_{year}_preview_DL_' in response.headers['Content-Disposition']
        other_preview = client.post('/13th-month/acknowledgment', data={
            **payload, 'company': 'Auto Expert', 'employee_id': str(other_id),
        })
        assert other_preview.status_code == 200
        assert f'13th_Month_Acknowledgment_Auto_Expert_{year}_preview_DL_' in other_preview.headers['Content-Disposition']
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.data)).pages)
        assert 'Basic Fallback' in text and 'Other Company' not in text
        assert 'PHP 53.75' in text and '* Needs review' not in text
        assert 'PREVIEW - NOT FOR SIGNATURE' in text
        assert 'I acknowledge that I received the amount below and that the computation is correct.' in text
        assert 'only after receiving payment' in text
        assert 'does not waive any remaining entitlement' not in text
        assert 'Proposed pay' not in text and 'Above earned' not in text
        assert 'In words:' in text and 'Reference no.' in text
        assert 'In words: Fifty-three pesos and seventy-five centavos' in text
        assert 'PHP 53.75\nPHP 53.75' in text
        assert 'Regenerate if the amount differs' not in text
        assert 'SIL and combined amounts are proposals, not proof of payment.' not in text
        assert 'SIL' in text and 'Total due' in text and 'Actual received' in text
        assert 'HRIS: 1 days worked | 0 absences recorded | 0 late days' in text
        assert 'HRIS basic before deductions: PHP 645.00' in text
        assert 'Verified payroll basic: PHP 0.00' not in text
        with app.app_context():
            verification = PayslipVerification.query.filter_by(
                employee_id=admin_id, document_type='thirteenth_ack'
            ).order_by(PayslipVerification.id).first()
            verification_id = verification.document_id
            fingerprint = build_thirteenth_month_rows(
                year, payroll_staff, through_date=thirteenth_month_report_end(year)
            )[0]['review_fingerprint']
        assert len(PdfReader(BytesIO(response.data)).pages[0].images) >= 1
        verify = client.get(f'/verify-document/{verification_id}')
        assert verify.status_code == 200 and b'PREVIEW' in verify.data
        assert b'does not verify the printed content' in verify.data
        approval = {**payload, 'action': 'approve', 'reviewed': '1',
                    f'expected_{payroll_staff}': '53.75', f'review_{payroll_staff}': fingerprint}
        assert client.post('/13th-month/acknowledgment', data={**approval, 'reviewed': ''}).status_code == 400
        assert client.post('/13th-month/acknowledgment', data={
            **approval, f'expected_{payroll_staff}': '100.00',
        }).status_code == 409
        with monkeypatch.context() as patch:
            patch.setattr('hris.generate_qr_image_bytes', lambda url: None)
            assert client.post('/13th-month/acknowledgment', data=approval).status_code == 500
        with app.app_context():
            assert ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff, year=year).count() == 0
            assert PayslipVerification.query.filter_by(employee_id=admin_id, document_type='thirteenth_ack').count() == 2
        response = client.post('/13th-month/acknowledgment', data=approval)
        assert response.status_code == 200
        assert f'13th_Month_Acknowledgment_Trece-Uno_{year}_approve_DL_' in response.headers['Content-Disposition']
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.data)).pages)
        assert 'PREVIEW - NOT FOR SIGNATURE' not in text
        assert 'APPROVED' in text and 'I acknowledge that I received' in text
        with app.app_context():
            saved = ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff, year=year).one()
            assert float(saved.guaranteed_amount) == 53.75 and saved.projected_days == 0
            # Simulate a minimum previously approved under the old projection rule.
            saved.guaranteed_amount = 967.50
            saved.projected_days = 17
            db.session.add(attended(payroll_staff, date(2026, 12, 14)))
            db.session.commit()
        monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 20))
        with app.app_context():
            row = build_thirteenth_month_rows(year, payroll_staff)[0]
            assert row['thirteenth_month'] == 107.50 and row['offered_amount'] == 967.50
        preview = client.post('/13th-month/acknowledgment', data=payload)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(preview.data)).pages)
        assert 'PHP 967.50\nPHP 967.50' in text
        assert 'In words: Nine hundred sixty-seven pesos and fifty centavos' in text
        with app.app_context():
            db.session.add(Payroll(
                employee_id=payroll_staff, cutoff_start=date(2026, 2, 7),
                cutoff_end=date(2026, 2, 13), is_paid=True, payslip_snapshot=saved_earnings(12000),
            ))
            db.session.commit()
            row = build_thirteenth_month_rows(year, payroll_staff, through_date=thirteenth_month_report_end(year))[0]
            assert row['thirteenth_month'] == row['offered_amount'] == 1107.50
            assert float(ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).one().guaranteed_amount) == 967.50
            fingerprint = row['review_fingerprint']
        increase = {**approval, f'expected_{payroll_staff}': '1107.50',
                    f'review_{payroll_staff}': fingerprint}
        assert client.post('/13th-month/acknowledgment', data=increase).status_code == 200
        with app.app_context():
            saved = ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff, year=year).one()
            revision = ThirteenthMonthCommitmentRevision.query.filter_by(commitment_id=saved.id).one()
            assert float(saved.guaranteed_amount) == 1107.50
            assert json.loads(revision.previous_values)['guaranteed_amount'] == '967.50'
            assert float(revision.new_amount) == 1107.50 and revision.approved_by == admin_id
            assert revision.document_id and json.loads(revision.review_warnings) == row['calculation_warnings']
        assert client.post('/13th-month/acknowledgment', data=increase).status_code == 409
    finally:
        with app.app_context():
            commitment = ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).first()
            if commitment:
                ThirteenthMonthCommitmentRevision.query.filter_by(commitment_id=commitment.id).delete()
            ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).delete()
            Attendance.query.filter_by(employee_id=other_id).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id, document_type='thirteenth_ack').delete()
            Employee.query.filter(Employee.id.in_([admin_id, other_id])).delete(synchronize_session=False)
            db.session.commit()


def test_group_acknowledgment_paginates_without_losing_staff():
    rows = [
        {'employee': SimpleNamespace(full_name=lambda i=i: f'Staff Member {i}', job_description='Staff'),
         'basic_pay': 1200, 'thirteenth_month': 100, 'offered_amount': 100, 'calculation_warnings': [],
         'days_paid': 2, 'absent_days': 1, 'late_days': 1, 'hours_short': 0.5,
         'full_day_pay': 1300, 'short_deduction': 100, 'payroll_basic': 0, 'holiday_excluded': 0,
         'historical_basis': None, 'historical_basic': 0}
        for i in range(1, 26)
    ]
    pdf = thirteenth_month_acknowledgment_pdf(2026, 'Trece-Uno', rows, {
        'document_id': 'test-sheet', 'verify_url': 'https://example.com/verify',
    })
    pages = PdfReader(BytesIO(pdf.getvalue())).pages
    text = '\n'.join(page.extract_text() for page in pages)
    assert len(pages) > 1
    assert all(f'Staff Member {i}' in text for i in range(1, 26))
    assert 'PHP 2,500.00' in text and 'Approved / released by' in text
    assert all(len(page.images) >= 1 for page in pages)


def test_group_acknowledgment_aligns_columns_and_prints_signature_name():
    name = 'Alexandria Monteverde Extraordinarilylongfamilyname'
    row = {
        'employee': SimpleNamespace(full_name=lambda: name, job_description='Warehouse Staff'),
        'basic_pay': 12000, 'thirteenth_month': 1000, 'offered_amount': 1000,
        'calculation_warnings': [], 'days_paid': 2, 'absent_days': 0, 'late_days': 0,
        'hours_short': 0, 'full_day_pay': 12000, 'short_deduction': 0, 'payroll_basic': 0,
        'holiday_excluded': 0, 'historical_basis': None, 'historical_basic': 0,
    }
    pdf = thirteenth_month_acknowledgment_pdf(2026, 'Trece-Uno', [row], {
        'document_id': 'test-sheet', 'verify_url': 'https://example.com/verify',
    })
    fragments = []

    def collect(text, _cm, tm, _font, size):
        if text.strip():
            fragments.append((text.strip(), tm[4], tm[5], size))

    PdfReader(pdf).pages[0].extract_text(visitor_text=collect)
    signature = [(text, x, size) for text, x, y, size in fragments if 587 <= x < 687 and 350 < y < 462]
    assert ''.join(text.replace(' ', '') for text, _, _ in signature) == name.replace(' ', '')
    assert all(x + stringWidth(text, 'Helvetica', size) <= 687 for text, x, size in signature)
    headings = {text: (x, size) for text, x, y, size in fragments if y == 468}
    for label, right_edge in [('Basic earned', 263), ('13th earned', 326), ('SIL', 380),
                              ('Christmas bonus', 440), ('Total due', 507), ('Actual received', 575)]:
        x, size = headings[label]
        assert x + stringWidth(label, 'Helvetica-Bold', size) == pytest.approx(right_edge, abs=0.01)
    for text, x, _, size in fragments:
        if text.startswith('In words:'):
            assert x + stringWidth(text, 'Helvetica', size) < 587


def test_december_crossing_cutoff_does_not_count_full_payroll(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 12))
    with app.app_context():
        db.session.add(attended(payroll_staff, date(2026, 9, 7)))
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=date(2026, 12, 12),
            cutoff_end=date(2026, 12, 18), is_paid=True, payslip_snapshot=saved_earnings(3870),
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(
            2026, payroll_staff, through_date=thirteenth_month_report_end(2026)
        )[0]
        assert row['basic_pay'] == 645
        assert row['projected_days'] == 0
        assert row['offered_amount'] == 53.75
        assert row['calculation_warnings']


def test_december_report_uses_actual_attendance_through_fifteenth(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 14))
    with app.app_context():
        sunday = Holiday(date=date(2026, 12, 13), description='Sunday test',
                         holiday_type='Special Non-Working Holiday')
        db.session.add(sunday)
        db.session.add_all([
            attended(payroll_staff, date(2026, 12, 12)),
            attended(payroll_staff, date(2026, 12, 13)),
            attended(payroll_staff, date(2026, 12, 14), 12),
            attended(payroll_staff, date(2026, 12, 15)),
            attended(payroll_staff, date(2026, 12, 16)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 12, 12),
                    cutoff_end=date(2026, 12, 18), is_paid=True,
                    payslip_snapshot=saved_earnings(3870)),
        ])
        db.session.commit()
        try:
            row = build_thirteenth_month_rows(
                2026, payroll_staff, through_date=thirteenth_month_report_end(2026)
            )[0]
            assert row['basic_pay'] == 967.50
            assert row['offered_amount'] == 80.62
            assert any('Sunday attendance' in warning for warning in row['calculation_warnings'])
            assert not any('payslip shows' in warning for warning in row['calculation_warnings'])
            monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 20))
            row = build_thirteenth_month_rows(
                2026, payroll_staff, through_date=thirteenth_month_report_end(2026)
            )[0]
            assert row['basic_pay'] == 1612.50
            assert row['offered_amount'] == 134.38
            full_year = build_thirteenth_month_rows(2026, payroll_staff)[0]
            assert full_year['basic_pay'] == 2902.50
            assert full_year['offered_amount'] == 241.88
        finally:
            db.session.delete(sunday)
            db.session.commit()


def test_december_finalized_cutoff_without_attendance_is_excluded(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=date(2026, 11, 28),
            cutoff_end=date(2026, 12, 4), is_paid=True, payslip_snapshot=saved_earnings(3870),
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(
            2026, payroll_staff, through_date=thirteenth_month_report_end(2026)
        )[0]
        assert row['basic_pay'] == 0
        assert row['calculation_warnings']


def test_pre_hris_basis_is_separate_and_prevents_double_counting(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        admin = Employee(first_name='Historical', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add_all([
            attended(payroll_staff, date(2026, 8, 29)),
            attended(payroll_staff, date(2026, 9, 1)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 8, 29),
                    cutoff_end=date(2026, 9, 4), is_paid=True,
                    payslip_snapshot=saved_earnings(3870)),
        ])
        db.session.commit()
        admin_id = admin.id
    client = app.test_client()
    payload = {'employee_id': str(payroll_staff), 'basic_pay': '1200.00',
               'recorded_days': '2', 'confirmed': '1', 'csrf_token': 'pre-token'}
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'pre-token'
        assert client.post('/13th-month/pre-hris', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post('/13th-month/pre-hris', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        client.post('/13th-month/pre-hris', data={**payload, 'confirmed': ''})
        client.post('/13th-month/pre-hris', data={**payload, 'basic_pay': '1201.00'})
        with app.app_context():
            assert ThirteenthMonthHistoricalBasis.query.count() == 0
        response = client.post('/13th-month/pre-hris', data=payload, follow_redirects=True)
        assert b'Pre-HRIS basic pay saved' in response.data
        assert b'Pre-HRIS manual payroll' in response.data
        assert b'1845.00' in response.data and b'153.75' in response.data
        response = client.post('/13th-month/pre-hris', data=payload, follow_redirects=True)
        assert b'already exists' in response.data
        with app.app_context():
            assert ThirteenthMonthHistoricalBasis.query.count() == 1
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert row['historical_basic'] == 1200 and row['attendance_basic'] == 645
            assert row['payroll_basic'] == 0 and row['basic_pay'] == 1845
            assert any('crosses the Pre-HRIS boundary' in item for item in row['calculation_warnings'])
            assert any('day count' in item for item in row['calculation_warnings'])
            partial = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 8, 30))[0]
            assert partial['historical_basic'] == 0 and partial['basic_pay'] == 645
            assert any('cannot be allocated' in item for item in partial['calculation_warnings'])
        pdf = client.get('/13th-month?year=2026&download=true')
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.data)).pages)
        assert 'Pre-HRIS 2026-01-01 to 2026-08-31: PHP 1,200.00' in text
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        staff_page = client.get('/13th-month?year=2026').get_data(as_text=True)
        assert 'Pre-HRIS manual payroll' in staff_page and '1845.00' in staff_page
        assert 'Save Pre-HRIS Record' not in staff_page
    finally:
        with app.app_context():
            ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=payroll_staff).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_pre_hris_correction_is_audited_and_rejects_stale_submissions(payroll_staff):
    with app.app_context():
        admin = Employee(first_name='Correction', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.flush()
        basis = ThirteenthMonthHistoricalBasis(
            employee_id=payroll_staff, year=2026, period_start=date(2026, 1, 1),
            period_end=date(2026, 8, 31), basic_pay=1200, recorded_days=2,
            source_reference='Original source', review_note='Original review',
            recorded_by=admin.id,
        )
        db.session.add(basis)
        db.session.commit()
        admin_id, basis_id = admin.id, basis.id
        before = thirteenth_month_review_fingerprint(
            build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
        )
    client = app.test_client()
    payload = {
        'csrf_token': 'token', 'expected_revision': '0', 'basic_pay': '600',
        'recorded_days': '1', 'source_reference': 'Corrected source',
        'review_note': 'Sunday excluded; review attendance', 'reason': 'Corrected source',
        'confirmed': '1',
    }
    url = f'/13th-month/pre-hris/{basis_id}/correct'
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post(url, data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post(url, data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post(url, data={**payload, 'basic_pay': '601'}).status_code == 400
        assert client.post(url, data={**payload, 'confirmed': ''}).status_code == 400
        response = client.post(url, data=payload, follow_redirects=True)
        assert response.status_code == 200 and b'correction saved with audit history' in response.data
        assert b'Original source' in response.data and b'Corrected source' in response.data
        assert client.post(url, data=payload).status_code == 409
        with app.app_context():
            basis = db.session.get(ThirteenthMonthHistoricalBasis, basis_id)
            revision = ThirteenthMonthHistoricalRevision.query.filter_by(basis_id=basis_id).one()
            assert basis.basic_pay == 600 and basis.recorded_days == 1
            assert json.loads(revision.previous_values)['source_reference'] == 'Original source'
            assert json.loads(revision.corrected_values)['source_reference'] == 'Corrected source'
            assert revision.corrected_by == admin_id
            after = thirteenth_month_review_fingerprint(
                build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            )
            assert before != after
    finally:
        with app.app_context():
            ThirteenthMonthHistoricalRevision.query.filter_by(basis_id=basis_id).delete()
            ThirteenthMonthHistoricalBasis.query.filter_by(id=basis_id).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_prior_payroll_ledger_replaces_pending_target_without_double_counting(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        admin = Employee(first_name='Ledger', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.flush()
        db.session.add_all([
            attended(payroll_staff, date(2026, 1, 2)),
            attended(payroll_staff, date(2026, 10, 31)),
            attended(payroll_staff, date(2026, 11, 2)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 10, 31),
                    cutoff_end=date(2026, 11, 6), is_paid=True, payslip_snapshot=saved_earnings(3870)),
            ThirteenthMonthProvisionalTarget(
                employee_id=payroll_staff, year=2026, target_amount=13397.57,
                is_pending=True, note='Awaiting payroll source', recorded_by=admin.id,
            ),
        ])
        db.session.commit()
        admin_id = admin.id
        target_id = ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).one().id
    client = app.test_client()
    payload = {
        'employee_id': str(payroll_staff), 'period_start': '2026-01-03', 'period_end': '2026-10-31',
        'basic_pay': '183132.50', 'recorded_days': '246.50', 'source_reference': 'Verified payroll ledger',
        'review_note': 'Review later HRIS cutoffs', f'expected_target_{payroll_staff}': str(target_id),
        'confirmed': '1', 'csrf_token': 'token',
    }
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post('/13th-month/payroll-ledger', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post('/13th-month/payroll-ledger', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/payroll-ledger', data={**payload, 'recorded_days': '999'}).status_code == 400
        assert client.post('/13th-month/payroll-ledger', data=payload).status_code == 409
        with app.app_context():
            assert not ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=payroll_staff).count()
            Attendance.query.filter_by(employee_id=payroll_staff, date=date(2026, 1, 2)).delete()
            db.session.commit()
        assert client.post('/13th-month/payroll-ledger', data={
            **payload, f'expected_target_{payroll_staff}': '0',
        }).status_code == 409
        response = client.post('/13th-month/payroll-ledger', data=payload, follow_redirects=True)
        assert response.status_code == 200 and b'Prior payroll ledger saved' in response.data
        assert client.post('/13th-month/payroll-ledger', data=payload).status_code == 409
        with app.app_context():
            basis = ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=payroll_staff).one()
            basis_id = basis.id
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert basis.source_type == 'payroll_ledger' and basis.recorded_days == 246.50
            assert row['historical_basic'] == 183132.50 and row['attendance_basic'] == 645
            assert row['basic_pay'] == 183777.50 and row['thirteenth_month'] == 15314.79
            assert row['provisional_target'] is None
            assert any('crosses the Prior payroll ledger boundary' in item for item in row['calculation_warnings'])
            assert ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).count() == 2
        correction = {
            'csrf_token': 'token', 'expected_revision': '0', 'basic_pay': '193845.00',
            'recorded_days': '284.50', 'period_end': '2026-12-15', 'source_reference': 'Verified payroll ledger',
            'review_note': 'Later cutoffs reviewed separately', 'reason': 'Clarify note', 'confirmed': '1',
        }
        assert client.post(f'/13th-month/pre-hris/{basis_id}/correct', data={
            **correction, 'period_end': '2027-01-01',
        }).status_code == 400
        assert client.post(f'/13th-month/pre-hris/{basis_id}/correct', data=correction).status_code == 302
        with app.app_context():
            revision = ThirteenthMonthHistoricalRevision.query.filter_by(basis_id=basis_id).one()
            assert json.loads(revision.previous_values)['period_end'] == '2026-10-31'
            assert json.loads(revision.corrected_values)['period_end'] == '2026-12-15'
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert row['basic_pay'] == 193845 and row['thirteenth_month'] == 16153.75
            db.session.add_all([
                ThirteenthMonthSILProposal(employee_id=payroll_staff, year=2026, days=5,
                                           daily_rate=645, kind='cash_conversion', note='Verified',
                                           recorded_by=admin_id),
                ThirteenthMonthChristmasBonus(employee_id=payroll_staff, year=2026, amount=3000,
                                              recorded_by=admin_id),
            ])
            db.session.commit()
        assert client.post(f'/13th-month/pre-hris/{basis_id}/correct', data=correction).status_code == 409
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        report = client.get('/13th-month?year=2026')
        assert b'Prior payroll ledger' in report.data and b'193845.00' in report.data
        assert b'HRIS days worked (after ledger period)' in report.data
        pdf = client.get('/13th-month?year=2026&download=true')
        reader = PdfReader(BytesIO(pdf.data))
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text()
        assert 'Prior payroll ledger 2026-01-03 to 2026-12-15: PHP 193,845.00' in text
        assert 'SIL proposal (unused leave conversion): 5.00 days x PHP 645.00 = PHP 3,225.00' in text
        assert 'Christmas bonus proposal: PHP 3,000.00' in text
        assert 'Proposed total (13th-month + SIL + Christmas bonus): PHP 22,378.75' in text
    finally:
        with app.app_context():
            basis = ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=payroll_staff).first()
            if basis:
                ThirteenthMonthHistoricalRevision.query.filter_by(basis_id=basis.id).delete()
                db.session.delete(basis)
            ThirteenthMonthSILProposal.query.filter_by(employee_id=payroll_staff).delete()
            ThirteenthMonthChristmasBonus.query.filter_by(employee_id=payroll_staff).delete()
            ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).delete()
            PayslipVerification.query.filter(PayslipVerification.employee_id.in_([admin_id, payroll_staff])).delete(synchronize_session=False)
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_signed_master_list_payment_appears_in_staff_report_and_pdf(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 18))
    with app.app_context():
        admin = Employee(first_name='Payment', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.flush()
        commitment = ThirteenthMonthCommitment(
            employee_id=payroll_staff, year=2026, guaranteed_amount=16153.75,
            earned_basic_at_approval=193845, projected_days=0, projected_daily_rate=0,
            as_of=date(2026, 12, 16), approved_by=admin.id,
        )
        db.session.add_all([
            commitment,
            ThirteenthMonthSILProposal(
                employee_id=payroll_staff, year=2026, days=5, daily_rate=645,
                kind='cash_conversion', note='Separate SIL proposal', recorded_by=admin.id,
            ),
            ThirteenthMonthChristmasBonus(
                employee_id=payroll_staff, year=2026, amount=3000, recorded_by=admin.id,
            ),
        ])
        db.session.commit()
        admin_id, commitment_id = admin.id, commitment.id
    client = app.test_client()
    payload = {
        'csrf_token': 'token', 'employee_id': str(payroll_staff), 'paid_date': '2026-12-17',
        'source_reference': 'Signed 2026 master list', 'confirmed': '1',
        f'expected_commitment_{payroll_staff}': str(commitment_id),
        f'expected_amount_{payroll_staff}': '16153.75',
        f'expected_sil_{payroll_staff}': '3225.00',
        f'expected_bonus_{payroll_staff}': '3000.00',
    }
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post('/13th-month/record-payment', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        admin_report = client.get('/13th-month?year=2026')
        assert b'Record Payments from Signed Master List' in admin_report.data
        assert b'16153.75' in admin_report.data
        assert client.post('/13th-month/record-payment', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/record-payment', data={
            **payload, f'expected_amount_{payroll_staff}': '1.00',
        }).status_code == 409
        assert client.post('/13th-month/record-payment', data={
            **payload, 'paid_date': '2026-12-19',
        }).status_code == 400
        with app.app_context():
            assert ThirteenthMonthPayment.query.filter_by(employee_id=payroll_staff).count() == 0
        assert client.post('/13th-month/record-payment', data=payload).status_code == 302
        assert client.post('/13th-month/record-payment', data=payload).status_code == 409
        with app.app_context():
            payment = ThirteenthMonthPayment.query.filter_by(employee_id=payroll_staff, year=2026).one()
            assert payment.amount == Decimal('22378.75')
            assert payment.thirteenth_amount == Decimal('16153.75')
            assert payment.sil_amount == Decimal('3225.00')
            assert payment.bonus_amount == Decimal('3000.00')
            assert payment.paid_date == date(2026, 12, 17) and payment.commitment_id == commitment_id
            payment_id = payment.id
            payment.amount = Decimal('16153.75')
            payment.sil_amount = Decimal('0.00')
            payment.bonus_amount = Decimal('0.00')
            payment.source_reference = 'Signed 2026 13th-month master list'
            db.session.commit()
        correction_payload = {
            'csrf_token': 'token',
            'expected_amount': '16153.75',
            'expected_thirteenth_amount': '16153.75',
            'expected_sil_amount': '0.00',
            'expected_bonus_amount': '0.00',
            'expected_paid_date': '2026-12-17',
            'expected_source_reference': 'Signed 2026 13th-month master list',
            'thirteenth_amount': '16153.75',
            'sil_amount': '3225.00',
            'bonus_amount': '3000.00',
            'paid_date': '2026-12-17',
            'source_reference': 'Signed acknowledgment PDF THI-664AF3BA',
            'reason': 'Reconciled to signed 2026 acknowledgment PDF',
            'confirmed': '1',
        }
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        assert client.post(
            f'/13th-month/payment/{payment_id}/correct', data=correction_payload
        ).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post(
            f'/13th-month/payment/{payment_id}/correct', data={**correction_payload, 'csrf_token': 'bad'}
        ).status_code == 400
        assert client.post(
            f'/13th-month/payment/{payment_id}/correct',
            data={**correction_payload, 'sil_amount': '-1.00'},
        ).status_code == 400
        assert client.post(
            f'/13th-month/payment/{payment_id}/correct', data=correction_payload
        ).status_code == 302
        assert client.post(
            f'/13th-month/payment/{payment_id}/correct', data=correction_payload
        ).status_code == 409
        with app.app_context():
            payment = db.session.get(ThirteenthMonthPayment, payment_id)
            assert payment.amount == Decimal('22378.75')
            assert payment.thirteenth_amount == Decimal('16153.75')
            assert payment.sil_amount == Decimal('3225.00')
            assert payment.bonus_amount == Decimal('3000.00')
            revision = ThirteenthMonthPaymentRevision.query.filter_by(payment_id=payment_id).one()
            assert json.loads(revision.previous_values)['amount'] == '16153.75'
            assert json.loads(revision.corrected_values)['amount'] == '22378.75'
            assert revision.reason == 'Reconciled to signed 2026 acknowledgment PDF'
        admin_report = client.get('/13th-month?year=2026')
        assert b'Audit #' in admin_report.data
        individual = client.get(f'/13th-month?year=2026&employee_id={payroll_staff}')
        assert b'TOTAL RELEASED / RECEIVED' in individual.data and b'22378.75' in individual.data
        admin_pdf = client.get(f'/13th-month?year=2026&employee_id={payroll_staff}&download=true')
        admin_text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(admin_pdf.data)).pages)
        assert 'TOTAL RELEASED / RECEIVED: PHP 22,378.75 on Dec 17, 2026' in admin_text
        assert 'Breakdown: 13th-month PHP 16,153.75 | SIL PHP 3,225.00 | Bonus PHP 3,000.00' in admin_text
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        report = client.get('/13th-month?year=2026')
        assert b'TOTAL RELEASED / RECEIVED' in report.data and b'22378.75' in report.data
        assert b'Breakdown: 13th-month PHP 16153.75' in report.data
        assert b'Signed master list: Signed acknowledgment PDF THI-664AF3BA' in report.data
        pdf = client.get('/13th-month?year=2026&download=true')
        reader = PdfReader(BytesIO(pdf.data))
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text()
        assert 'TOTAL RELEASED / RECEIVED: PHP 22,378.75 on Dec 17, 2026' in text
        assert 'Breakdown: 13th-month PHP 16,153.75 | SIL PHP 3,225.00 | Bonus PHP 3,000.00' in text
        assert 'Signed list: Signed acknowledgment PDF THI-664AF3BA' in text
        assert 'SIL proposal (unused leave conversion): 5.00 days x PHP 645.00 = PHP 3,225.00' in text
        assert 'Christmas bonus proposal: PHP 3,000.00' in text
        assert 'Total RELEASED / RECEIVED from signed lists: PHP 22,378.75' in text
        assert 'Proposed total (13th-month + SIL + Christmas bonus): PHP 22,378.75' in text
        assert 'this report is not proof of payment' not in text
    finally:
        with app.app_context():
            ThirteenthMonthPaymentRevision.query.filter(
                ThirteenthMonthPaymentRevision.payment_id.in_(
                    db.session.query(ThirteenthMonthPayment.id).filter_by(employee_id=payroll_staff, year=2026)
                )
            ).delete(synchronize_session=False)
            ThirteenthMonthPayment.query.filter_by(employee_id=payroll_staff, year=2026).delete()
            ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff, year=2026).delete()
            ThirteenthMonthSILProposal.query.filter_by(employee_id=payroll_staff, year=2026).delete()
            ThirteenthMonthChristmasBonus.query.filter_by(employee_id=payroll_staff, year=2026).delete()
            PayslipVerification.query.filter(PayslipVerification.employee_id.in_([admin_id, payroll_staff])).delete(synchronize_session=False)
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_pre_hris_rounding_reconciles_printed_amounts_and_half_cents(payroll_staff):
    with app.app_context():
        admin = Employee(first_name='Rounding', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.flush()
        db.session.add(ThirteenthMonthHistoricalBasis(
            employee_id=payroll_staff, year=2026, period_start=date(2026, 1, 1),
            period_end=date(2026, 8, 31), basic_pay=1200, recorded_days=2,
            source_reference='Test source', review_note='Review', recorded_by=admin.id,
        ))
        db.session.add_all([
            attended(payroll_staff, date(2026, 9, 7), 12),
            attended(payroll_staff, date(2026, 9, 8), 12),
            attended(payroll_staff, date(2026, 9, 9), 12),
        ])
        db.session.commit()
        admin_id = admin.id
        try:
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert row['attendance_basic'] == 967.50
            assert row['basic_pay'] == 2167.50
            assert row['thirteenth_month'] == 180.63
            db.session.add(Attendance(
                employee_id=payroll_staff, date=date(2026, 9, 10), company='Trece-Uno',
                status='Late', clock_in=at(date(2026, 9, 10), 9),
                clock_out=at(date(2026, 9, 10), 17),
            ))
            db.session.commit()
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert row['attendance_basic'] == 1531.88
            assert round(row['full_day_pay'] - row['short_deduction'], 2) == row['attendance_basic']
        finally:
            ThirteenthMonthHistoricalBasis.query.filter_by(employee_id=payroll_staff).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_provisional_target_is_separate_from_earned_and_approved_pay(payroll_staff):
    with app.app_context():
        admin = Employee(first_name='Target', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add(attended(payroll_staff, date(2026, 9, 7)))
        db.session.commit()
        admin_id = admin.id
        before = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
        earned, offered = before['thirteenth_month'], before['offered_amount']
    client = app.test_client()
    payload = {
        'employee_id': str(payroll_staff), 'target_amount': '1000.00',
        'note': 'Awaiting prior company payroll source', 'expected_revision': '0',
        'confirmed': '1', 'csrf_token': 'token',
    }
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post('/13th-month/provisional-target', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post('/13th-month/provisional-target', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/provisional-target', data={**payload, 'note': ''}).status_code == 400
        assert client.post('/13th-month/provisional-target', data=payload).status_code == 302
        assert client.post('/13th-month/provisional-target', data=payload).status_code == 409
        with app.app_context():
            target = ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).one()
            assert target.target_amount == 1000 and target.recorded_by == admin_id
            target_id = target.id
            after = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert after['thirteenth_month'] == earned and after['offered_amount'] == offered
            assert ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).count() == 0
        group_payload = {
            'year': 2026, 'company': 'Trece-Uno', 'employee_id': str(payroll_staff),
            'csrf_token': 'token', 'action': 'preview',
        }
        response = client.post('/13th-month/acknowledgment', data=group_payload)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.data)).pages)
        assert 'Pending 13th-month target: PHP 1,000.00' in text
        assert 'Including pending targets plus SIL: PHP 1,000.00 (not approved)' in text
        assert 'In words: One thousand pesos and zero centavos' in text
        assert '! Pending target, not approved' not in text
        assert text.count('PHP 1,000.00') >= 4
        assert client.post('/13th-month/acknowledgment', data={
            **group_payload, 'action': 'approve', 'reviewed': '1',
            f'expected_{payroll_staff}': f'{offered:.2f}', f'review_{payroll_staff}': after['review_fingerprint'],
        }).status_code == 409
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        html = client.get('/13th-month?year=2026').get_data(as_text=True)
        assert 'Provisional target: PHP 1000.00' in html
        assert 'Not approved or included in report totals' in html
        assert 'Awaiting prior company payroll source' in html
        pdf = client.get('/13th-month?year=2026&download=true')
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.data)).pages)
        assert 'Provisional target: PHP 1,000.00' in text and '(not approved)' in text
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['hr_document_csrf'] = 'receipt-token'
        response = client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': 2026,
        }, follow_redirects=True)
        assert b'resolve the provisional target' in response.data
        assert client.post('/13th-month/provisional-target', data={
            **payload, 'expected_revision': str(target_id), 'state': 'resolved',
            'note': 'Prior source reviewed',
        }).status_code == 302
        with app.app_context():
            assert ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).count() == 2
    finally:
        with app.app_context():
            ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            PayslipVerification.query.filter_by(employee_id=payroll_staff).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_christmas_bonus_is_separate_and_invalidates_old_group_review(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        admin = Employee(first_name='Bonus', last_name='Admin', role='admin')
        excluded = Employee(first_name='Excluded', last_name='Staff', role='staff', company='Auto Expert')
        second = Employee(first_name='Other', last_name='Staff', role='staff', company='Auto Expert')
        db.session.add_all([admin, excluded, second, attended(payroll_staff, date(2026, 9, 7))])
        db.session.commit()
        admin_id, excluded_id, second_id = admin.id, excluded.id, second.id
        before = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
        old_fingerprint = before['review_fingerprint']
    client = app.test_client()
    payload = {
        'employee_id': str(payroll_staff), 'amount': '3000.00',
        f'expected_bonus_{payroll_staff}': '0', 'confirmed': '1', 'csrf_token': 'token',
    }
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post('/13th-month/christmas-bonus', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        assert client.post('/13th-month/christmas-bonus', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/christmas-bonus', data={**payload, 'amount': '-1'}).status_code == 400
        assert client.post('/13th-month/christmas-bonus', data=payload).status_code == 302
        assert client.post('/13th-month/christmas-bonus', data=payload).status_code == 409
        with app.app_context():
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            assert row['basic_pay'] == 645 and row['thirteenth_month'] == 53.75
            assert row['bonus_amount'] == 3000 and row['combined_amount'] == 3053.75
            assert row['review_fingerprint'] != old_fingerprint
            assert not ThirteenthMonthChristmasBonus.query.filter_by(employee_id=excluded_id).count()
            body = thirteenth_month_receipt_body(row['employee'], 2026, row)
            assert 'Christmas bonus: PHP 3,000.00' in body
            assert 'Proposed total (13th-month plus Christmas bonus): PHP 3,053.75' in body
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        bonus_pdf = client.get('/13th-month?year=2026&download=true')
        bonus_text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(bonus_pdf.data)).pages)
        assert 'SIL proposal: none' in bonus_text
        assert 'Christmas bonus proposal: PHP 3,000.00' in bonus_text
        assert 'Proposed total (13th-month + SIL + Christmas bonus): PHP 3,053.75' in bonus_text
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        group = {'year': 2026, 'company': 'Trece-Uno', 'employee_id': str(payroll_staff),
                 'csrf_token': 'token', 'action': 'preview'}
        response = client.post('/13th-month/acknowledgment', data=group)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.data)).pages)
        assert 'Christmas bonus' in text and 'Christmas bonus: PHP 3,000.00' in text
        assert 'PHP 3,053.75\nPHP 3,053.75' in text
        assert 'In words: Three thousand fifty-three pesos and seventy-five centavos' in text
        assert client.post('/13th-month/acknowledgment', data={
            **group, 'action': 'approve', 'reviewed': '1',
            f'expected_{payroll_staff}': '53.75', f'review_{payroll_staff}': old_fingerprint,
        }).status_code == 409
        with app.app_context():
            prior_year = build_thirteenth_month_rows(2025, payroll_staff)[0]
            assert prior_year['bonus_amount'] == 0
            db.session.add(ThirteenthMonthSILProposal(
                employee_id=payroll_staff, year=2026, days=5, daily_rate=645,
                kind='cash_conversion', note='Test proposal', recorded_by=admin_id,
            ))
            db.session.add(ThirteenthMonthProvisionalTarget(
                employee_id=payroll_staff, year=2026, target_amount=1000,
                is_pending=True, note='Test target', recorded_by=admin_id,
            ))
            db.session.commit()
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            body = thirteenth_month_receipt_body(row['employee'], 2026, row)
            assert 'Proposed total (13th-month plus SIL plus Christmas bonus): PHP 6,278.75' in body
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
        report_pdf = client.get('/13th-month?year=2026&download=true')
        reader = PdfReader(BytesIO(report_pdf.data))
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text()
        assert 'SIL proposal (unused leave conversion): 5.00 days x PHP 645.00 = PHP 3,225.00' in text
        assert 'Christmas bonus proposal: PHP 3,000.00' in text
        assert 'Proposed total (13th-month + SIL + Christmas bonus): PHP 6,278.75' in text
        assert 'SIL and bonus are proposals; not recorded as received.' in text
        assert 'Provisional target: PHP 1,000.00' in text and '(not approved)' in text
        assert 'Other Staff' not in text and 'Excluded Staff' not in text
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
        response = client.post('/13th-month/acknowledgment', data=group)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(response.data)).pages)
        assert 'Target plus SIL and bonus: PHP 7,225.00 (not approved)' in text
        assert 'Including pending targets plus SIL and bonus: PHP 7,225.00 (not approved)' in text
        assert 'PHP 7,225.00\nPHP 7,225.00' in text
        with app.app_context():
            revision_id = ThirteenthMonthChristmasBonus.query.filter_by(employee_id=payroll_staff).one().id
        batch = {
            **payload, 'employee_id': [str(payroll_staff), str(second_id)], 'amount': '1000',
            f'expected_bonus_{payroll_staff}': str(revision_id), f'expected_bonus_{second_id}': '1',
        }
        assert client.post('/13th-month/christmas-bonus', data=batch).status_code == 409
        with app.app_context():
            assert not ThirteenthMonthChristmasBonus.query.filter_by(employee_id=second_id).count()
        assert client.post('/13th-month/christmas-bonus', data={
            **batch, f'expected_bonus_{second_id}': '0',
        }).status_code == 302
        with app.app_context():
            assert ThirteenthMonthChristmasBonus.query.filter_by(employee_id=payroll_staff).count() == 2
            assert ThirteenthMonthChristmasBonus.query.filter_by(employee_id=second_id).one().amount == 1000
            assert not ThirteenthMonthChristmasBonus.query.filter_by(employee_id=excluded_id).count()
    finally:
        with app.app_context():
            ThirteenthMonthChristmasBonus.query.filter_by(employee_id=payroll_staff).delete()
            ThirteenthMonthChristmasBonus.query.filter_by(employee_id=second_id).delete()
            ThirteenthMonthSILProposal.query.filter_by(employee_id=payroll_staff).delete()
            ThirteenthMonthProvisionalTarget.query.filter_by(employee_id=payroll_staff).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            PayslipVerification.query.filter_by(employee_id=payroll_staff).delete()
            db.session.delete(db.session.get(Employee, excluded_id))
            db.session.delete(db.session.get(Employee, second_id))
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_sil_proposal_is_separate_and_invalidates_old_receipt(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        admin = Employee(first_name='SIL', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add(attended(payroll_staff, date(2026, 9, 7)))
        db.session.commit()
        admin_id = admin.id
        original_credits = db.session.get(Employee, payroll_staff).sil_credits
    client = app.test_client()
    payload = {
        'employee_id': str(payroll_staff), 'days': '5', 'daily_rate': '645',
        'note': 'Reviewed SIL conversion', 'expected_revision': '0',
        'confirmed': '1', 'csrf_token': 'token',
    }
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(payroll_staff)
            session['_fresh'] = True
            session['thirteenth_ack_csrf'] = 'token'
        assert client.post('/13th-month/sil-proposal', data=payload).status_code == 403
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['hr_document_csrf'] = 'receipt-token'
        assert client.post('/13th-month/sil-proposal', data={**payload, 'csrf_token': 'bad'}).status_code == 400
        assert client.post('/13th-month/sil-proposal', data={**payload, 'days': '0'}).status_code == 400
        assert client.post('/13th-month/sil-proposal', data=payload).status_code == 302
        assert client.post('/13th-month/sil-proposal', data=payload).status_code == 409
        with app.app_context():
            proposal = ThirteenthMonthSILProposal.query.filter_by(employee_id=payroll_staff).one()
            proposal_id = proposal.id
            employee = db.session.get(Employee, payroll_staff)
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            fingerprint = row['review_fingerprint']
            assert row['basic_pay'] == 645 and row['thirteenth_month'] == 53.75
            assert row['sil_amount'] == 3225 and employee.sil_credits == original_credits
            body = thirteenth_month_receipt_body(employee, 2026, row)
            assert 'SIL cash conversion: 5.00 days x PHP 645.00 = PHP 3,225.00' in body
            assert 'Proposed total (13th-month plus SIL): PHP 3,278.75' in body
        html = client.get('/13th-month?year=2026').get_data(as_text=True)
        assert 'SIL proposal (unused leave conversion)' in html and '3225.00' in html and '3278.75' in html
        group_payload = {
            'year': 2026, 'company': 'Trece-Uno', 'employee_id': str(payroll_staff),
            'csrf_token': 'token', 'action': 'preview',
        }
        group = client.post('/13th-month/acknowledgment', data=group_payload)
        assert group.status_code == 200
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(group.data)).pages)
        assert 'Unused SIL conversion: 5.00 days x PHP 645.00 = PHP 3,225.00' in text
        assert '13th-month amount: PHP 53.75 + SIL = PHP 3,278.75 (proposed)' in text
        assert 'SIL proposals: PHP 3,225.00 | 13th-month plus SIL: PHP 3,278.75' in text
        assert 'Total due' in text and 'Actual received' in text
        assert text.count('PHP 3,225.00') >= 2 and text.count('PHP 3,278.75') >= 2
        assert 'PHP 3,278.75\nPHP 3,278.75' in text
        assert 'In words: Three thousand two hundred seventy-eight pesos and seventy-five centavos' in text
        assert client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': 2026,
        }).status_code == 302
        with app.app_context():
            doc_id = HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').one().id
        assert client.post('/13th-month/sil-proposal', data={
            **payload, 'expected_revision': str(proposal_id), 'days': '4', 'kind': 'unpaid_leave',
        }).status_code == 302
        with app.app_context():
            row = build_thirteenth_month_rows(2026, payroll_staff, through_date=date(2026, 12, 15))[0]
            body = thirteenth_month_receipt_body(db.session.get(Employee, payroll_staff), 2026, row)
            assert 'Unpaid SIL leave pay: 4.00 days x PHP 645.00 = PHP 2,580.00' in body
        assert '<option value="unpaid_leave" selected>' in client.get('/13th-month?year=2026').get_data(as_text=True)
        group = client.post('/13th-month/acknowledgment', data=group_payload)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(group.data)).pages)
        assert 'Unpaid used SIL leave pay: 4.00 days x PHP 645.00 = PHP 2,580.00' in text
        assert client.post('/13th-month/acknowledgment', data={
            **group_payload, 'action': 'approve', 'reviewed': '1',
            f'expected_{payroll_staff}': '53.75', f'review_{payroll_staff}': fingerprint,
        }).status_code == 409
        response = client.post('/hr-documents', data={
            'action': 'issue', 'csrf_token': 'receipt-token', 'document_id': doc_id,
        })
        assert response.status_code == 409
    finally:
        with app.app_context():
            HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').delete()
            ThirteenthMonthSILProposal.query.filter_by(employee_id=payroll_staff).delete()
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_report_shows_absent_late_and_short_hours_breakdown(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 15))
    with app.app_context():
        admin = Employee(first_name='Breakdown', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add_all([
            attended(payroll_staff, date(2026, 9, 7)),
            Attendance(employee_id=payroll_staff, date=date(2026, 9, 8), company='Trece-Uno',
                       status='Late', clock_in=at(date(2026, 9, 8), 9), clock_out=at(date(2026, 9, 8), 17)),
            Attendance(employee_id=payroll_staff, date=date(2026, 9, 9), company='Trece-Uno', status='Absent'),
            Attendance(employee_id=payroll_staff, date=date(2026, 9, 13), company='Trece-Uno', status='Absent'),
        ])
        db.session.commit()
        admin_id = admin.id
        row = build_thirteenth_month_rows(
            2026, payroll_staff, through_date=thirteenth_month_report_end(2026)
        )[0]
        assert row['days_paid'] == 2 and row['late_days'] == 1 and row['short_days'] == 1
        assert row['absent_days'] == 1 and row['absent_dates'] == [date(2026, 9, 9)]
        body = thirteenth_month_receipt_body(db.session.get(Employee, payroll_staff), 2026, row)
        assert 'HRIS worked: 2 days | Recorded absent: 1 | Late: 1' in body
        assert 'Attendance full-rate basic: PHP 1,290.00' in body
        assert 'Less short time: PHP 80.62' in body
        assert 'Net basic salary earned: PHP 1,209.38' in body
        assert 'Recorded absences are not deducted again' in body
    client = app.test_client()
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['_fresh'] = True
        html = client.get('/13th-month?year=2026').get_data(as_text=True)
        assert 'HRIS days worked' in html and 'Absent:' in html and 'Late:' in html
        assert '2026-09-09' in html
        pdf = client.get('/13th-month?year=2026&download=true')
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.data)).pages)
        assert 'HRIS days worked: 2 | Absent: 1 | Late: 1' in text
    finally:
        with app.app_context():
            PayslipVerification.query.filter_by(employee_id=admin_id).delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_receipt_issue_rejects_stale_attendance(payroll_staff, monkeypatch):
    monkeypatch.setattr('hris.thirteenth_month_as_of', lambda: date(2026, 12, 12))
    with app.app_context():
        admin = Employee(first_name='Stale', last_name='Admin', role='admin')
        db.session.add(admin)
        db.session.add(attended(payroll_staff, date(2026, 9, 7)))
        db.session.commit()
        admin_id = admin.id
    client = app.test_client()
    try:
        with client.session_transaction() as session:
            session['_user_id'] = str(admin_id)
            session['_fresh'] = True
            session['hr_document_csrf'] = 'receipt-token'
        assert client.post('/hr-documents', data={
            'action': 'create_thirteenth_receipt', 'csrf_token': 'receipt-token',
            'employee_id': payroll_staff, 'year': 2026,
        }).status_code == 302
        with app.app_context():
            document = HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').one()
            doc_id = document.id
            db.session.add(attended(payroll_staff, date(2026, 12, 12)))
            db.session.commit()
        response = client.post('/hr-documents', data={
            'action': 'issue', 'document_id': doc_id, 'csrf_token': 'receipt-token',
        })
        assert response.status_code == 409
        with app.app_context():
            assert db.session.get(HRDocument, doc_id).status == 'Draft'
            assert ThirteenthMonthCommitment.query.filter_by(employee_id=payroll_staff).count() == 0
    finally:
        with app.app_context():
            HRDocument.query.filter_by(employee_id=payroll_staff, document_type='13th Month Receipt').delete()
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_payroll_fallback_uses_saved_basic_only_not_gross_or_drafts(payroll_staff):
    with app.app_context():
        db.session.add_all([
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 9, 5),
                    cutoff_end=date(2026, 9, 11), is_paid=True,
                    gross_income=2600, net_pay=2100, payslip_snapshot=saved_earnings(1200)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 9, 12),
                    cutoff_end=date(2026, 9, 18), is_paid=False,
                    gross_income=50000, payslip_snapshot=saved_earnings(40000)),
        ])
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['source'] == 'payroll'
        assert row['basic_pay'] == 1200
        assert row['thirteenth_month'] == 100
        assert row['payroll_periods'] == 1
        assert len(row['calculation_warnings']) == 1
        assert 'draft payroll' in row['calculation_warnings'][0]


def attended(staff_id, day, end_hour=17):
    return Attendance(employee_id=staff_id, date=day, clock_in=at(day, 8),
                      clock_out=at(day, end_hour), status='Present', company='Trece-Uno')


def test_partial_attendance_uses_finalized_basic_for_cutoffs_without_attendance(payroll_staff):
    with app.app_context():
        attendance_day = free_weekday(date(2026, 10, 5), set())
        db.session.add_all([
            attended(payroll_staff, attendance_day),
            # Cutoff covered by attendance: payroll basic must not be added again.
            Payroll(employee_id=payroll_staff, cutoff_start=attendance_day,
                    cutoff_end=attendance_day + timedelta(days=6), is_paid=True,
                    gross_income=2600, payslip_snapshot=saved_earnings(645)),
            # Cutoff with no attendance at all: only its saved basic pay counts.
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 3, 7),
                    cutoff_end=date(2026, 3, 13), is_paid=True,
                    gross_income=9000, payslip_snapshot=saved_earnings(1200)),
        ])
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['source'] == 'mixed'
        assert row['attendance_basic'] == 645.0
        assert row['payroll_basic'] == 1200.0
        assert row['payroll_periods'] == 1
        assert row['basic_pay'] == 1845.0
        assert row['thirteenth_month'] == round(1845.0 / 12, 2)
        assert row['calculation_warnings'] == []
        assert row['coverage_start'] == date(2026, 3, 7)

def test_partial_attendance_flags_unverified_cutoffs_and_missing_punches(payroll_staff):
    with app.app_context():
        attendance_day = free_weekday(date(2026, 10, 5), set())
        db.session.add_all([
            attended(payroll_staff, attendance_day),
            Payroll(employee_id=payroll_staff, cutoff_start=attendance_day,
                    cutoff_end=attendance_day + timedelta(days=6), is_paid=True,
                    gross_income=4000, payslip_snapshot=saved_earnings(3225)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(2026, 3, 7),
                    cutoff_end=date(2026, 3, 13), is_paid=True, gross_income=9000),
        ])
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == 645.0
        warnings = ' '.join(row['calculation_warnings'])
        assert len(row['calculation_warnings']) == 2
        assert '2026-03-07' in warnings and 'unverified' in warnings
        assert 'PHP 645.00' in warnings and 'PHP 3,225.00' in warnings


@pytest.mark.parametrize('snapshot', [
    None, '{broken', '[]',
    json.dumps({'snapshot_version': 2, 'basic_pay': 1200}),
    json.dumps({'snapshot_version': 1}),
    saved_earnings(-100), saved_earnings(float('nan')),
    saved_earnings(float('inf')), saved_earnings(True), saved_earnings('1200'),
])
def test_payroll_fallback_never_guesses_missing_or_invalid_basic(
    payroll_staff, snapshot, caplog,
):
    with app.app_context():
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=date(2026, 9, 5),
            cutoff_end=date(2026, 9, 11), is_paid=True,
            gross_income=2600, payslip_snapshot=snapshot,
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == row['thirteenth_month'] == 0
        assert row['calculation_warnings']
        assert '2026-09-05' in row['calculation_warnings'][0]
        assert '13th-month' in caplog.text


@pytest.mark.parametrize('start,end', [
    (date(2025, 12, 27), date(2026, 1, 2)),
    (date(2026, 12, 26), date(2027, 1, 1)),
])
def test_payroll_fallback_does_not_assign_cross_year_salary_to_one_year(
    payroll_staff, start, end,
):
    with app.app_context():
        db.session.add(Payroll(
            employee_id=payroll_staff, cutoff_start=start, cutoff_end=end,
            is_paid=True, gross_income=2600, payslip_snapshot=saved_earnings(1200),
        ))
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == row['thirteenth_month'] == 0
        assert row['calculation_warnings']


def test_draft_only_fallback_is_flagged_and_zero_basic_is_valid(payroll_staff):
    with app.app_context():
        record = Payroll(
            employee_id=payroll_staff, cutoff_start=date(2026, 9, 5),
            cutoff_end=date(2026, 9, 11), is_paid=False,
            gross_income=2600, payslip_snapshot=saved_earnings(1200),
        )
        db.session.add(record)
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == row['thirteenth_month'] == 0
        assert row['calculation_warnings']
        record.is_paid = True
        record.payslip_snapshot = saved_earnings(0)
        db.session.commit()
        row = build_thirteenth_month_rows(2026, payroll_staff)[0]
        assert row['basic_pay'] == row['thirteenth_month'] == 0
        assert row['calculation_warnings'] == []


def test_partial_payroll_basis_is_flagged_on_dashboard_report_and_pdf(payroll_staff):
    year = datetime.now().year
    with app.app_context():
        db.session.add_all([
            Payroll(employee_id=payroll_staff, cutoff_start=date(year, 9, 5),
                    cutoff_end=date(year, 9, 11), is_paid=True,
                    gross_income=2600, payslip_snapshot=saved_earnings(1200)),
            Payroll(employee_id=payroll_staff, cutoff_start=date(year, 9, 12),
                    cutoff_end=date(year, 9, 18), is_paid=True, gross_income=6000),
        ])
        db.session.commit()
        rows = build_thirteenth_month_rows(year, payroll_staff)
        assert rows[0]['basic_pay'] == 1200
        assert rows[0]['thirteenth_month'] == 100
        assert len(rows[0]['calculation_warnings']) == 1
        pdf = thirteenth_month_pdf(year, rows, {
            'document_id': 'basic-pay-test', 'verify_url': 'https://example.com/verify',
        })
    text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.getvalue())).pages)
    assert 'INCOMPLETE' in text
    assert f'{year}-09-12' in text
    assert 'PHP 100.00' in text

    client = app.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = str(payroll_staff)
        session['_fresh'] = True
    dashboard = client.get('/dashboard_staff')
    assert dashboard.status_code == 200
    card = dashboard.get_data(as_text=True).split('<h3>Attendance</h3>')[1].split('<h3>Payroll</h3>')[0]
    assert 'PHP 100.00' in card
    assert 'Needs review' not in card
    assert 'Gross pay from' not in card
    report = client.get(f'/13th-month?year={year}')
    assert report.status_code == 200
    assert 'Needs review' in report.get_data(as_text=True)
    assert 'Verified subtotal (incomplete)' in report.get_data(as_text=True)
