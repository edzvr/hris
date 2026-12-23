from datetime import date, datetime, timedelta
import json
from math import isclose
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hris import (
    app,
    apply_overtime_details,
    attendance_overtime_is_payable,
    attendance_overtime_status,
    AllowanceSplitError,
    biometric_work_hours,
    build_payslip_breakdown,
    de_minimis_allowance_breakdown,
    holiday_multiplier,
    is_owner_admin_identity,
    manual_owner_contribution_deductions,
    payroll_cutoffs_in_month,
    payroll_cutoff_dates_in_month,
    payroll_attendance_records,
    payroll_statutory_deductions,
    payroll_worked_days_count,
    payroll_allowance_breakdown,
    rice_allowance_breakdown,
    rice_allowance_month_context,
    other_de_minimis_monthly_total,
    de_minimis_monthly_ceiling,
    payroll_overtime_hours,
    payroll_extra_pay,
    payroll_review_checklist,
    regular_attendance_hours,
    regular_day_pay,
    update_manual_owner_contribution_settings,
)
from utils.helpers import (
    compute_weekly_deductions,
    compute_weekly_employer_deductions,
)


@pytest.mark.parametrize(
    "days,expected_exempt,expected_excess",
    [(6, 1050, 0), (15, 2625, 0), (22, 3566.67, 283.33), (26, 3566.67, 983.33)],
)
def test_daily_allowance_split_respects_category_limits(days, expected_exempt, expected_excess):
    employee = SimpleNamespace(
        id=1, company='Trece-Uno', rice_allowance_per_day=175,
        de_minimis_split_start=date(2026, 12, 12),
    )
    attendance = [
        SimpleNamespace(date=date(2027, 1, day))
        for day in range(1, 32) if date(2027, 1, day).weekday() != 6
    ][:days]
    with app.app_context(), patch('hris.Payroll.query') as query:
        query.filter.return_value.all.return_value = []
        exempt, excess, split = payroll_allowance_breakdown(
            employee, date(2027, 1, 1), date(2027, 2, 1), attendance,
        )
    assert exempt == pytest.approx(expected_exempt)
    assert excess == pytest.approx(expected_excess)
    assert split['categories'] == {
        'rice': days * 122.5, 'laundry': days * 19.25, 'uniform': days * 33.25,
    }


def test_allowance_split_uses_saved_monthly_and_annual_history():
    employee = SimpleNamespace(
        id=1, company='Trece-Uno', rice_allowance_per_day=175,
        de_minimis_split_start=date(2026, 12, 12),
    )
    history = [
        SimpleNamespace(id=1, cutoff_start=date(2027, 3, 6), payslip_snapshot=json.dumps({'allowance_split': {
            'by_month': {'2027-03': {'rice': 0, 'laundry': 0, 'uniform': 7330}}
        }})),
        SimpleNamespace(id=2, cutoff_start=date(2027, 12, 4), payslip_snapshot=json.dumps({'allowance_split': {
            'by_month': {'2027-12': {'rice': 2450, 'laundry': 385, 'uniform': 660}}
        }})),
    ]
    with app.app_context(), patch('hris.Payroll.query') as query:
        query.filter.return_value.all.return_value = history
        exempt, excess, split = payroll_allowance_breakdown(
            employee, date(2027, 12, 18), date(2027, 12, 25),
            [SimpleNamespace(date=date(2027, 12, 20))],
        )
    assert exempt == pytest.approx(71.67)
    assert excess == pytest.approx(103.33)
    assert split['categories']['uniform'] == 33.25


def test_allowance_split_refuses_missing_finalized_history():
    employee = SimpleNamespace(
        id=1, company='Trece-Uno', rice_allowance_per_day=175,
        de_minimis_split_start=date(2026, 12, 12),
    )
    with app.app_context(), patch('hris.Payroll.query') as query:
        query.filter.return_value.all.return_value = [SimpleNamespace(id=2, cutoff_start=date(2026, 12, 12), payslip_snapshot=None)]
        with pytest.raises(AllowanceSplitError):
            payroll_allowance_breakdown(employee, date(2026, 12, 19), date(2026, 12, 26), [])


def test_allowance_split_counts_legacy_rice_paid_after_start():
    employee = SimpleNamespace(
        id=1, company='Trece-Uno', rice_allowance_per_day=175,
        de_minimis_split_start=date(2026, 12, 12),
    )
    previous = SimpleNamespace(
        id=2, cutoff_start=date(2026, 12, 5), cutoff_end=date(2026, 12, 11),
        payslip_snapshot=json.dumps({'rice_allowance_per_day': 175, 'rice_allowance_days': 6}),
    )
    dates = [date(2026, 12, day) for day in range(12, 32) if date(2026, 12, day).weekday() != 6][:15]
    with app.app_context(), patch('hris.Payroll.query') as query:
        query.filter.return_value.all.return_value = [previous]
        exempt, excess, _ = payroll_allowance_breakdown(
            employee, date(2026, 12, 12), date(2027, 1, 1),
            [SimpleNamespace(date=day) for day in dates],
        )
    assert exempt == pytest.approx(2237.5)
    assert excess == pytest.approx(387.5)


