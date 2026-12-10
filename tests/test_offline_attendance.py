from datetime import date, datetime
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from hris import app
from models import Attendance, AttendanceCorrection, AttendanceRuleSettings, AttendanceSyncEvent, Employee, db


@pytest.fixture
def staff_accounts():
    with app.app_context():
        existing = db.session.get(AttendanceRuleSettings, 1)
        old_date = existing.block_from_date if existing else None
        if existing:
            existing.block_from_date = date(2026, 3, 2)
        else:
            db.session.add(AttendanceRuleSettings(id=1, block_from_date=date(2026, 3, 2)))
        first = Employee(first_name='Offline', last_name='One', role='staff', company='Auto Expert')
        second = Employee(first_name='Offline', last_name='Two', role='staff', company='Auto Expert')
        db.session.add_all([first, second])
        db.session.commit()
        ids = first.id, second.id
    try:
        yield ids
    finally:
        with app.app_context():
            db.session.rollback()
            AttendanceSyncEvent.query.filter(AttendanceSyncEvent.employee_id.in_(ids)).delete(synchronize_session=False)
            AttendanceCorrection.query.filter(AttendanceCorrection.employee_id.in_(ids)).delete(synchronize_session=False)
            Attendance.query.filter(Attendance.employee_id.in_(ids)).delete(synchronize_session=False)
            Employee.query.filter(Employee.id.in_(ids)).delete(synchronize_session=False)
            settings = db.session.get(AttendanceRuleSettings, 1)
            if old_date is None:
                db.session.delete(settings)
            else:
                settings.block_from_date = old_date
            db.session.commit()


def sign_in(client, employee_id):
    with client.session_transaction() as session:
        session['_user_id'] = str(employee_id)
        session['_fresh'] = True


def event(employee_id, **values):
    return {'client_event_id': str(uuid4()), 'client_employee_id': str(employee_id), **values}


def test_blocked_clock_in_unblocks_after_correction_and_replays_are_idempotent(staff_accounts):
    employee_id, other_id = staff_accounts
    with app.app_context():
        db.session.add_all([
            Attendance(employee_id=employee_id, date=date(2026, 3, 1), status='Present',
                       clock_in=datetime(2026, 3, 1, 8)),
            Attendance(employee_id=employee_id, date=date(2026, 3, 3), status='Present',
                       clock_in=datetime(2026, 3, 3, 8)),
        ])
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    punch = event(employee_id, clockin='1', event_time='2026-03-04T08:00:00+08:00')
    with patch('hris.notify_attendance_event'):
        blocked = client.post(f'/attendance_api/{employee_id}', data=punch)
        assert blocked.status_code == 409
        assert blocked.json['blocked_date'] == '2026-03-03'
        native = client.post(f'/attendance_action/{employee_id}', data=punch)
        assert '/attendance/correction?correction_date=2026-03-03' in native.location

        correction = event(
            employee_id, correction_date='2026-03-03', requested_clock_in='2026-03-03T08:00',
            requested_clock_out='2026-03-03T17:00', reason='Missed clock out',
        )
        headers = {'X-Requested-With': 'XMLHttpRequest'}
        first = client.post('/attendance/correction', data=correction, headers=headers)
        replay = client.post('/attendance/correction', data=correction, headers=headers)
        assert first.status_code == replay.status_code == 200
        assert first.json == replay.json
        assert client.post(f'/attendance_api/{employee_id}', data=punch).status_code == 200
        assert client.post(f'/attendance_api/{employee_id}', data=punch).status_code == 200
        mismatch = client.post(
            f'/attendance_api/{employee_id}',
            data={**punch, 'event_time': '2026-03-04T09:00:00+08:00'},
        )
        assert mismatch.status_code == 409
        out = event(employee_id, clockout='1', event_time='2026-03-04T17:00:00+08:00')
        assert client.post(f'/attendance_api/{employee_id}', data=out).status_code == 200
        assert client.post(f'/attendance_api/{employee_id}', data=out).status_code == 200

    with app.app_context():
        assert AttendanceCorrection.query.filter_by(employee_id=employee_id).count() == 1
        current = Attendance.query.filter_by(employee_id=employee_id, date=date(2026, 3, 4)).one()
        assert current.clock_out == datetime(2026, 3, 4, 17)
        assert AttendanceSyncEvent.query.filter_by(employee_id=employee_id).count() == 3
        AttendanceCorrection.query.filter_by(employee_id=employee_id).one().status = 'Rejected'
        db.session.commit()
    next_punch = event(employee_id, clockin='1', event_time='2026-03-05T08:00:00+08:00')
    assert client.post(f'/attendance_api/{employee_id}', data=next_punch).json['blocked_date'] == '2026-03-03'
    sign_in(client, other_id)
    assert client.post(f'/attendance_api/{employee_id}', data=punch).status_code == 403
    assert client.post('/attendance/correction', data=correction, headers=headers).status_code == 400


