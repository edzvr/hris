from datetime import date, datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from io import BytesIO
from importlib import import_module
import hashlib
import sqlite3
import zipfile
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from PIL import Image
from pypdf import PdfWriter

from hris import app, build_database_backup_bytes, medical_assistance_eligible, medical_assistance_remaining, verify_backup_documents
from models import Employee, MedicalAssistanceDocument, MedicalAssistanceRequest, db


@pytest.fixture
def medical_people(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    monkeypatch.setitem(app.config, 'MEDICAL_ASSISTANCE_STAFF_ENABLED', True)
    today = datetime.now(ZoneInfo('Asia/Manila')).date()
    with app.app_context():
        admin = Employee(first_name='Review', last_name='Admin', role='admin')
        staff = Employee(first_name='Eligible', last_name='Staff', role='staff', company='Trece-Uno',
                         employment_status='Regular', date_started=date(today.year - 2, 1, 1))
        other = Employee(first_name='Other', last_name='Staff', role='staff', company='Auto Expert',
                         employment_status='Regular', date_started=date(today.year - 2, 1, 1))
        probation = Employee(first_name='New', last_name='Staff', role='staff', company='Trece-Uno',
                             employment_status='Probationary', date_started=date(today.year - 2, 1, 1))
        db.session.add_all([admin, staff, other, probation])
        db.session.commit()
        ids = admin.id, staff.id, other.id, probation.id
    try:
        yield ids
    finally:
        with app.app_context():
            db.session.rollback()
            applications = MedicalAssistanceRequest.query.filter(
                MedicalAssistanceRequest.employee_id.in_(ids)
            ).all()
            for application in applications:
                db.session.delete(application)
            db.session.flush()
            Employee.query.filter(Employee.id.in_(ids)).delete(synchronize_session=False)
            db.session.commit()


def client_for(employee_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = str(employee_id)
        session['_fresh'] = True
    return client


def token(client, url):
    assert client.get(url).status_code == 200
    with client.session_transaction() as session:
        return session['medical_assistance_csrf']


def receipt():
    image = BytesIO()
    Image.new('RGB', (4, 4), 'white').save(image, format='PNG')
    return BytesIO(image.getvalue()), 'receipt.png'


def apply(client, csrf, amount, category='dental'):
    return client.post('/medical-assistance', data={
        'csrf_token': csrf, 'category': category, 'amount': amount, 'receipt': receipt(),
    }, content_type='multipart/form-data', follow_redirects=True)


def test_approval_cap_private_files_and_separate_companies(medical_people, tmp_path):
    admin_id, staff_id, other_id, _ = medical_people
    staff, admin, other = client_for(staff_id), client_for(admin_id), client_for(other_id)
    staff_token = token(staff, '/medical-assistance')
    admin_token = token(admin, '/admin/medical-assistance?company=Trece-Uno')
    assert staff.get('/medical-assistance').headers['Cache-Control'] == 'private, no-store'
    assert admin.get('/admin/medical-assistance').headers['Cache-Control'] == 'private, no-store'
    assert 'para sa Admin review' in apply(staff, staff_token, '7000').get_data(as_text=True)
    with app.app_context():
        first = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id).one()
        first_id, doc_id = first.id, first.documents[0].id
    assert other.get(f'/medical-assistance/documents/{doc_id}').status_code == 403
    assert staff.get(f'/medical-assistance/documents/{doc_id}').status_code == 200
    document = admin.get(f'/medical-assistance/documents/{doc_id}')
    assert document.status_code == 200 and document.headers['Cache-Control'] == 'private, no-store'
    assert admin.get('/admin/medical-assistance?company=Auto+Expert').get_data(as_text=True).find('Eligible Staff') == -1
    assert other.get('/admin/medical-assistance').status_code == 403
    with app.app_context():
        stored = db.session.get(MedicalAssistanceDocument, doc_id)
        original = stored.content
        backup = build_database_backup_bytes()
        stored.content = b'changed'
        db.session.commit()
    snapshot = tmp_path / 'snapshot.db'
    snapshot.write_bytes(backup)
    with sqlite3.connect(snapshot) as connection:
        assert connection.execute(
            'SELECT content FROM medical_assistance_documents WHERE id = ?', (doc_id,)
        ).fetchone()[0] == original
    assert staff.get(f'/medical-assistance/documents/{doc_id}').status_code == 404
    invalid = admin.post(f'/admin/medical-assistance/{first_id}/approve?company=Trece-Uno', data={
        'csrf_token': admin_token, 'approved_amount': '7000',
    }, follow_redirects=True)
    assert b'required document is unavailable or invalid' in invalid.data
    assert b'<option value="Trece-Uno" selected>' in invalid.data
    with app.app_context():
        db.session.get(MedicalAssistanceDocument, doc_id).content = original
        db.session.commit()
    approved = admin.post(f'/admin/medical-assistance/{first_id}/approve', data={
        'csrf_token': admin_token, 'approved_amount': '7000',
    }, follow_redirects=True)
    assert b'Approval does not record payment' in approved.data
    assert b'PHP 3,000.00' in staff.get('/medical-assistance').data
    assert 'para sa Admin review' in apply(staff, staff_token, '4000', 'optical').get_data(as_text=True)
    with app.app_context():
        second_id = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id, status='Pending').one().id
    denied = admin.post(f'/admin/medical-assistance/{second_id}/approve', data={
        'csrf_token': admin_token, 'approved_amount': '4000',
    }, follow_redirects=True)
    assert b'exceeds the remaining annual limit' in denied.data
    assert admin.post(f'/admin/medical-assistance/{second_id}/approve', data={
        'csrf_token': admin_token, 'approved_amount': '3000',
    }).status_code == 302
    assert b'PHP 0.00' in staff.get('/medical-assistance').data
    with app.app_context():
        approved_rows = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id, status='Approved').all()
        assert sum(item.approved_amount for item in approved_rows) == 10000
        assert all(item.approval_year == datetime.now(ZoneInfo('Asia/Manila')).year for item in approved_rows)
    repeated = admin.post(f'/admin/medical-assistance/{second_id}/approve', data={
        'csrf_token': admin_token, 'approved_amount': '1',
    }, follow_redirects=True)
    assert b'already reviewed' in repeated.data


