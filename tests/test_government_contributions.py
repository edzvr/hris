import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from hris import (
    app,
    build_government_contribution_month,
    calculate_payroll_snapshot,
    contribution_cutoff_basis,
    cutoff_statutory_contributions,
    payroll_cutoff_dates_in_month,
    saved_cutoff_contributions,
)
from models import (
    Attendance,
    Employee,
    GovContributionAudit,
    GovContributionSetting,
    Payroll,
    SSSContributionBracket,
    db,
)
from services.government_contributions import (
    ContributionSettingsRepository,
    GovernmentContributionCalculator,
    PayrollService,
    format_sss_table,
    official_sss_2025_rows,
    parse_sss_table,
    validate_brackets,
)
from utils.helpers import compute_weekly_deductions, compute_weekly_employer_deductions
from services.withholding_guide import illustrative_tax

D = Decimal
OCTOBER = date(2026, 10, 1)


def log_in(client, employee_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(employee_id)
        session["_fresh"] = True


def test_fixed_government_deduction_can_be_set_per_regular_employee():
    employee = Employee(
        first_name="Per",
        last_name="Employee",
        role="staff",
        company="Trece-Uno",
        manual_monthly_sss=900,
        manual_monthly_philhealth=450,
        manual_monthly_pagibig=300,
        manual_contribution_cutoff_start=date(2026, 10, 31),
    )
    with app.app_context():
        db.session.add(employee)
        db.session.flush()
        try:
            result = cutoff_statutory_contributions(employee, date(2026, 10, 31), 645 * 5)
            assert result["employee"] == {
                "sss": 900.0,
                "philhealth": 450.0,
                "pagibig": 300.0,
            }
            assert result["monthly_employee_total"] == 1650.0
            other_cutoff = cutoff_statutory_contributions(employee, date(2026, 10, 3), 645 * 5)
            assert other_cutoff["employee"] != result["employee"]
        finally:
            db.session.delete(employee)
            db.session.commit()


@pytest.fixture
def calculator():
    with app.app_context():
        yield GovernmentContributionCalculator.for_month(OCTOBER)


@pytest.fixture
def people():
    created = {}
    with app.app_context():
        admin = Employee(first_name="Gov", last_name="Admin", role="admin", company="Auto Expert")
        staff = Employee(first_name="Gov", last_name="Staff", role="staff", company="Auto Expert")
        worker = Employee(
            first_name="Juan", last_name="Remit", role="staff", company="Trece-Uno",
            daily_rate=645, sss="34-1234567-8", philhealth="12-345678901-2", pagibig="1234-5678-9012",
        )
        twin = Employee(
            first_name="Pedro", last_name="Twin", role="staff", company="Auto Expert",
            daily_rate=600, sss="3412345678", philhealth="", pagibig="",
        )
        db.session.add_all([admin, staff, worker, twin])
        db.session.flush()
        for employee in (worker, twin):
            for cutoff in payroll_cutoff_dates_in_month(OCTOBER):
                for offset in range(7):
                    day = cutoff + timedelta(days=offset)
                    if day.weekday() >= 5:
                        continue
                    db.session.add(Attendance(
                        employee_id=employee.id, date=day, status="Present",
                        clock_in=datetime.combine(day, time(8, 0)),
                        clock_out=datetime.combine(day, time(17, 0)),
                        company=employee.company,
                    ))
        db.session.commit()
        created.update(admin=admin.id, staff=staff.id, worker=worker.id, twin=twin.id)
    yield created
    with app.app_context():
        db.session.rollback()
        ids = list(created.values())
        Payroll.query.filter(Payroll.employee_id.in_(ids)).delete(synchronize_session=False)
        Attendance.query.filter(Attendance.employee_id.in_(ids)).delete(synchronize_session=False)
        Employee.query.filter(Employee.id.in_(ids)).delete(synchronize_session=False)
        db.session.commit()


def test_illustrative_tax_uses_2023_onward_brackets():
    assert illustrative_tax(20833) == D("0.00")
    assert illustrative_tax(33333) == D("1875.00")
    assert illustrative_tax(400000, annual=True) == D("22500.00")
    assert illustrative_tax(800000, annual=True) == D("102500.00")


def test_tax_guide_separates_employers_periods_and_recorded_withholding(people):
    with app.app_context():
        db.session.add_all([
            Payroll(employee_id=people["worker"], cutoff_start=date(2026, 10, 3),
                    cutoff_end=date(2026, 10, 9), gross_income=30000,
                    sss=1000, philhealth=500, pagibig=500, withholding_tax=125, is_paid=True),
            Payroll(employee_id=people["worker"], cutoff_start=date(2026, 11, 7),
                    cutoff_end=date(2026, 11, 13), gross_income=10000,
                    sss=0, philhealth=0, pagibig=0, withholding_tax=0, is_paid=True),
            Payroll(employee_id=people["worker"], cutoff_start=date(2026, 10, 10),
                    cutoff_end=date(2026, 10, 16), gross_income=99999, is_paid=False),
            Payroll(employee_id=people["twin"], cutoff_start=date(2026, 10, 3),
                    cutoff_end=date(2026, 10, 9), gross_income=77777, is_paid=True),
        ])
        db.session.commit()
    client = app.test_client()
    log_in(client, people["admin"])
    base = "/admin/government-contributions/tax-guide"
    monthly = client.get(base, query_string={"company": "Trece-Uno", "month": "2026-10", "report": "1601c"})
    assert monthly.status_code == 200
    assert b"30,000.00" in monthly.data and b"28,000.00" in monthly.data
    assert b"1,075.05" in monthly.data and b"125.00" in monthly.data
    assert b"99,999.00" not in monthly.data and b"77,777.00" not in monthly.data
    assert b"NOT A BIR FORM OR FILING" in monthly.data
    assert b"PHP 645.00" in monthly.data
    assert b"Applicable statutory minimum and employee tax exemption" in monthly.data
    monthly_pdf = client.get(base, query_string={"company": "Trece-Uno", "month": "2026-10", "report": "1601c", "download": "pdf"})
    assert monthly_pdf.status_code == 200
    monthly_text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(monthly_pdf.data)).pages)
    assert "Item 14" in monthly_text and "Review required" in monthly_text
    assert "PHP 645.00" in monthly_text
    other_company = client.get(base, query_string={"company": "Auto Expert", "month": "2026-10"})
    assert b"PHP 755.00" in other_company.data and b"PHP 645.00" not in other_company.data
    annual_page = client.get(base, query_string={"company": "Trece-Uno", "month": "2026-10", "report": "1604c"})
    assert b"October - recorded withholding by cutoff month" in annual_page.data
    assert b"November - recorded withholding by cutoff month" in annual_page.data
    annual = client.get(base, query_string={"company": "Trece-Uno", "month": "2026-10", "report": "2316", "employee_id": people["worker"], "download": "pdf"})
    assert annual.status_code == 200
    text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(annual.data)).pages)
    assert "40,000.00" in text and "125.00" in text
    assert "NOT A BIR FORM OR FILING" in text
    assert client.get(base, query_string={"company": "Trece-Uno", "month": "2026-10", "report": "2316", "employee_id": people["twin"]}).status_code == 404
    assert client.get(base, query_string={"company": "Trece-Uno", "month": "2022-10"}).status_code == 400
    assert b"Select an employer to view this guide" in client.get(base).data
    log_in(client, people["staff"])
    assert client.get(base).status_code == 403
    with app.app_context():
        record = Payroll.query.filter_by(employee_id=people["worker"], cutoff_start=date(2026, 10, 3)).one()
        assert record.withholding_tax == 125 and record.gross_income == 30000


