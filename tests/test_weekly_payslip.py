from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from flask import Response
from pypdf import PdfReader
from reportlab.pdfgen import canvas

from hris import (
    app,
    build_payslip_verification,
    generate_qr_image_bytes,
    format_recorded_time,
    restday_pay_breakdown,
    stamp_download_response,
    weekly_payslip_table_data,
    weekly_withholding_tax,
)
from utils.helpers import compute_weekly_deductions


def test_non_pdf_download_has_timestamped_filename_without_changing_contents():
    user = SimpleNamespace(
        is_authenticated=True, role='staff', full_name=lambda: 'Test Staff'
    )
    with app.test_request_context(), patch("hris.current_user", user):
        response = Response('Name,Amount\nTest,100\n', mimetype='text/csv')
        response.headers['Content-Disposition'] = 'attachment; filename=report.csv'
        stamped = stamp_download_response(response)
        assert stamped.data == b'Name,Amount\nTest,100\n'
        assert '_DL_' in stamped.headers['Content-Disposition']
        assert '_PHT.csv' in stamped.headers['Content-Disposition']
        assert stamped.headers['Cache-Control'] == 'private, no-store'


def test_pdf_download_footer_keeps_original_content_and_adds_no_receipt_page():
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(612, 792))
    pdf.drawString(30, 12, 'Original footer')
    pdf.save()
    user = SimpleNamespace(
        is_authenticated=True, role='admin', full_name=lambda: 'Test Admin'
    )
    with app.test_request_context(), patch("hris.current_user", user):
        response = Response(buffer.getvalue(), mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'attachment; filename=report.pdf'
        stamped = stamp_download_response(response)
        reader = PdfReader(BytesIO(stamped.data))
        assert len(reader.pages) == 1
        assert float(reader.pages[0].mediabox.height) == 832
        text = reader.pages[0].extract_text()
        assert 'Original footer' in text
        assert 'Downloaded by: Test Admin (Admin)' in text
        assert stamped.headers['X-HRIS-Downloaded-At'] in text
        assert 'Confidential HRIS document.' in text


def test_payslip_download_has_payslip_notice_on_same_page():
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(612, 792))
    pdf.drawString(50, 700, 'Payslip contents')
    pdf.save()
    user = SimpleNamespace(is_authenticated=True, role='staff', full_name=lambda: 'Test Staff')
    with app.test_request_context('/payslip/1/1/download'), patch("hris.current_user", user):
        response = Response(buffer.getvalue(), mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'attachment; filename=payslip.pdf'
        reader = PdfReader(BytesIO(stamp_download_response(response).data))
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text()
        assert 'Payslip contents' in text
        assert 'Confidential payslip.' in text


def test_loan_statement_multipage_notice_stays_on_last_page():
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(612, 792))
    pdf.drawString(50, 700, 'First page')
    pdf.showPage()
    pdf.drawString(50, 700, 'Last page')
    pdf.save()
    user = SimpleNamespace(is_authenticated=True, role='staff', full_name=lambda: 'Test Staff')
    with app.test_request_context('/loan/statement/1/download'), patch("hris.current_user", user):
        response = Response(buffer.getvalue(), mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'attachment; filename=loan.pdf'
        reader = PdfReader(BytesIO(stamp_download_response(response).data))
        assert len(reader.pages) == 2
        assert 'First page' in reader.pages[0].extract_text()
        text = reader.pages[1].extract_text()
        assert 'Last page' in text
        assert 'Confidential loan statement.' in text


def test_uploaded_hr_template_pdf_is_not_modified():
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(612, 792))
    pdf.drawString(50, 700, 'Original uploaded template')
    pdf.save()
    original = buffer.getvalue()
    user = SimpleNamespace(is_authenticated=True, role='admin', full_name=lambda: 'Test Admin')
    with app.test_request_context('/admin/hr-templates/1/download'), patch("hris.current_user", user):
        response = Response(original, mimetype='application/pdf')
        response.headers['Content-Disposition'] = 'attachment; filename=template.pdf'
        assert stamp_download_response(response).data == original