def test_eligibility_documents_and_csrf_are_enforced(medical_people):
    admin_id, staff_id, _, probation_id = medical_people
    staff, probation, admin = client_for(staff_id), client_for(probation_id), client_for(admin_id)
    probation_token = token(probation, '/medical-assistance')
    assert 'regular staff' in apply(probation, probation_token, '100').get_data(as_text=True)
    staff_token = token(staff, '/medical-assistance')
    assert staff.post('/medical-assistance', data={'category': 'dental'}).status_code == 400
    missing = apply(staff, staff_token, '100', 'illness').get_data(as_text=True)
    assert 'Upload all required documents' in missing
    bad = staff.post('/medical-assistance', data={
        'csrf_token': staff_token, 'category': 'dental', 'amount': '100',
        'receipt': (BytesIO(b'%PDF-bad'), 'receipt.pdf'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert b'readable, unencrypted PDF' in bad.data
    assert 'valid amount' in apply(staff, staff_token, '10.001').get_data(as_text=True)
    with app.app_context():
        assert MedicalAssistanceRequest.query.count() == 0
        assert MedicalAssistanceDocument.query.count() == 0
        regular = Employee(employment_status='Regular', date_started=date(2024, 2, 29))
        assert not medical_assistance_eligible(regular, date(2025, 2, 28))
        assert medical_assistance_eligible(regular, date(2025, 3, 1))
        assert not medical_assistance_eligible(Employee(employment_status='Regular', date_started=date(9999, 1, 1)), date.today())
    admin_token = token(admin, '/admin/medical-assistance')
    assert admin.post('/admin/medical-assistance/999/approve', data={
        'csrf_token': admin_token, 'approved_amount': '1',
    }).status_code == 404


def test_staff_access_can_be_disabled_without_blocking_admin(medical_people, monkeypatch):
    admin_id, staff_id, _, _ = medical_people
    staff, admin = client_for(staff_id), client_for(admin_id)
    assert apply(staff, token(staff, '/medical-assistance'), '100').status_code == 200
    with app.app_context():
        doc_id = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id).one().documents[0].id
    monkeypatch.setitem(app.config, 'MEDICAL_ASSISTANCE_STAFF_ENABLED', False)
    assert staff.get('/medical-assistance').status_code == 404
    assert staff.post('/medical-assistance').status_code == 404
    assert staff.get(f'/medical-assistance/documents/{doc_id}').status_code == 404
    assert admin.get(f'/medical-assistance/documents/{doc_id}').status_code == 200
    assert b'Staff access is disabled' in admin.get('/admin/medical-assistance').data


def test_medical_pdf_download_preserves_original(medical_people):
    _, staff_id, _, _ = medical_people
    staff = client_for(staff_id)
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    pdf = BytesIO()
    writer.write(pdf)
    original = pdf.getvalue()
    response = staff.post('/medical-assistance', data={
        'csrf_token': token(staff, '/medical-assistance'), 'category': 'dental', 'amount': '100',
        'receipt': (BytesIO(original), 'receipt.pdf'),
    }, content_type='multipart/form-data')
    assert response.status_code == 302
    with app.app_context():
        doc_id = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id).one().documents[0].id
    assert staff.get(f'/medical-assistance/documents/{doc_id}').data == original


def test_approved_balances_are_separate_per_calendar_year(medical_people):
    _, staff_id, _, _ = medical_people
    with app.app_context():
        db.session.add_all([
            MedicalAssistanceRequest(employee_id=staff_id, category='dental', requested_amount=5000,
                                     status='Approved', approved_amount=5000, approval_year=2026),
            MedicalAssistanceRequest(employee_id=staff_id, category='dental', requested_amount=8000,
                                     status='Pending'),
            MedicalAssistanceRequest(employee_id=staff_id, category='dental', requested_amount=1000,
                                     status='Rejected'),
        ])
        db.session.commit()
        assert medical_assistance_remaining(staff_id, 2026) == 5000
        assert medical_assistance_remaining(staff_id, 2027) == 10000


def test_concurrent_approvals_do_not_exceed_cap(medical_people):
    with app.app_context():
        if db.engine.url.database in (None, '', ':memory:'):
            pytest.skip('Requires a file-backed database with independent connections')
    admin_id, staff_id, _, _ = medical_people
    staff = client_for(staff_id)
    staff_token = token(staff, '/medical-assistance')
    assert apply(staff, staff_token, '7000').status_code == 200
    assert apply(staff, staff_token, '7000').status_code == 200
    with app.app_context():
        ids = [row.id for row in MedicalAssistanceRequest.query.filter_by(employee_id=staff_id).all()]
    barrier = Barrier(2)
    def approve(application_id):
        admin = client_for(admin_id)
        csrf = token(admin, '/admin/medical-assistance')
        barrier.wait(timeout=10)
        return admin.post(f'/admin/medical-assistance/{application_id}/approve', data={
            'csrf_token': csrf, 'approved_amount': '7000',
        }).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(approve, ids))
    assert statuses == [302, 302]
    with app.app_context():
        approved = MedicalAssistanceRequest.query.filter_by(employee_id=staff_id, status='Approved').all()
        assert len(approved) == 1
        assert approved[0].approved_amount == 7000