def test_sss_bracket_lookup_uses_official_table(calculator):
    result = calculator.sss.compute(14400)
    assert (result.salary_from, result.salary_to, result.msc) == (D("14250.00"), D("14749.99"), D("14500.00"))
    assert (result.employee, result.employer, result.ec) == (D("725.00"), D("1450.00"), D("10.00"))
    assert result.total == D("2185.00")
    assert calculator.sss.compute(5249.99).msc == D("5000.00")
    assert calculator.sss.compute(5250).msc == D("5500.00")
    assert calculator.sss.compute(15000).ec == D("30.00")
    top = calculator.sss.compute(100000)
    assert (top.msc, top.employee, top.employer, top.ec, top.mpf_msc) == (
        D("35000.00"), D("1750.00"), D("3500.00"), D("30.00"), D("15000.00"))
    assert calculator.sss.compute(0).total == D("0.00")


def test_philhealth_uses_emr_not_actual_earnings(calculator):
    five_day = calculator.philhealth.compute(645, 5)
    assert (five_day.emr, five_day.basis, five_day.premium) == (D("14028.75"), D("14028.75"), D("701.44"))
    assert (five_day.employee, five_day.employer) == (D("350.72"), D("350.72"))
    # Company comparison table: 26 working days a month.
    six_day = calculator.philhealth.compute(755, 6)
    assert six_day.emr == D("19630.00")
    assert six_day.premium == D("981.50")
    assert (six_day.employee, six_day.employer) == (D("490.75"), D("490.75"))


    assert six_day.employee + six_day.employer == six_day.premium
    assert calculator.philhealth.compute(300, 5).basis == D("10000.00")
    assert calculator.philhealth.compute(10000, 6).basis == D("100000.00")
    # Same PhilHealth whether the employee worked 10 or 20 days in the month.
    assert calculator.monthly(6450, 645, 5).philhealth == calculator.monthly(12900, 645, 5).philhealth
    assert calculator.monthly(0, 645, 5).philhealth.total == D("0.00")