def test_allowance_split_resets_monthly_and_annual_limits_across_year():
    employee = SimpleNamespace(
        id=1, company='Trece-Uno', rice_allowance_per_day=175,
        de_minimis_split_start=date(2026, 12, 12),
    )
    previous = SimpleNamespace(
        id=2, cutoff_start=date(2026, 12, 19),
        payslip_snapshot=json.dumps({'allowance_split': {
            'by_month': {'2026-12': {'rice': 2490, 'laundry': 390, 'uniform': 660}}
        }}),
    )
    with app.app_context(), patch('hris.Payroll.query') as query:
        query.filter.return_value.all.return_value = [previous]
        exempt, excess, split = payroll_allowance_breakdown(
            employee, date(2026, 12, 26), date(2027, 1, 2),
            [SimpleNamespace(date=date(2026, 12, 31)), SimpleNamespace(date=date(2027, 1, 1))],
        )
    assert exempt == pytest.approx(201.67)
    assert excess == pytest.approx(148.33)
    assert set(split['by_month']) == {'2026-12', '2027-01'}


def test_trece_sunday_scheduled_hours_are_automatically_approved_as_rest_day_ot():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Trece-Uno"),
        date=date(2026, 9, 13),
        clock_in=datetime(2026, 9, 13, 8, 0),
        clock_out=datetime(2026, 9, 13, 12, 23),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = None
        apply_overtime_details(attendance)

    assert attendance.overtime_hours == 4
    assert attendance.is_restday_ot is True
    assert attendance.is_weekday_ot is False
    assert attendance.ot_status == "Approved"


@pytest.mark.parametrize(("clock_in", "clock_out", "expected"), [
    ((8, 0), (12, 0), 4),
    ((8, 0), (12, 45), 4),
    ((8, 0), (17, 0), 8),
    ((8, 30), (17, 0), 7.5),
    ((13, 0), (17, 0), 4),
    ((8, 0), (19, 0), 8),
])
def test_trece_sunday_rest_day_work_counts_up_to_eight_hours(clock_in, clock_out, expected):
    day = date(2026, 12, 20)
    attendance = SimpleNamespace(
        employee_id=1, employee=SimpleNamespace(company='Trece-Uno'),
        company='Trece-Uno', date=day,
        clock_in=datetime.combine(day, datetime.min.time()).replace(hour=clock_in[0], minute=clock_in[1]),
        clock_out=datetime.combine(day, datetime.min.time()).replace(hour=clock_out[0], minute=clock_out[1]),
        overtime_hours=0, ot_status=None,
        is_restday_ot=False, is_holiday_ot=False, is_weekday_ot=False,
    )
    with app.app_context(), patch('hris.OTApplication.query') as applications, patch('hris.Holiday.query') as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = None
        assert payroll_overtime_hours(attendance) == expected
        assert attendance_overtime_is_payable(attendance)
        assert payroll_extra_pay(attendance, 645) == pytest.approx(expected * 645 / 8 * 1.30)


def test_trece_sunday_approved_overtime_does_not_duplicate_rest_day_hours():
    day = date(2026, 12, 20)
    attendance = SimpleNamespace(
        employee_id=1, employee=SimpleNamespace(company='Trece-Uno'), company='Trece-Uno',
        date=day, clock_in=datetime(2026, 12, 20, 8), clock_out=datetime(2026, 12, 20, 18),
        overtime_hours=0, ot_status='Approved',
        is_restday_ot=False, is_holiday_ot=False, is_weekday_ot=False,
    )
    application = SimpleNamespace(start_time=datetime(2026, 12, 20, 13).time(),
                                  end_time=datetime(2026, 12, 20, 19).time())
    with app.app_context(), patch('hris.OTApplication.query') as applications, patch('hris.Holiday.query') as holidays:
        applications.filter_by.return_value.first.return_value = application
        holidays.filter_by.return_value.first.return_value = None
        assert payroll_overtime_hours(attendance) == 9
        assert payroll_extra_pay(attendance, 645) == pytest.approx(838.50 + 645 / 8 * 1.69)


def test_sunday_holiday_keeps_existing_special_holiday_calculation():
    day = date(2026, 12, 27)
    attendance = SimpleNamespace(
        employee_id=1, employee=SimpleNamespace(company='Trece-Uno'), company='Trece-Uno',
        date=day, clock_in=datetime(2026, 12, 27, 8), clock_out=datetime(2026, 12, 27, 17),
        overtime_hours=0, ot_status=None,
        is_restday_ot=False, is_holiday_ot=False, is_weekday_ot=False,
    )
    with app.app_context(), patch('hris.OTApplication.query') as applications, patch('hris.Holiday.query') as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = SimpleNamespace(holiday_type='Special Holiday')
        assert payroll_overtime_hours(attendance) == 4