def test_verification_record_time_is_displayed_in_manila_not_raw_utc():
    assert format_recorded_time(datetime(2026, 10, 10, 8, 24)) == (
        "2026-10-10 04:24:00 PM PHT"
    )


def test_restday_first_eight_hours_and_overtime_have_separate_rates():
    attendance = SimpleNamespace(date=date(2026, 10, 4))
    with (
        app.app_context(),
        patch("hris.Holiday.query") as holidays,
        patch("hris.payroll_overtime_hours") as overtime_hours,
    ):
        holidays.filter_by.return_value.first.return_value = None
        overtime_hours.return_value = 4
        assert restday_pay_breakdown(attendance, 600) == (390, 0, 4, 0)
        overtime_hours.return_value = 8
        assert restday_pay_breakdown(attendance, 600) == (780, 0, 8, 0)
        overtime_hours.return_value = 10
        assert restday_pay_breakdown(attendance, 600) == (780, 253.5, 8, 2)


def test_build_payslip_verification_has_unique_reference_and_url():
    with (
        app.app_context(),
        patch("hris.PayslipVerification.query") as verification_query,
        patch("hris.db.session.add"),
        patch("hris.db.session.commit"),
    ):
        verification_query.filter_by.return_value.first.return_value = None
        data = build_payslip_verification(
            "EMP-101", 101, "2026-09-12", "2026-09-18", 4200.0
        )

    assert data["document_id"].startswith("PAY-")
    assert "/verify-document/" in data["verify_url"]
    assert data["employee_id"] == "EMP-101"
    assert data["document_type"] == "payslip"
    assert data["reference_id"] == 101
    assert data["cutoff_start"] == date(2026, 9, 12)
    assert data["cutoff_end"] == date(2026, 9, 18)
    assert data["net_pay"] == 4200.0


def test_same_payslip_record_keeps_same_verification_id():
    with (
        app.app_context(),
        patch("hris.PayslipVerification.query") as verification_query,
        patch("hris.db.session.add"),
        patch("hris.db.session.commit"),
    ):
        verification_query.filter_by.return_value.first.side_effect = [
            None,
            SimpleNamespace(
                document_id="PAY-EXISTING",
                verification_hash="existing-hash",
            ),
        ]
        first = build_payslip_verification(
            "EMP-101", 101, "2026-09-12", "2026-09-18", 4200.0
        )
        second = build_payslip_verification(
            "EMP-101", 101, "2026-09-12", "2026-09-18", 4200.0
        )

    assert first["document_id"].startswith("PAY-")
    assert second["document_id"] == "PAY-EXISTING"
    assert second["verification_hash"] == "existing-hash"


def test_payslip_verification_qr_is_generated_as_png():
    qr_image = generate_qr_image_bytes(
        "https://example.com/verify-document/PAY-TEST1234"
    )

    assert qr_image.startswith(b"\x89PNG\r\n\x1a\n")


def test_weekly_deductions_use_monthly_equivalent_and_four_week_proration():
    deductions = compute_weekly_deductions(3222 * 4, weeks=4)

    assert deductions == {
        "sss": 162.5,
        "philhealth": 80.55,
        "pagibig": 50.0,
        "total": 293.05,
    }


def test_weekly_contributions_use_current_attendance_adjusted_monthly_basis():
    deductions = compute_weekly_deductions(600 * 6 * 4, weeks=4)

    assert deductions == {
        "sss": 181.25,
        "philhealth": 90.0,
        "pagibig": 50.0,
        "total": 321.25,
    }


def test_cavite_minimum_wage_earner_is_exempt_from_withholding_tax():
    employee = SimpleNamespace(daily_rate=600.0)

    assert weekly_withholding_tax(employee, 30000.0, 4) == 0.0


def test_daily_rate_above_cavite_minimum_has_no_payroll_tax_deduction():
    employee = SimpleNamespace(daily_rate=600.01)

    assert weekly_withholding_tax(employee, 30000.0, 4) == 0.0