def test_sss_basis_is_capped_at_26_days_in_five_cutoff_months(calculator):
    for rate, days, sss_ee, ph_ee in ((645, 30, D("850.00"), D("419.25")),
                                      (755, 30, D("975.00"), D("490.75")),
                                      (645, 24, D("775.00"), D("419.25"))):
        monthly = calculator.monthly(rate * days, rate, 6)
        assert (monthly.sss.employee, monthly.philhealth.employee, monthly.pagibig.employee) == (
            sss_ee, ph_ee, D("200.00"))


def test_pagibig_rates_and_cap(calculator):
    assert (calculator.pagibig.compute(14400).employee, calculator.pagibig.compute(14400).employer) == (D("200.00"), D("200.00"))
    low = calculator.pagibig.compute(1200)
    assert (low.employee, low.employer) == (D("12.00"), D("24.00"))
    mid = calculator.pagibig.compute(8000)
    assert (mid.employee, mid.employer) == (D("160.00"), D("160.00"))


def test_sss_table_validation_and_round_trip():
    rows = official_sss_2025_rows()
    assert validate_brackets(rows) == []
    parsed, errors = parse_sss_table(format_sss_table(rows))
    assert errors == [] and parsed == rows
    gap = [dict(row) for row in rows]
    gap[3]["salary_from"] += D("10")
    assert any("no gaps" in error for error in validate_brackets(gap))
    closed = [dict(row) for row in rows]
    closed[-1]["salary_to"] = D("99999")
    assert any("last SSS bracket" in error for error in validate_brackets(closed))
    _, bad = parse_sss_table("1,2,3\nx,1,2,3,4,5")
    assert len(bad) == 2