def test_saved_payroll_with_old_sunday_rule_is_flagged_without_modification():
    day = date(2026, 12, 20)
    attendance = SimpleNamespace(
        date=day, employee=SimpleNamespace(company='Trece-Uno'),
        clock_in=datetime(2026, 12, 20, 10), clock_out=datetime(2026, 12, 20, 15),
    )
    employee = SimpleNamespace(id=1, company='Trece-Uno')
    record = SimpleNamespace(
        payslip_snapshot=json.dumps({'payroll_attendance_fingerprint': 'same'}),
        net_pay=1000, is_paid=True,
    )
    original = record.payslip_snapshot
    with (
        app.app_context(),
        patch('hris.payroll_cutoff_pending_issues', return_value=[]),
        patch('hris.payroll_attendance_fingerprint', return_value='same'),
        patch('hris.payroll_attendance_records', return_value=[attendance]),
        patch('hris.Holiday.query') as holidays,
    ):
        holidays.filter_by.return_value.first.return_value = None
        review = payroll_review_checklist(employee, record, date(2026, 12, 19), date(2026, 12, 26))
        assert any('predates the full Sunday rest-day rule' in alert for alert in review['alerts'])
        assert record.net_pay == 1000 and record.is_paid and record.payslip_snapshot == original
        record.payslip_snapshot = json.dumps({
            'payroll_attendance_fingerprint': 'same', 'trece_sunday_rest_day_rule': 1,
        })
        assert not payroll_review_checklist(employee, record, date(2026, 12, 19), date(2026, 12, 26))['alerts']


def test_previously_rejected_trece_sunday_punches_still_count_as_automatic_rest_day_ot():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Trece-Uno"),
        date=date(2026, 10, 4),
        clock_in=datetime(2026, 10, 4, 7, 30),
        clock_out=datetime(2026, 10, 4, 12, 23),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Rejected",
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications:
        applications.filter_by.return_value.first.return_value = None
        assert payroll_overtime_hours(attendance) == 4
        assert attendance_overtime_is_payable(attendance)
        assert attendance_overtime_status(attendance) == "Approved"
        assert regular_attendance_hours(attendance) == 4


@pytest.mark.parametrize(
    "hour,minute,second,expected",
    [
        (17, 0, 0, 0),
        (17, 1, 0, 0),
        (17, 59, 0, 0),
        (18, 1, 0, 1),
        (19, 0, 0, 1),
        (20, 1, 0, 3),
        (23, 59, 0, 3),
    ],
)
def test_weekday_pending_overtime_starts_at_five_oh_one(hour, minute, second, expected):
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Auto-Expert"),
        date=date(2026, 9, 14),
        clock_in=datetime(2026, 9, 14, 8, 0),
        clock_out=datetime(2026, 9, 14, hour, minute, second),
        overtime_hours=1,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = None
        assert payroll_overtime_hours(attendance) == expected
        apply_overtime_details(attendance)

    assert attendance.overtime_hours == expected
    assert attendance.is_weekday_ot is False
    assert attendance.ot_status is None


def test_non_trece_sunday_overtime_is_still_limited_to_three_full_hours():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Auto Expert"),
        date=date(2026, 9, 13),
        clock_in=datetime(2026, 9, 13, 8, 0),
        clock_out=datetime(2026, 9, 13, 22, 30),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = None
        assert payroll_overtime_hours(attendance) == 3
        apply_overtime_details(attendance)

    assert attendance.overtime_hours == 3


def test_holiday_pending_overtime_keeps_existing_five_pm_start():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Auto-Expert"),
        date=date(2026, 9, 14),
        clock_in=datetime(2026, 9, 14, 8),
        clock_out=datetime(2026, 9, 14, 19),
        overtime_hours=2,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )
    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = SimpleNamespace()
        assert payroll_overtime_hours(attendance) == 2
        apply_overtime_details(attendance)
    assert attendance.overtime_hours == 2
    assert attendance.ot_status is None


def test_approved_application_caps_at_three_hours_even_if_clock_out_is_earlier():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Auto Expert"),
        date=date(2026, 9, 14),
        clock_in=datetime(2026, 9, 14, 8, 0),
        clock_out=datetime(2026, 9, 14, 20, 0),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )
    application = SimpleNamespace(
        start_time=datetime(2026, 9, 14, 18, 0).time(),
        end_time=datetime(2026, 9, 14, 21, 45).time(),
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = application
        holidays.filter_by.return_value.first.return_value = None
        apply_overtime_details(attendance)

    assert attendance.overtime_hours == 3
    assert attendance.ot_status == "Approved"
    assert attendance.is_weekday_ot is True


def test_five_to_seven_pm_application_counts_two_approved_hours():
    attendance = SimpleNamespace(
        employee_id=1,
        date=date(2026, 10, 5),
        clock_out=datetime(2026, 10, 5, 18, 30),
        ot_status="Approved",
        overtime_hours=1.5,
    )
    application = SimpleNamespace(
        start_time=datetime(2026, 10, 5, 17, 0).time(),
        end_time=datetime(2026, 10, 5, 19, 0).time(),
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications:
        applications.filter_by.return_value.first.return_value = application
        hours = payroll_overtime_hours(attendance)

    assert hours == 2


@pytest.mark.parametrize(
    "day,company,end_time,expected_hours",
    [
        (date(2026, 12, 11), "Trece-Uno", (18, 41), 2),
        (date(2026, 12, 12), "Trece-Uno", (17, 21), 20 / 60),
        (date(2026, 12, 12), "Trece-Uno", (18, 41), 100 / 60),
        (date(2026, 12, 12), "Trece-Uno", (21, 1), 3),
        (date(2026, 12, 12), "Auto Expert", (18, 41), 1),
    ],
)
def test_approved_overtime_uses_company_rule_and_effective_date(day, company, end_time, expected_hours):
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company=company),
        company=company,
        date=day,
        clock_in=datetime.combine(day, datetime.min.time()).replace(hour=8),
        clock_out=datetime.combine(day, datetime.min.time()).replace(hour=22),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )
    application = SimpleNamespace(
        start_time=datetime.min.time().replace(hour=17, minute=1),
        end_time=datetime.min.time().replace(hour=end_time[0], minute=end_time[1]),
    )
    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = application
        holidays.filter_by.return_value.first.return_value = None
        assert apply_overtime_details(attendance)
        assert payroll_overtime_hours(attendance) == pytest.approx(expected_hours)
        assert payroll_extra_pay(attendance, 600) == pytest.approx(expected_hours * 600 / 8 * 1.25)