def test_weekly_payslip_table_is_itemized():
    payslip = {
        key: 0.0 for key in (
            "basic_pay", "allowance", "incentives", "rest_day_pay",
            "special_holiday", "regular_holiday", "regular_overtime",
            "sunday_overtime", "rest_day", "special_holiday_ot",
            "regular_holiday_ot", "night_differential", "adjustment",
            "gross_income", "gross_pay", "late_ut", "late_ut_hours", "sss", "philhealth", "pagibig",
            "withholding_tax", "company_loan", "sss_loan", "pagibig_loan",
            "liability_deduction",
            "cash_advance", "rice_allowance", "rice_allowance_per_day",
            "rice_allowance_exempt", "rice_allowance_taxable",
            "other_deductions", "total_deductions", "net_pay", "payslip_adjustment",
            "basic_hours", "regular_overtime_hours", "sunday_overtime_hours",
            "rest_day_overtime_hours", "special_holiday_overtime_hours",
            "regular_holiday_overtime_hours",
        )
    }
    payslip.update({
        "actual_worked_days": 6,
        "rest_day": 316.88,
        "rest_day_overtime_hours": 2.5,
    })

    labels = {cell for row in weekly_payslip_table_data(payslip) for cell in row}

    assert {
        "Basic Pay", "Other Earnings / Adjustment", "Rest Day Pay",
        "Special Holiday Pay", "Regular Holiday Pay", "Regular OT",
        "De Minimis", "Rest Day OT",
        "Attendance Reduction (Late / Undertime)", "SSS", "PhilHealth", "Pag-IBIG",
        "SSS Loan", "Pag-IBIG Loan",
        "Withholding Tax", "Company Loan", "GROSS PAY", "NET PAY",
    } <= labels
    assert not {"Weekly Allowance", "Incentives", "De Minimis (Taxable)", "Sunday OT"} & labels
    assert ["Rest Day OT", "2.50", "316.88", "Company Loan", "", "0.00"] in weekly_payslip_table_data(payslip)


def test_weekly_payslip_explains_attendance_hours_overtime_and_rice_split():
    payslip = {
        key: 0.0 for key in (
            "basic_pay", "allowance", "incentives", "rest_day_pay",
            "special_holiday", "regular_holiday", "regular_overtime",
            "sunday_overtime", "rest_day", "special_holiday_ot",
            "regular_holiday_ot", "night_differential", "adjustment",
            "gross_income", "gross_pay", "late_ut", "late_ut_hours", "sss", "philhealth",
            "attendance_deduction",
            "pagibig", "withholding_tax", "company_loan", "sss_loan", "pagibig_loan",
            "liability_deduction",
            "cash_advance", "rice_allowance", "rice_allowance_per_day",
            "rice_allowance_exempt", "rice_allowance_taxable",
            "other_deductions", "total_deductions", "net_pay", "payslip_adjustment",
            "basic_hours", "regular_overtime_hours", "sunday_overtime_hours",
            "rest_day_overtime_hours", "special_holiday_overtime_hours",
            "regular_holiday_overtime_hours",
        )
    }
    payslip.update({
        "actual_worked_days": 6,
        "basic_hours": 44.43,
        "basic_pay": 3332.25,
        "regular_overtime_hours": 9.83,
        "regular_overtime": 921.56,
        "company_loan": 500,
        "rice_allowance_exempt": 500,
        "rice_allowance_taxable": 70,
        "rice_allowance": 570,
        "rice_allowance_per_day": 95,
        "late_ut": 0,
        "late_ut_hours": 0,
        "attendance_deduction": 0,
        "gross_income": 4323.81,
        "gross_pay": 4823.81,
        "adjustment": 0,
    })

    rows = weekly_payslip_table_data(payslip)

    assert any(row[:3] == ["Basic Pay", "6 / 44.43", "3,332.25"] for row in rows)
    assert any(row[:3] == ["Regular OT", "9.83", "921.56"] for row in rows)
    assert ["De Minimis", "", "570.00", "SSS", "", "0.00"] in rows
    assert ["Regular Holiday Pay", "", "0.00", "SSS Loan", "", "0.00"] in rows
    assert ["Rest Day OT", "0.00", "0.00", "Company Loan", "", "500.00"] in rows
    assert ["GROSS PAY", "", "4,823.81", "TOTAL DEDUCTIONS", "", "0.00"] in rows