def test_last_cutoff_true_up_matches_exact_monthly_amount(calculator):
    bases = [D("3000"), D("2500"), D("3225"), D("3000"), D("2580")]
    prior = []
    for index in range(4):
        amounts, _ = PayrollService.allocate(calculator, bases, index, [], 645, 5)
        prior.append(amounts)
    last, monthly_ee = PayrollService.allocate(calculator, bases, 4, prior, 645, 5)
    exact = calculator.monthly(sum(bases), 645, 5).amounts()
    for key, value in exact.items():
        assert sum(item[key] for item in prior) + last[key] == value
    assert monthly_ee == exact["sss"] + exact["philhealth"] + exact["pagibig"]

    # Over-deduction earlier in the month reduces the last cutoff, but never below zero.
    inflated = [dict(item, sss=item["sss"] + D("50")) for item in prior]
    reduced, _ = PayrollService.allocate(calculator, bases, 4, inflated, 645, 5)
    assert reduced["sss"] == max(last["sss"] - D("200"), D("0"))
    over = [dict(item, philhealth=item["philhealth"] + D("500")) for item in prior]
    clamped, _ = PayrollService.allocate(calculator, bases, 4, over, 645, 5)
    assert clamped["philhealth"] == D("0")
    assert clamped["sss"] == last["sss"] and clamped["pagibig"] == last["pagibig"]


def test_true_up_ignores_unfinalized_draft_contribution_values():
    with app.app_context():
        employee = Employee(
            first_name="Draft",
            last_name="Contribution",
            role="staff",
            company="Trece-Uno",
            daily_rate=645,
        )
        db.session.add(employee)
        db.session.flush()
        employee_id = employee.id
        cutoff = date(2026, 12, 12)
        draft = Payroll(
            employee_id=employee.id,
            cutoff_start=cutoff,
            cutoff_end=date(2026, 12, 18),
            is_paid=False,
            sss=0,
            philhealth=0,
            pagibig=0,
        )
        db.session.add(draft)
        db.session.commit()
        try:
            assert saved_cutoff_contributions(employee.id, cutoff) is None
            draft.is_paid = True
            draft.philhealth = 104.81
            draft.pagibig = 50
            db.session.commit()
            assert saved_cutoff_contributions(employee.id, cutoff)["philhealth"] == 104.81
            assert saved_cutoff_contributions(employee.id, cutoff)["pagibig"] == 50
        finally:
            db.session.rollback()
            Payroll.query.filter(Payroll.employee_id == employee_id).delete(
                synchronize_session=False
            )
            Employee.query.filter(Employee.id == employee_id).delete(
                synchronize_session=False
            )
            db.session.commit()


def test_october_legacy_priors_do_not_make_last_cutoff_philhealth_negative(calculator):
    # Oct 3-24 were finalized with the legacy formula (~PHP 87.94 PhilHealth each) before
    # the new rules were deployed; the Oct 31 true-up must not become -1.03.
    bases = [D("3547.50")] * 5
    legacy_prior = [{"sss": D("175"), "philhealth": D("87.94"), "pagibig": D("40")}] * 4
    last, _ = PayrollService.allocate(calculator, bases, 4, legacy_prior, 645, 5)
    assert all(value >= 0 for value in last.values())
    assert last["philhealth"] == D("0")


def test_seeded_rules_switch_once_to_six_day_workweek():
    from models import GovContributionSetting
    from services.government_contributions import (
        OFFICIAL_SOURCES, apply_six_day_workweek_default,
    )
    with app.app_context():
        setting = GovContributionSetting.query.order_by(GovContributionSetting.effective_month).first()
        original = (setting.default_workweek, setting.source_reference)
        try:
            setting.default_workweek, setting.source_reference = 5, OFFICIAL_SOURCES
            db.session.commit()
            assert apply_six_day_workweek_default() >= 1
            assert db.session.get(GovContributionSetting, setting.id).default_workweek == 6
            # A later administrator choice of 5-day is never overwritten.
            setting.default_workweek = 5
            db.session.commit()
            assert apply_six_day_workweek_default() == 0
            assert db.session.get(GovContributionSetting, setting.id).default_workweek == 5
        finally:
            setting.default_workweek, setting.source_reference = original
            db.session.commit()
        philhealth = GovernmentContributionCalculator.for_month(OCTOBER).philhealth.compute(645, 6)
        assert (philhealth.emr, philhealth.employee) == (D("16770.00"), D("419.25"))