def test_trece_sunday_preserves_minutes_without_the_weekday_cap():
    day = date(2026, 12, 13)
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Trece-Uno"),
        company="Trece-Uno",
        date=day,
        clock_in=datetime(2026, 12, 13, 8),
        clock_out=datetime(2026, 12, 13, 13, 20),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )
    application = SimpleNamespace(
        start_time=datetime(2026, 12, 13, 12).time(),
        end_time=datetime(2026, 12, 13, 13, 20).time(),
    )
    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = application
        holidays.filter_by.return_value.first.return_value = None
        assert apply_overtime_details(attendance)
        assert payroll_overtime_hours(attendance) == pytest.approx(5 + 20 / 60)
        assert payroll_extra_pay(attendance, 600) == pytest.approx(520)


def test_payslip_uses_approved_ot_applications_and_daily_rice_allowance():
    employee = SimpleNamespace(
        id=5,
        company="Trece-Uno",
        daily_rate=600,
        allowance=0,
        incentives=0,
        rice_allowance_per_day=95,
        loan_balance=0,
    )
    attendance_records = []
    for day in (3, 5, 6, 7, 8, 9):
        target_date = date(2026, 10, day)
        has_approved_ot = day in (5, 6, 7)
        attendance_records.append(SimpleNamespace(
            id=day,
            employee_id=employee.id,
            employee=employee,
            date=target_date,
            hours=8,
            clock_in=datetime(2026, 10, day, 8, 0),
            clock_out=datetime(2026, 10, day, 23, 50)
            if has_approved_ot else datetime(2026, 10, day, 17, 0),
            overtime_hours=5.83 if has_approved_ot else 0,
            ot_status="Approved" if has_approved_ot else None,
            is_restday_ot=False,
            is_holiday_ot=False,
            is_weekday_ot=has_approved_ot,
        ))
    payroll_record = SimpleNamespace(
        cutoff_start=date(2026, 10, 3),
        cutoff_end=date(2026, 10, 9),
        gross_income=4443.75,
        total_deductions=500,
        net_pay=4513.75,
        sss=0,
        philhealth=0,
        pagibig=0,
        withholding_tax=0,
        loan=500,
        liability_deduction=0,
        cash_advance=0,
        loan_deduction_applied=False,
    )
    application = SimpleNamespace(
        start_time=datetime(2026, 10, 5, 18, 0).time(),
        end_time=datetime(2026, 10, 5, 21, 0).time(),
    )

    employee.full_name = lambda: "Test Staff"
    employee.job_description = None
    payroll_record.other_deductions = 0
    with (
        app.app_context(),
        patch("hris.payroll_attendance_records", return_value=attendance_records),
        patch("hris.Attendance.query") as attendance_query,
        patch("hris.OTApplication.query") as applications,
        patch("hris.Holiday.query") as holidays,
    ):
        attendance_query.filter.return_value.all.return_value = attendance_records
        applications.filter_by.return_value.first.side_effect = [
            application, application, application,
            application, application, application,
        ]
        holidays.filter_by.return_value.first.return_value = None
        from hris import calculate_payslip_breakdown
        payslip = calculate_payslip_breakdown(employee, payroll_record)

    assert payslip["basic_pay"] == 3600
    assert payslip["basic_hours"] == 48
    assert payslip["regular_overtime_hours"] == 9
    assert payslip["regular_overtime"] == 843.75
    assert payslip["company_loan"] == 500
    assert payslip["rice_allowance"] == 570
    assert payslip["rice_allowance_days"] == 6
    assert payslip["rice_allowance_exempt"] == 570
    assert payslip["rice_allowance_taxable"] == 0
    assert payslip["gross_pay"] == 5013.75
    assert payslip["adjustment"] == 0