def test_no_record_and_recorded_absence_do_not_block_clock_in(staff_accounts):
    employee_id, _ = staff_accounts
    with app.app_context():
        db.session.add(Attendance(employee_id=employee_id, date=date(2026, 3, 3), status='Absent'))
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    with patch('hris.notify_attendance_event'):
        response = client.post(f'/attendance_api/{employee_id}', data=event(
            employee_id, clockin='1', event_time='2026-03-05T08:00:00+08:00',
        ))
    assert response.status_code == 200
    assert response.json['status'] == 'success'


def test_duplicate_clockin_reports_conflict_without_overwriting_record(staff_accounts):
    employee_id, _ = staff_accounts
    with app.app_context():
        db.session.add(Attendance(
            employee_id=employee_id, date=date(2026, 3, 3), status='Present',
            clock_in=datetime(2026, 3, 3, 8), clock_out=datetime(2026, 3, 3, 17),
        ))
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    response = client.post(f'/attendance_api/{employee_id}', data=event(
        employee_id, clockin='1', event_time='2026-03-03T08:01:00+08:00',
    ))
    assert response.json['status'] == 'warning'
    assert response.json['code'] == 'attendance_already_exists'
    assert response.json['clock_in'] == '2026-03-03T08:00:00'
    assert response.json['clock_out'] == '2026-03-03T17:00:00'
    with app.app_context():
        record = Attendance.query.filter_by(employee_id=employee_id, date=date(2026, 3, 3)).one()
        assert record.clock_in == datetime(2026, 3, 3, 8)
        assert record.clock_out == datetime(2026, 3, 3, 17)


def test_clockout_confirmation_and_repeat_report_recorded_times(staff_accounts):
    employee_id, _ = staff_accounts
    with app.app_context():
        db.session.add(Attendance(
            employee_id=employee_id, date=date(2026, 3, 3), status='Present',
            clock_in=datetime(2026, 3, 3, 8),
        ))
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    with patch('hris.notify_attendance_event'):
        response = client.post(f'/attendance_api/{employee_id}', data=event(
            employee_id, clockout='1', event_time='2026-03-03T17:00:00+08:00',
        ))
    assert response.json['status'] == 'success'
    assert response.json['recorded_clock_in'] == '2026-03-03T08:00:00'
    assert response.json['recorded_clock_out'] == '2026-03-03T17:00:00'
    repeated = client.post(f'/attendance_api/{employee_id}', data=event(
        employee_id, clockout='1', event_time='2026-03-03T17:01:00+08:00',
    ))
    assert repeated.json['code'] == 'attendance_clockout_exists'
    assert repeated.json['clock_out'] == '2026-03-03T17:00:00'


def test_duplicate_records_do_not_report_an_arbitrary_confirmed_time(staff_accounts):
    employee_id, _ = staff_accounts
    with app.app_context():
        db.session.add_all([
            Attendance(employee_id=employee_id, date=date(2026, 3, 3), status='Present',
                       clock_in=datetime(2026, 3, 3, hour))
            for hour in (8, 9)
        ])
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    for action in ('clockin', 'clockout'):
        response = client.post(f'/attendance_api/{employee_id}', data=event(
            employee_id, event_time='2026-03-03T17:00:00+08:00', **{action: '1'},
        ))
        assert response.json['status'] == 'warning'
        assert 'Multiple attendance records' in response.json['message']
        assert 'clock_in' not in response.json
        assert 'clock_out' not in response.json


def test_dashboard_only_exposes_unambiguous_confirmed_times(staff_accounts):
    employee_id, _ = staff_accounts
    today = datetime.now(ZoneInfo('Asia/Manila')).date()
    with app.app_context():
        db.session.add(Attendance(
            employee_id=employee_id, date=today, status='Present',
            clock_in=datetime.combine(today, datetime.min.time()).replace(hour=8),
            clock_out=datetime.combine(today, datetime.min.time()).replace(hour=17),
        ))
        db.session.commit()
    client = app.test_client()
    sign_in(client, employee_id)
    page = client.get('/dashboard_staff')
    assert page.status_code == 200
    assert f'clockin: "{today.isoformat()}T08:00:00"' in page.get_data(as_text=True)
    assert f'clockout: "{today.isoformat()}T17:00:00"' in page.get_data(as_text=True)

    with app.app_context():
        db.session.add(Attendance(
            employee_id=employee_id, date=today, status='Present',
            clock_in=datetime.combine(today, datetime.min.time()).replace(hour=9),
        ))
        db.session.commit()
    page = client.get('/dashboard_staff').get_data(as_text=True)
    assert 'clockin: ""' in page
    assert 'clockout: ""' in page