def test_payroll_uses_true_up_from_october_and_legacy_before(people):
    with app.app_context():
        worker = db.session.get(Employee, people["worker"])
        cutoffs = payroll_cutoff_dates_in_month(OCTOBER)
        assert cutoffs[-1] == date(2026, 10, 31)
        bases = [contribution_cutoff_basis(worker, item) for item in cutoffs]
        assert bases[0] == 645 * 5
        saved = []
        for cutoff in cutoffs[:-1]:
            amounts = cutoff_statutory_contributions(worker, cutoff, 0)
            record = Payroll(
                employee_id=worker.id, cutoff_start=cutoff, cutoff_end=cutoff + timedelta(days=6),
                sss=amounts["employee"]["sss"], philhealth=amounts["employee"]["philhealth"],
                pagibig=amounts["employee"]["pagibig"], employer_sss=amounts["employer"]["sss"],
                employer_sss_ec=amounts["employer"]["sss_ec"],
                employer_philhealth=amounts["employer"]["philhealth"],
                employer_pagibig=amounts["employer"]["pagibig"], is_paid=True,
            )
            db.session.add(record)
            saved.append(record)
        last_record = Payroll(employee_id=worker.id, cutoff_start=cutoffs[-1], cutoff_end=cutoffs[-1] + timedelta(days=6))
        db.session.add(last_record)
        db.session.flush()
        snapshot = calculate_payroll_snapshot(worker, last_record, cutoffs[-1], cutoffs[-1] + timedelta(days=7))
        exact = GovernmentContributionCalculator.for_month(OCTOBER).monthly(sum(bases), 645, None)
        assert round(sum(item.sss for item in saved) + snapshot["sss"], 2) == float(exact.sss.employee)
        assert round(sum(item.philhealth for item in saved) + snapshot["philhealth"], 2) == float(exact.philhealth.employee)
        assert round(sum(item.pagibig for item in saved) + snapshot["pagibig"], 2) == float(exact.pagibig.employee)
        assert round(sum(item.employer_sss_ec for item in saved) + snapshot["employer_sss_ec"], 2) == float(exact.sss.ec)
        assert snapshot["contribution_salary_base"] == bases[-1]

        september = date(2026, 9, 5)
        legacy = cutoff_statutory_contributions(worker, september, 3000.0)
        weeks = len(payroll_cutoff_dates_in_month(september))
        assert legacy["employee"] == compute_weekly_deductions(3000.0 * weeks, weeks=weeks)
        assert legacy["employer"] == compute_weekly_employer_deductions(3000.0 * weeks, weeks=weeks)
        db.session.rollback()