def test_backup_checks_medical_documents(tmp_path):
    database = tmp_path / 'backup.db'
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE hr_documents (employee_id INTEGER, attachment_filename TEXT, wet_signed_filename TEXT)')
        connection.execute('CREATE TABLE employee_documents (employee_id INTEGER, stored_filename TEXT)')
        connection.execute('CREATE TABLE hr_templates (stored_filename TEXT)')
        connection.execute('CREATE TABLE medical_assistance_documents (content BLOB, sha256 TEXT)')
        connection.execute('INSERT INTO medical_assistance_documents VALUES (?, ?)',
                           (b'example', hashlib.sha256(b'example').hexdigest()))
    data = database.read_bytes()
    stream = BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        verify_backup_documents(archive, data)
        with sqlite3.connect(database) as connection:
            connection.execute('UPDATE medical_assistance_documents SET content = ?', (b'changed',))
        with pytest.raises(OSError, match='invalid medical assistance document'):
            verify_backup_documents(archive, database.read_bytes())


def test_medical_migration_creates_tables_and_is_idempotent(monkeypatch):
    migration = import_module('migrations.versions.f0a1b2c3d4e5_add_medical_assistance')
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE employees (id INTEGER PRIMARY KEY)'))
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        inspector = sa.inspect(connection)
        assert inspector.has_table('medical_assistance_requests')
        assert inspector.has_table('medical_assistance_documents')