def test_weekly_payslip_shows_half_day_reduction_as_a_deduction():
    payslip = {
        key: 0.0 for key in (
            "basic_pay", "allowance", "incentives", "rest_day_pay",
            "special_holiday", "regular_holiday", "regular_overtime",
            "sunday_overtime", "rest_day", "special_holiday_ot",
            "regular_holiday_ot", "night_differential", "adjustment",
            "gross_income", "gross_pay", "late_ut", "late_ut_hours",
            "attendance_deduction",
            "sss", "philhealth", "pagibig", "withholding_tax",
            "company_loan", "sss_loan", "pagibig_loan",
            "liability_deduction", "cash_advance",
            "rice_allowance", "rice_allowance_per_day",
            "rice_allowance_exempt", "rice_allowance_taxable",
            "other_deductions", "total_deductions", "net_pay", "payslip_adjustment",
            "basic_hours", "regular_overtime_hours", "sunday_overtime_hours",
            "rest_day_overtime_hours", "special_holiday_overtime_hours",
            "regular_holiday_overtime_hours",
        )
    }
    payslip.update({
        "actual_worked_days": 2,
        "basic_hours": 12,
        "basic_pay": 1200,
        "late_ut_hours": 4,
        "late_ut": 300,
        "attendance_deduction": 300,
        "payslip_adjustment": 0,
        "rice_allowance": 190,
        "rice_allowance_per_day": 95,
        "rice_allowance_exempt": 190,
        "gross_pay": 1390,
        "total_deductions": 300,
        "net_pay": 1090,
    })

    rows = weekly_payslip_table_data(payslip)

    assert [
        "Basic Pay", "2 / 12.00", "1,200.00",
        "Attendance Reduction (Late / Undertime)", "4.00 hrs", "300.00",
    ] in rows
    assert [
        "Other Earnings / Adjustment", "", "0.00",
        "Other Deductions", "", "0.00",
    ] in rows
    assert ["De Minimis", "", "190.00", "SSS", "", "0.00"] in rows
    assert ["GROSS PAY", "", "1,390.00", "TOTAL DEDUCTIONS", "", "300.00"] in rows


def test_weekly_payslip_does_not_claim_unitemized_historical_reduction_was_in_earnings():
    payslip = {
        key: 0.0 for key in (
            "basic_pay", "allowance", "incentives", "rest_day_pay",
            "special_holiday", "regular_holiday", "regular_overtime",
            "sunday_overtime", "rest_day", "special_holiday_ot",
            "regular_holiday_ot", "night_differential", "adjustment",
            "gross_income", "gross_pay", "late_ut", "late_ut_hours",
            "sss", "philhealth", "pagibig", "withholding_tax",
            "company_loan", "sss_loan", "pagibig_loan",
            "liability_deduction", "cash_advance",
            "rice_allowance", "rice_allowance_per_day",
            "rice_allowance_exempt", "rice_allowance_taxable",
            "other_deductions", "total_deductions", "net_pay", "payslip_adjustment",
            "basic_hours", "regular_overtime_hours", "sunday_overtime_hours",
            "rest_day_overtime_hours", "special_holiday_overtime_hours",
            "regular_holiday_overtime_hours",
        )
    }
    payslip["actual_worked_days"] = 0

    rows = weekly_payslip_table_data(payslip)

    assert [
        "Basic Pay", "0 / 0.00", "0.00",
        "Attendance Reduction (Late / Undertime)", "0.00 hrs", "0.00",
    ] in rows
    assert ["Basic pay before attendance reduction", "", "", "Not itemized in saved payroll", "", ""] in rows

    payslip["late_ut_hours"] = 2
    rows = weekly_payslip_table_data(payslip)
    assert any(row[3] == "Attendance Reduction (Late / Undertime)"
               and row[5] == "Not itemized (historical)" for row in rows)