def test_dashboard_preview_portal_and_validations(people):
    client = app.test_client()
    log_in(client, people["admin"])
    dashboard = client.get("/admin/government-contributions?month=2026-10")
    assert dashboard.status_code == 200
    body = dashboard.get_data(as_text=True)
    assert "Labor Cost Dashboard" in body and "Juan Remit" in body
    assert "PhilHealth uses EMR (Equivalent Monthly Rate)." in body
    assert "Duplicate SSS number shared with Juan Remit" in body
    assert "Missing PhilHealth number" in body
    assert "Missing payroll data" in body
    assert body.index("Employer Payment Monitor") < body.index("<h3>Contribution Reminders")

    preview = client.get("/admin/government-contributions/preview?month=2026-10&employee_id=%d" % people["worker"])
    text = preview.get_data(as_text=True)
    assert preview.status_code == 200
    assert "₱16,770.00" in text and "₱419.25" in text and "MIXED-PERIOD COST ESTIMATE" in text
    assert "<h4>Pedro Twin" not in text
    assert "Duplicate SSS number shared with Pedro Twin" in text
    assert text.index("MIXED-PERIOD COST ESTIMATE") < text.index("<h3>Contribution Reminders")

    portal = client.get("/admin/government-contributions/portal?month=2026-10&company=Trece-Uno")
    text = portal.get_data(as_text=True)
    assert portal.status_code == 200
    assert "Estimated SSS Total" in text and "ESTIMATED CONTRIBUTION TOTAL" in text
    assert "Per-Employee SSS Salary Bracket &amp; MSC" in text
    assert "Monthly Salary Credit (MSC)" in text
    assert "SSS &mdash; PRN and e-CL" in text
    assert "PhilHealth &mdash; EPRS and SPA" in text
    assert "Open official EPRS employer portal" in text
    assert "Pag-IBIG &mdash; employer eSRS" in text
    assert "agency-logo--sss" in text and "agency-logo--philhealth" in text and "agency-logo--pagibig" in text
    assert "monthly compensation and SSS number" in text
    assert "Daily-paid MBS / EMR rule" in text
    assert "agency-generated payment amount as the final payable" in text
    assert text.index("ESTIMATED CONTRIBUTION TOTAL") < text.index("Reminders &amp; Portal Payment Instructions")
    assert text.index("Download CSV") < text.index("SSS &mdash; PRN and e-CL")
    assert text.index("ESTIMATED CONTRIBUTION TOTAL") < text.index("<h3>Contribution Reminders")
    assert "Pedro Twin" not in text
    assert "Calendar-month preview: October 2026 (Oct 01&ndash;Oct 31, 2026)" in text
    assert "Calendar-month EE reconciliation" in text
    assert "Requires review" in text
    assert "EE still to deduct" not in text

    selected_portal = client.get(
        f"/admin/government-contributions/portal?month=2026-10&employee_id={people['worker']}"
    )
    text = selected_portal.get_data(as_text=True)
    assert selected_portal.status_code == 200
    assert "Juan Remit" in text and "1 employee(s)" in text
    assert text.count("Pedro Twin") == 1
    assert "employee_id=%d" % people["worker"] in text

    history = client.get(f"/admin/government-contributions/history/{people['worker']}")
    assert history.status_code == 200


def test_contribution_guide_uses_calendar_month_without_guessing_deduction_allocation(people):
    with app.app_context():
        worker = Employee(first_name="Calendar", last_name="Boundary", role="staff",
                          company="Trece-Uno", daily_rate=600)
        db.session.add(worker)
        db.session.flush()
        worker_id = worker.id
        try:
            for day in (date(2026, 10, 31), date(2026, 11, 2),
                        date(2026, 11, 30), date(2026, 12, 1)):
                db.session.add(Attendance(
                    employee_id=worker_id, date=day, status="Present",
                    clock_in=datetime.combine(day, time(8)),
                    clock_out=datetime.combine(day, time(17)), company="Trece-Uno",
                ))
            db.session.add(Payroll(
                employee_id=worker_id, cutoff_start=date(2026, 11, 7),
                cutoff_end=date(2026, 11, 13), sss=123, is_paid=False,
            ))
            db.session.flush()
            data = build_government_contribution_month(date(2026, 11, 1), only_employee_id=worker_id)
            row = data["rows"][0]
            assert row["days_worked"] == 2
            assert row["actual_earnings"] == D("1200.00")
            assert row["deducted_ee"] == D("123.00")

            client = app.test_client()
            log_in(client, people["admin"])
            response = client.get(
                f"/admin/government-contributions/portal?month=2026-11&employee_id={worker_id}"
            )
            text = response.get_data(as_text=True)
            assert response.status_code == 200
            assert "₱1,200.00" in text
            assert "Nov 01&ndash;Nov 30, 2026" in text
            assert "includes drafts" in text
            assert "Calendar-month EE reconciliation" in text
            assert "Requires review" in text
            export = client.get(
                f"/admin/government-contributions/export?month=2026-11&report=payment&format=csv&employee_id={worker_id}"
            )
            assert b"Calendar-month deductions require review" in export.data
        finally:
            db.session.rollback()
            Payroll.query.filter_by(employee_id=worker_id).delete()
            Attendance.query.filter_by(employee_id=worker_id).delete()
            Employee.query.filter_by(id=worker_id).delete()
            db.session.commit()