def test_payslip_shows_halfday_reduction_as_deduction_and_includes_rice_subsidy():
    employee = SimpleNamespace(
        id=5,
        company="Trece-Uno",
        daily_rate=600,
        allowance=0,
        incentives=0,
        rice_allowance_per_day=95,
        loan_balance=0,
    )
    attendance_records = [
        SimpleNamespace(
            id=1,
            employee_id=employee.id,
            employee=employee,
            date=date(2026, 10, 6),
            hours=4,
            clock_in=datetime(2026, 10, 6, 8, 0),
            clock_out=datetime(2026, 10, 6, 13, 0),
            overtime_hours=0,
            ot_status=None,
            is_restday_ot=False,
            is_holiday_ot=False,
            is_weekday_ot=False,
        ),
        SimpleNamespace(
            id=2,
            employee_id=employee.id,
            employee=employee,
            date=date(2026, 10, 7),
            hours=8,
            clock_in=datetime(2026, 10, 7, 8, 0),
            clock_out=datetime(2026, 10, 7, 17, 0),
            overtime_hours=0,
            ot_status=None,
            is_restday_ot=False,
            is_holiday_ot=False,
            is_weekday_ot=False,
        ),
    ]
    payroll_record = SimpleNamespace(
        cutoff_start=date(2026, 10, 3),
        cutoff_end=date(2026, 10, 9),
        gross_income=1200,
        total_deductions=300,
        net_pay=1090,
        sss=0,
        philhealth=0,
        pagibig=0,
        withholding_tax=0,
        loan=0,
        liability_deduction=0,
        cash_advance=0,
        loan_deduction_applied=False,
    )

    employee.full_name = lambda: "Test Staff"
    employee.job_description = None
    payroll_record.other_deductions = 0
    with (
        app.app_context(),
        patch("hris.payroll_attendance_records", return_value=attendance_records),
        patch("hris.Attendance.query") as attendance_query,
        patch("hris.Holiday.query") as holidays,
    ):
        attendance_query.filter.return_value.all.return_value = attendance_records
        holidays.filter_by.return_value.first.return_value = None
        from hris import calculate_payslip_breakdown
        payslip = calculate_payslip_breakdown(employee, payroll_record)

    assert payslip["actual_worked_days"] == 2
    assert payslip["basic_hours"] == 12
    assert payslip["basic_pay"] == 1200
    assert payslip["late_ut_hours"] == 4
    assert payslip["late_ut"] == 300
    assert payslip["rice_allowance_per_day"] == 95
    assert payslip["rice_allowance"] == 190
    assert payslip["attendance_deduction"] == 300
    assert payslip["gross_pay"] == 1390
    assert payslip["total_deductions"] == 300
    assert payslip["net_pay"] == 1090
    assert payslip["adjustment"] == 0


def test_attendance_overtime_without_application_is_not_approved():
    attendance = SimpleNamespace(
        employee_id=1,
        employee=SimpleNamespace(company="Auto Expert"),
        date=date(2026, 9, 13),
        clock_in=datetime(2026, 9, 13, 8, 0),
        clock_out=datetime(2026, 9, 13, 19, 0),
        overtime_hours=0,
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
        ot_status="Pending",
    )

    with app.app_context(), patch("hris.OTApplication.query") as applications, patch("hris.Holiday.query") as holidays:
        applications.filter_by.return_value.first.return_value = None
        holidays.filter_by.return_value.first.return_value = None
        approved = apply_overtime_details(attendance)

    assert approved is False
    assert attendance.overtime_hours == 2
    assert attendance.is_restday_ot is False
    assert attendance.is_weekday_ot is False
    assert attendance.ot_status is None


def test_overtime_multipliers_match_dole_day_types():
    cases = (
        (date(2026, 9, 14), None, 1.25),
        (date(2026, 9, 13), None, 1.69),
        (date(2026, 9, 14), "Special Non-Working Holiday", 1.69),
        (date(2026, 9, 13), "Special Non-Working Holiday", 1.95),
        (date(2026, 9, 14), "Regular Holiday", 2.60),
        (date(2026, 9, 13), "Regular Holiday", 3.38),
    )

    with app.app_context():
        for target_date, holiday_type, expected in cases:
            attendance = SimpleNamespace(
                date=target_date,
                is_restday_ot=False,
                ot_status="Approved",
                overtime_hours=2,
            )
            holiday = (
                SimpleNamespace(holiday_type=holiday_type)
                if holiday_type
                else None
            )
            with patch("hris.Holiday.query") as holidays:
                holidays.filter_by.return_value.first.return_value = holiday
                assert holiday_multiplier(attendance) == expected


def test_trece_sunday_does_not_add_rest_day_to_basic_pay():
    attendance = SimpleNamespace(
        employee=SimpleNamespace(company="Trece-Uno"),
        date=date(2026, 9, 13),
        hours=9,
    )

    with app.app_context(), patch("hris.Holiday.query") as holidays:
        holidays.filter_by.return_value.first.return_value = None
        pay = regular_day_pay(attendance, 695)

    assert pay == 0


