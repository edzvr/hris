import io
import os
import sqlite3
import tempfile
import zipfile
from contextlib import closing

import pytest

from hris import app, build_complete_backup_zip
from models import AuditLog, Employee, HRDocument, db


def client_for(employee_id):
    client = app.test_client()
    with client.session_transaction() as session:
        session['_user_id'] = str(employee_id)
        session['_fresh'] = True
    return client


def test_admin_backup_contains_all_employees_and_is_logged():
    with app.app_context():
        admin = Employee.query.filter(Employee.role.ilike('%admin%')).first()
        employee_count = Employee.query.count()
        audit_count = AuditLog.query.filter_by(action='Downloaded full database backup').count()

    response = client_for(admin.id).get('/admin/backup/download')

    assert response.status_code == 200
    assert 'attachment' in response.headers['Content-Disposition']
    assert '_DL_' in response.headers['Content-Disposition']
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'backup.db')
        with open(path, 'wb') as backup_file:
            backup_file.write(response.data)
        connection = sqlite3.connect(path)
        try:
            assert connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert connection.execute('SELECT COUNT(*) FROM employees').fetchone()[0] == employee_count
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert {'payrolls', 'attendances', 'loans'} <= tables
            assert 'app_secrets' not in tables
        finally:
            connection.close()
    with app.app_context():
        assert AuditLog.query.filter_by(
            action='Downloaded full database backup'
        ).count() == audit_count + 1


def test_staff_cannot_download_backup():
    with app.app_context():
        staff = Employee.query.filter(
            ~Employee.role.ilike('%admin%'), Employee.role.ilike('%staff%')
        ).first()

    response = client_for(staff.id).get('/admin/backup/download')

    assert response.status_code == 403
    assert client_for(staff.id).get('/download_db').status_code == 403


def test_backup_page_offers_complete_zip_without_local_db_file():
    with app.app_context():
        admin = Employee.query.filter(Employee.role.ilike('%admin%')).first()
    client = client_for(admin.id)
    page = client.get('/backup')
    assert page.status_code == 200
    assert b'No database file found' not in page.data
    assert b'Download Complete Backup' in page.data
    response = client.get('/download_db')
    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert 'hris_database.db' in archive.namelist()
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'b.db')
        with open(path, 'wb') as handle:
            handle.write(archive.read('hris_database.db'))
        connection = sqlite3.connect(path)
        try:
            assert connection.execute('select count(*) from employees').fetchone()[0] > 0
        finally:
            connection.close()
    assert b'Last backup downloaded' in client.get('/backup').data


def test_complete_backup_includes_configured_storage_and_legacy_uploads(tmp_path, monkeypatch):
    with app.app_context():
        admin = Employee.query.filter(Employee.role.ilike('%admin%')).first()
        admin_id = admin.id
        document = HRDocument(
            employee_id=admin_id, document_type='Contract', subject='Test document',
            body='Test record', attachment_filename='signed.pdf',
        )
        db.session.add(document)
        db.session.commit()
        document_id = document.id

    paths = {
        'UPLOAD_FOLDER': ('uploads', 'employee_201/12/document.pdf', b'201 document'),
        'FILES_FOLDER': ('company', 'auto-expert/file.pdf', b'company file'),
        'HR_DOCUMENTS_FOLDER': ('documents', f'{admin_id}/signed.pdf', b'signed document'),
        'HR_TEMPLATES_FOLDER': ('templates', 'template.docx', b'HR template'),
    }
    for key, (folder, filename, content) in paths.items():
        root = tmp_path / folder
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        monkeypatch.setitem(app.config, key, str(root))
    static_root = tmp_path / 'static'
    legacy_file = static_root / 'uploads' / 'photo.jpg'
    legacy_file.parent.mkdir(parents=True)
    legacy_file.write_bytes(b'legacy photo')
    monkeypatch.setattr(app, 'static_folder', str(static_root))

    try:
        response = client_for(admin_id).get('/download_db')
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            assert archive.read('static/uploads/employee_201/12/document.pdf') == b'201 document'
            assert archive.read('static/files/auto-expert/file.pdf') == b'company file'
            assert archive.read(f'instance/hr_documents/{admin_id}/signed.pdf') == b'signed document'
            assert archive.read('instance/hr_templates/template.docx') == b'HR template'
            assert archive.read('legacy/static/uploads/photo.jpg') == b'legacy photo'
            snapshot = tmp_path / 'snapshot.db'
            snapshot.write_bytes(archive.read('hris_database.db'))
            with closing(sqlite3.connect(snapshot)) as connection:
                record = connection.execute(
                    'SELECT body, attachment_filename FROM hr_documents WHERE id = ?', (document_id,)
                ).fetchone()
            assert record == ('Test record', 'signed.pdf')
            assert b'instance/hr_documents/' in archive.read('BACKUP_CONTENTS.txt')
    finally:
        with app.app_context():
            db.session.delete(db.session.get(HRDocument, document_id))
            db.session.commit()


def test_complete_backup_fails_if_storage_is_missing(tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path / 'missing'))
    with app.app_context(), pytest.raises(FileNotFoundError):
        build_complete_backup_zip()
    with app.app_context():
        admin = Employee.query.filter(Employee.role.ilike('%admin%')).first()
    response = client_for(admin.id).get('/download_db', follow_redirects=True)
    assert b'Backup failed because required file storage could not be read' in response.data


def test_complete_backup_rejects_missing_referenced_hr_document(tmp_path, monkeypatch):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    with app.app_context():
        admin = Employee.query.filter(Employee.role.ilike('%admin%')).first()
        admin_id = admin.id
        document = HRDocument(
            employee_id=admin_id, document_type='Contract', subject='Missing document',
            body='Test record', attachment_filename='missing.pdf',
        )
        db.session.add(document)
        db.session.commit()
        document_id = document.id
    try:
        response = client_for(admin_id).get('/download_db', follow_redirects=True)
        assert b'a referenced document is missing' in response.data
        assert response.mimetype == 'text/html'
    finally:
        with app.app_context():
            db.session.delete(db.session.get(HRDocument, document_id))
            db.session.commit()