def test_exports_in_all_formats(people):
    client = app.test_client()
    log_in(client, people["admin"])
    for report in ("register", "sss", "philhealth", "pagibig", "remittance", "payment", "liability", "labor", "cost_per_employee"):
        for fmt, mimetype in (("csv", "text/csv"), ("pdf", "application/pdf"),
                              ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")):
            response = client.get(f"/admin/government-contributions/export?month=2026-10&report={report}&format={fmt}")
            assert response.status_code == 200, (report, fmt)
            assert response.mimetype == mimetype
    workbook = load_workbook(io.BytesIO(client.get(
        "/admin/government-contributions/export?month=2026-10&company=Trece-Uno&report=sss&format=xlsx"
    ).data))
    sheet = workbook.active
    assert sheet["A1"].value == "SSS Monthly Report"
    assert [cell.value for cell in sheet[4]][0] == "Juan Remit"
    history = client.get(
        f"/admin/government-contributions/export?report=history&format=csv&employee_id={people['worker']}"
    )
    assert history.status_code == 200
    assert client.get("/admin/government-contributions/export?month=2026-10&report=bogus&format=csv").status_code == 404


def test_agency_pdfs_list_each_employee_and_totals(people):
    client = app.test_client()
    log_in(client, people["admin"])
    portal = client.get("/admin/government-contributions/portal?month=2026-10")
    text = portal.get_data(as_text=True)
    assert "SSS Projected PDF" in text and "PhilHealth PDF" in text and "Pag-IBIG PDF" in text
    for agency in ("sss", "philhealth", "pagibig"):
        response = client.get(f"/admin/government-contributions/export?month=2026-10&report={agency}&format=pdf")
        assert response.status_code == 200
        text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(response.data)).pages)
        assert "Juan Remit" in text and "Pedro Twin" in text
        assert "Employee Share" in text and "Employer Share" in text
        assert "ESTIMATED TOTAL (listed)" in text


def test_projected_agency_pdf_counts_open_today_only_once(people):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 11, 30, 12, 0, tzinfo=tz)

    with app.app_context(), patch("hris.datetime", FrozenDatetime):
        worker = Employee(first_name="Projected", last_name="Worker", role="staff",
                          company="Trece-Uno", daily_rate=645)
        db.session.add(worker)
        db.session.flush()
        worker_id = worker.id
        try:
            for day, clock_out in (
                (date(2026, 11, 28), time(17)),
                (date(2026, 11, 29), None),
                (date(2026, 11, 30), None),
            ):
                db.session.add(Attendance(
                    employee_id=worker_id, date=day, status="Present",
                    clock_in=datetime.combine(day, time(8)),
                    clock_out=datetime.combine(day, clock_out) if clock_out else None,
                    company="Trece-Uno",
                ))
            db.session.flush()
            month = date(2026, 11, 1)
            actual = build_government_contribution_month(month, only_employee_id=worker_id)["rows"][0]
            projected = build_government_contribution_month(
                month, only_employee_id=worker_id, project_open_today=True
            )["rows"][0]
            assert actual["actual_earnings"] == D("645.00")
            assert projected["actual_earnings"] == D("1290.00")
            assert projected["projected_date"] == date(2026, 11, 30)

            client = app.test_client()
            log_in(client, people["admin"])
            response = client.get(
                f"/admin/government-contributions/export?month=2026-11&report=sss&format=pdf"
                f"&employee_id={worker_id}&project_open_today=1"
            )
            text = " ".join(page.extract_text() for page in PdfReader(io.BytesIO(response.data)).pages)
            assert response.status_code == 200
            assert "Projected Worker" in text and "Nov 30 open clock-in" in text
            assert "1,290.00" in text
            db.session.add(Attendance(
                employee_id=worker_id, date=date(2026, 11, 30), status="Present",
                clock_in=datetime(2026, 11, 30, 8), clock_out=datetime(2026, 11, 30, 17),
                company="Trece-Uno",
            ))
            db.session.flush()
            completed = build_government_contribution_month(
                month, only_employee_id=worker_id, project_open_today=True
            )["rows"][0]
            assert completed["actual_earnings"] == D("1290.00")
            assert completed["projected_date"] is None
        finally:
            Attendance.query.filter_by(employee_id=worker_id).delete()
            db.session.delete(worker)
            db.session.commit()