def test_regular_day_pay_deducts_unpaid_lunch_and_prorates_half_day():
    attendance = SimpleNamespace(
        date=date(2026, 9, 14),
        hours=5,
        clock_in=datetime(2026, 9, 14, 8, 0),
        clock_out=datetime(2026, 9, 14, 13, 0),
    )

    with app.app_context(), patch("hris.Holiday.query") as holidays:
        holidays.filter_by.return_value.first.return_value = None
        pay = regular_day_pay(attendance, 600)

    assert pay == 300


def test_regular_hours_ignore_early_clock_in_and_unpaid_lunch_period():
    early_clock_in = datetime(2026, 9, 14, 7, 34)
    just_after_noon = datetime(2026, 9, 14, 12, 46)
    after_lunch = datetime(2026, 9, 14, 13, 30)

    assert biometric_work_hours(early_clock_in, just_after_noon) == 4.0
    assert biometric_work_hours(
        early_clock_in, datetime(2026, 9, 14, 13, 0)
    ) == 4.0
    assert biometric_work_hours(early_clock_in, after_lunch) == 4.5


def test_regular_day_pay_applies_half_day_pay_when_early_punch_out_is_during_lunch():
    attendance = SimpleNamespace(
        date=date(2026, 9, 14),
        hours=4.43,
        clock_in=datetime(2026, 9, 14, 7, 34),
        clock_out=datetime(2026, 9, 14, 12, 46),
    )

    with app.app_context(), patch("hris.Holiday.query") as holidays:
        holidays.filter_by.return_value.first.return_value = None
        pay = regular_day_pay(attendance, 600)

    assert pay == 300


def test_regular_day_pay_uses_clock_times_for_undertime():
    attendance = SimpleNamespace(
        date=date(2026, 9, 14),
        hours=8,
        clock_in=datetime(2026, 9, 14, 8, 0),
        clock_out=datetime(2026, 9, 14, 16, 0),
    )

    with app.app_context(), patch("hris.Holiday.query") as holidays:
        holidays.filter_by.return_value.first.return_value = None
        pay = regular_day_pay(attendance, 600)

    assert pay == 525


def test_payroll_counts_only_one_completed_attendance_per_date():
    earlier_record = SimpleNamespace(id=1, date=date(2026, 9, 12))
    later_record = SimpleNamespace(id=2, date=date(2026, 9, 12))
    employee = SimpleNamespace(id=1, company='Auto Expert')

    with app.app_context(), patch("hris.Attendance.query") as attendance_query:
        attendance_query.filter.return_value.order_by.return_value.all.return_value = [later_record, earlier_record]
        records = payroll_attendance_records(employee, date(2026, 9, 12), date(2026, 9, 19))

    assert records == [later_record]


def test_auto_expert_sunday_attendance_is_not_paid_in_payroll():
    saturday_record = SimpleNamespace(id=1, date=date(2026, 9, 12))
    sunday_record = SimpleNamespace(id=2, date=date(2026, 9, 13))
    employee = SimpleNamespace(id=1, company='Auto Expert')

    with app.app_context(), patch("hris.Attendance.query") as attendance_query:
        attendance_query.filter.return_value.order_by.return_value.all.return_value = [sunday_record, saturday_record]
        records = payroll_attendance_records(employee, date(2026, 9, 12), date(2026, 9, 19))

    assert records == [saturday_record]


def test_approved_auto_expert_sunday_ot_is_included_for_restday_pay():
    sunday_ot = SimpleNamespace(
        id=2,
        date=date(2026, 9, 13),
        ot_status="Approved",
    )
    employee = SimpleNamespace(id=1, company="Auto Expert")

    with app.app_context(), patch("hris.Attendance.query") as attendance_query:
        attendance_query.filter.return_value.order_by.return_value.all.return_value = [sunday_ot]
        records = payroll_attendance_records(employee, date(2026, 9, 12), date(2026, 9, 19))

    assert records == [sunday_ot]


def test_trece_payroll_counts_six_workdays_when_sunday_rest_day_is_attended():
    employee = SimpleNamespace(id=1, company="Trece-Uno")
    records = [
        SimpleNamespace(date=date(2026, 9, day))
        for day in (12, 13, 14, 15, 16, 17, 18)
    ]

    assert payroll_worked_days_count(employee, records) == 6


def test_trece_six_day_payroll_deductions_use_editable_daily_rate():
    deductions = compute_weekly_deductions(600 * 6 * 4, weeks=4)

    assert deductions == {
        "sss": 181.25,
        "philhealth": 90.0,
        "pagibig": 50.0,
        "total": 321.25,
    }


def test_rice_allowance_always_uses_current_de_minimis_ceiling():
    employee = SimpleNamespace(
        rice_allowance_per_day=200,
        rice_allowance_is_de_minimis=False,
        rice_allowance_ceiling=0,
    )

    assert rice_allowance_breakdown(employee, worked_days=15, cutoff_count=5) == (2500, 500)


def test_rice_allowance_defaults_to_95_per_worked_day_without_paying_the_ceiling():
    employee = SimpleNamespace(
        rice_allowance_per_day=0,
        rice_allowance_is_de_minimis=True,
        rice_allowance_ceiling=0,
    )

    assert rice_allowance_breakdown(employee, worked_days=6, cutoff_count=5) == (570, 0)
    assert de_minimis_allowance_breakdown(
        employee, worked_days=6, cutoff_count=5
    ) == (570, 0)