def test_staff_cannot_access_government_contributions(people):
    client = app.test_client()
    log_in(client, people["staff"])
    for path in ("/admin/government-contributions", "/admin/government-contributions/portal",
                 "/admin/government-contributions/settings",
                 "/admin/government-contributions/export?report=register&format=csv"):
        assert client.get(path).status_code == 403


def test_admin_can_add_validated_settings_version_with_audit(people):
    client = app.test_client()
    log_in(client, people["admin"])
    page = client.get("/admin/government-contributions/settings/new")
    assert page.status_code == 200
    with client.session_transaction() as session:
        token = session["gov_contribution_csrf"]
    form = {
        "csrf_token": token, "effective_month": "2027-01", "default_workweek": "5",
        "philhealth_rate": "5", "philhealth_floor": "10000", "philhealth_ceiling": "100000",
        "pagibig_low_threshold": "1500", "pagibig_employee_rate_low": "1",
        "pagibig_employee_rate_high": "2", "pagibig_employer_rate": "2",
        "pagibig_max_fund_salary": "10000", "source_reference": "Test circular",
        "sss_table": "salary_from,salary_to,msc,employee_share,employer_share,ec\n0,9999.99,5000,250,500,10\n10000,,10000,500,1000,30",
    }
    assert client.post("/admin/government-contributions/settings/new", data=dict(form, csrf_token="bad")).status_code == 400
    invalid = client.post("/admin/government-contributions/settings/new",
                          data=dict(form, sss_table="0,100,5000,250,500,10"))
    assert invalid.status_code == 200
    assert "Invalid Government Contribution Settings" in invalid.get_data(as_text=True)
    try:
        saved = client.post("/admin/government-contributions/settings/new", data=form)
        assert saved.status_code == 302
        with app.app_context():
            setting = GovContributionSetting.query.filter_by(effective_month=date(2027, 1, 1)).one()
            assert setting.philhealth_rate == pytest.approx(0.05)
            assert len(setting.sss_brackets) == 2
            assert ContributionSettingsRepository.for_month(date(2027, 3, 1)).id == setting.id
            assert ContributionSettingsRepository.for_month(OCTOBER).id != setting.id
            calc = GovernmentContributionCalculator.for_month(date(2027, 3, 1))
            assert calc.sss.compute(12000).employee == D("500.00")
            audit = GovContributionAudit.query.filter_by(entity_id=setting.id).one()
            assert audit.action == "Created contribution settings"
    finally:
        with app.app_context():
            setting = GovContributionSetting.query.filter_by(effective_month=date(2027, 1, 1)).first()
            if setting is not None:
                GovContributionAudit.query.filter_by(entity_id=setting.id).delete()
                SSSContributionBracket.query.filter_by(setting_id=setting.id).delete()
                db.session.delete(setting)
                db.session.commit()