def test_auto_expert_gets_no_rice_de_minimis():
    employee = SimpleNamespace(company="Auto-Expert", rice_allowance_per_day=95)

    assert rice_allowance_breakdown(employee, worked_days=6, cutoff_count=5) == (0, 0)
    assert de_minimis_allowance_breakdown(employee, worked_days=6, cutoff_count=5) == (0, 0)
    assert rice_allowance_breakdown(
        SimpleNamespace(company="Trece-Uno", rice_allowance_per_day=95), worked_days=6,
    ) == (570, 0)


def test_trece_rice_subsidy_is_paid_for_every_worked_day_in_five_cutoff_month():
    employee = SimpleNamespace(
        id=17,
        company="Trece-Uno",
        payroll_attendance_exempt=False,
        rice_allowance_per_day=95,
    )
    prior_attendance = [
        SimpleNamespace(date=date(2026, 10, day))
        for day in range(3, 31)
        if date(2026, 10, day).weekday() != 6
    ]

    with patch(
        "hris.payroll_attendance_records",
        return_value=prior_attendance,
    ):
        rice_days, rice_used = rice_allowance_month_context(
            employee, date(2026, 10, 31), worked_days=6
        )

    assert rice_days == 6
    assert rice_used == 2280
    # PHP 570 for 6 days; only PHP 220 fits under the PHP 2,500 monthly de minimis ceiling.
    assert rice_allowance_breakdown(
        employee, rice_days, cutoff_count=5, monthly_used=rice_used
    ) == (220, 350)


def test_other_de_minimis_is_combined_for_display_but_keeps_category_limits():
    employee = SimpleNamespace(
        rice_allowance_per_day=0,
        laundry_allowance=400,
        medical_allowance=1000,
        uniform_allowance=800,
        christmas_gift_allowance=500,
        meal_allowance=300,
    )

    assert other_de_minimis_monthly_total(employee) == 3000
    exempt, taxable = de_minimis_allowance_breakdown(employee, worked_days=0)
    assert isclose(exempt, 100 + 250 + (8000 / 12 / 4) + 125 + 75)
    assert isclose(taxable, 200 - (8000 / 12 / 4))
    assert isclose(
        de_minimis_monthly_ceiling(),
        2500 + 400 + (12000 / 12) + (8000 / 12) + (6000 / 12) + (0.30 * 610 * 26),
    )
    rice_employee = SimpleNamespace(
        rice_allowance_per_day=200,
        laundry_allowance=0,
        medical_allowance=0,
        uniform_allowance=0,
        christmas_gift_allowance=0,
        meal_allowance=0,
    )
    four_cutoff_split = de_minimis_allowance_breakdown(
        rice_employee, worked_days=5, cutoff_count=4
    )
    five_cutoff_split = de_minimis_allowance_breakdown(
        rice_employee, worked_days=5, cutoff_count=5
    )
    assert four_cutoff_split == (1000, 0)
    assert five_cutoff_split == (1000, 0)
    assert de_minimis_allowance_breakdown(
        rice_employee,
        worked_days=5,
        cutoff_count=5,
        rice_monthly_used=2000,
    ) == (500, 500)
    assert compute_weekly_employer_deductions(600 * 6 * 4, weeks=4) == {
        "sss": 362.5,
        "sss_ec": 2.5,
        "philhealth": 90.0,
        "pagibig": 50.0,
    }


def test_weekly_contribution_share_adjusts_for_four_or_five_cutoffs():
    assert payroll_cutoffs_in_month(date(2026, 9, 12)) == 4
    assert payroll_cutoffs_in_month(date(2026, 10, 3)) == 5

    five_cutoff_deductions = compute_weekly_deductions(600 * 6 * 5, weeks=5)
    assert five_cutoff_deductions == {
        "sss": 180.0,
        "philhealth": 90.0,
        "pagibig": 40.0,
        "total": 310.0,
    }


def test_owner_admin_is_attendance_exempt_and_uses_full_manual_monthly_contributions_on_selected_cutoff():
    deduction_cutoff = date(2026, 10, 17)
    owner = SimpleNamespace(
        id=88,
        role="admin",
        first_name="Randolf",
        company="Trece-Uno",
        payroll_attendance_exempt=True,
        manual_monthly_sss=1800,
        manual_monthly_philhealth=500,
        manual_monthly_pagibig=400,
        manual_contribution_cutoff_start=deduction_cutoff,
    )

    assert is_owner_admin_identity(owner.role, "randolfronquillo20@gmail.com")
    assert is_owner_admin_identity("ADMIN", "edzvronquillo@gmail.com")
    assert not is_owner_admin_identity("admin", "randolfronquillo@gmail.com")
    assert not is_owner_admin_identity("staff", "edzvroniquillo@gmail.com")
    assert payroll_cutoff_dates_in_month(deduction_cutoff) == [
        date(2026, 10, 3),
        date(2026, 10, 10),
        date(2026, 10, 17),
        date(2026, 10, 24),
        date(2026, 10, 31),
    ]
    assert manual_owner_contribution_deductions(owner, deduction_cutoff) == {
        "sss": 1800.0,
        "philhealth": 500.0,
        "pagibig": 400.0,
    }
    assert manual_owner_contribution_deductions(owner, date(2026, 10, 24)) == {
        "sss": 0.0,
        "philhealth": 0.0,
        "pagibig": 0.0,
    }
    with app.app_context(), patch("hris.Attendance.query") as attendance_query:
        assert payroll_attendance_records(
            owner, date(2026, 10, 17), date(2026, 10, 24)
        ) == []
        attendance_query.filter.assert_not_called()


def test_admin_can_save_monthly_manual_owner_contributions_and_selected_cutoff():
    owner = SimpleNamespace(
        id=88,
        payroll_attendance_exempt=True,
        manual_monthly_sss=0,
        manual_monthly_philhealth=0,
        manual_monthly_pagibig=0,
        manual_contribution_cutoff_start=None,
    )
    selected_cutoff = date(2026, 10, 24)
    form_data = {
        "manual_monthly_sss_88": "1800",
        "manual_monthly_philhealth_88": "500",
        "manual_monthly_pagibig_88": "400",
        "manual_contribution_cutoff_start_88": selected_cutoff.isoformat(),
    }

    update_manual_owner_contribution_settings(owner, form_data, date(2026, 10, 3))

    assert owner.manual_monthly_sss == 1800
    assert owner.manual_monthly_philhealth == 500
    assert owner.manual_monthly_pagibig == 400
    assert owner.manual_contribution_cutoff_start == selected_cutoff

    try:
        update_manual_owner_contribution_settings(
            owner,
            {"manual_contribution_cutoff_start_88": "2026-11-07"},
            date(2026, 10, 3),
        )
    except ValueError:
        pass
    else:
        raise AssertionError("Cutoff selections outside the month must be rejected.")


def test_statutory_contributions_recalculate_instead_of_using_stale_overrides():
    calculated = {"sss": 181.25, "philhealth": 90.0, "pagibig": 50.0}
    payroll_record = SimpleNamespace(
        sss_override=120,
        philhealth_override=20,
        pagibig_override=25,
    )

    assert payroll_statutory_deductions(payroll_record, calculated) == calculated


def test_trece_sunday_pay_survives_rejected_attendance_status_and_adds_approved_app_ot():
    attendance = SimpleNamespace(
        id=1,
        employee_id=1,
        employee=SimpleNamespace(company="Trece-Uno"),
        date=date(2026, 9, 13),
        hours=8,
        clock_in=datetime(2026, 9, 13, 8, 0),
        clock_out=datetime(2026, 9, 13, 19, 0),
        overtime_hours=2,
        ot_status="Rejected",
        is_restday_ot=False,
        is_holiday_ot=False,
        is_weekday_ot=False,
    )
    employee = SimpleNamespace(
        id=1,
        company="Trece-Uno",
        daily_rate=600,
        allowance=0,
        incentives=0,
        loan_balance=0,
    )
    weekday_attendances = [
        SimpleNamespace(
            employee=employee,
            date=date(2026, 9, day),
            hours=8,
            overtime_hours=0,
            ot_status=None,
            is_restday_ot=False,
            is_holiday_ot=False,
            is_weekday_ot=False,
        )
        for day in (12, 14, 15, 16, 17, 18)
    ]
    payroll_record = SimpleNamespace(
        cutoff_start=date(2026, 9, 12),
        cutoff_end=date(2026, 9, 18),
        gross_income=4233.75,
        sss=0,
        philhealth=0,
        pagibig=0,
        withholding_tax=0,
        loan=0,
        liability_deduction=0,
        cash_advance=0,
        total_deductions=0,
        net_pay=4233.75,
        loan_deduction_applied=False,
    )

    application = SimpleNamespace(
        start_time=datetime(2026, 9, 13, 17, 0).time(),
        end_time=datetime(2026, 9, 13, 19, 30).time(),
    )
    employee.full_name = lambda: "Test Staff"
    employee.job_description = None
    payroll_record.other_deductions = 0
    with (
        app.app_context(),
        patch("hris.payroll_attendance_records", return_value=[attendance, *weekday_attendances]),
        patch("hris.Attendance.query") as attendance_query,
        patch("hris.OTApplication.query") as applications,
        patch("hris.Holiday.query") as holidays,
        patch("hris.de_minimis_allowance_breakdown", return_value=(0, 0)),
    ):
        applications.filter_by.return_value.first.return_value = application
        attendance_query.filter.return_value.all.return_value = [attendance, *weekday_attendances]
        holidays.filter_by.return_value.first.return_value = None
        from hris import calculate_payslip_breakdown
        payslip = calculate_payslip_breakdown(employee, payroll_record)

    assert payslip["rest_day_pay"] == 633.75
    assert payslip["rest_day_hours"] == 6.5
    assert payslip["rest_day"] == 0
    assert payslip["rest_day_overtime_hours"] == 0
    assert payslip["sunday_overtime"] == 0
    assert payslip["basic_pay"] == 3600
    assert payslip["actual_worked_days"] == 6