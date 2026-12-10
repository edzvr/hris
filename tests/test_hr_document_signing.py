import base64
import hashlib
import struct
import zlib
from datetime import date, datetime
from io import BytesIO
from pathlib import Path

from flask import render_template
from pypdf import PdfReader
from pypdf.generic import ContentStream
from reportlab.pdfbase.pdfmetrics import stringWidth

import hris
from hris import (
    HR_DOCUMENT_TYPES,
    app,
    default_hr_document_body,
    hr_document_footer_note,
    hr_document_signature_statement,
    liability_cutoff_deduction,
)
from models import AuditLog, Employee, EmployeeLiability, HRDocument, Loan, PayslipVerification, db


def log_in(client, employee):
    with client.session_transaction() as session:
        session['_user_id'] = str(employee.id)
        session['_fresh'] = True


def tiny_signature_png():
    def chunk(kind, data):
        return (
            struct.pack('>I', len(data))
            + kind
            + data
            + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack('>IIBBBBB', 1, 1, 8, 6, 0, 0, 0)
    pixels = zlib.compress(b'\x00\x10\x10\x10\xff')
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', header)
        + chunk(b'IDAT', pixels)
        + chunk(b'IEND', b'')
    )


def assert_loan_pdf_vertical_margins(reader):
    qr_found = False
    for page in reader.pages:
        assert float(page.mediabox.height) == 792
        y = None
        leading = 0
        image_matrix = None
        for operands, operator in ContentStream(page.get_contents(), reader).operations:
            if operator == b'Tm':
                y = float(operands[5])
            elif operator == b'TL':
                leading = float(operands[0])
            elif operator == b'T*' and y is not None:
                y -= leading
            elif operator in (b'Tj', b'TJ') and y is not None:
                assert 74 <= y <= 710, (y, operands)
            elif operator == b'cm':
                image_matrix = [float(value) for value in operands]
            elif operator == b'Do' and image_matrix and image_matrix[:4] == [70, 0, 0, 70]:
                assert image_matrix[5] >= 72
                qr_found = True
    assert qr_found


def test_document_records_are_grouped_by_type_without_losing_actions():
    employee = Employee(first_name='Test', last_name='Staff')
    documents = [
        HRDocument(id=1, employee=employee, document_type='Memo', subject='New memo', status='Issued'),
        HRDocument(id=2, employee=employee, document_type='Contract', subject='Contract record', status='Issued'),
        HRDocument(id=3, employee=employee, document_type='Memo', subject='Older memo', status='Issued'),
    ]
    with app.test_request_context('/hr-documents'):
        html = render_template(
            'hr_documents.html', documents=documents, archived_documents=[],
            employees=[], liabilities=[], document_types=HR_DOCUMENT_TYPES, is_admin=True,
            hr_document_csrf='test', draft_bodies={}, signature_statements={},
        )
        empty_html = render_template(
            'hr_documents.html', documents=[], archived_documents=[],
            employees=[], liabilities=[], document_types=HR_DOCUMENT_TYPES, is_admin=True,
            hr_document_csrf='test', draft_bodies={}, signature_statements={},
        )

    groups = html.split('<section class="document-group">')[1:]
    assert len(groups) == 2
    assert '<h3>Contract (1)</h3>' in groups[0]
    assert 'Contract record' in groups[0] and 'New memo' not in groups[0]
    assert '<h3>Memo (2)</h3>' in groups[1]
    assert groups[1].index('New memo') < groups[1].index('Older memo')
    for document_id in (1, 2, 3):
        assert f'/hr-documents/{document_id}/download' in html
        assert f'name="document_id" value="{document_id}"' in html
    assert 'No HR documents found.' in empty_html


def test_loan_deduction_agreement_sets_php_500_per_cutoff_minimum():
    staff = Employee(
        first_name='Loan',
        last_name='Staff',
        company='Trece-Uno',
    )

    body = default_hr_document_body('Loan Deduction Agreement', staff)
    signature_statement = hr_document_signature_statement('Loan Deduction Agreement')

    assert HR_DOCUMENT_TYPES['Loan Deduction Agreement']
    assert 'at least PHP 500.00 per payroll cutoff' in body
    assert 'final deduction' in body
    assert 'subject to applicable law' in body
    assert 'at least PHP 500.00 per payroll cutoff' in signature_statement
    assert 'voluntarily authorize' in signature_statement
    footer_note = hr_document_footer_note('Loan Deduction Agreement')
    assert 'Loan deductions are limited' in footer_note
    assert 'admission of fault' not in footer_note
    assert hr_document_footer_note('Contract') is None
    assert 'Acknowledgment confirms receipt only' in hr_document_footer_note('NTE')


def test_issued_document_sends_only_matching_company_printable_pdf(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    monkeypatch.setitem(app.config, 'HR_DOCUMENT_TRECE_EMAILS', 'trece1@example.test,trece2@example.test')
    monkeypatch.setitem(app.config, 'HR_DOCUMENT_AUTO_EXPERT_EMAILS', 'auto1@example.test,auto2@example.test')
    messages = []
    monkeypatch.setattr(hris, 'send_notification_email', lambda recipients, subject, body, attachments=None, **kw: (
        messages.append((recipients, attachments)) or True
    ))
    with app.app_context():
        admin = Employee(first_name='Print', last_name='Admin', role='admin')
        trece = Employee(first_name='Print', last_name='Trece', role='staff', company='Trece', email='staff1@example.test')
        auto = Employee(first_name='Print', last_name='Auto', role='staff', company='Auto Expert', email='staff2@example.test')
        db.session.add_all([admin, trece, auto])
        db.session.commit()
        admin_id, trece_id, auto_id = admin.id, trece.id, auto.id
    client = app.test_client()
    with app.app_context():
        log_in(client, db.session.get(Employee, admin_id))
    try:
        original_pdf = b'%PDF-1.4\nUploaded confidential document'
        response = client.post('/hr-documents', data={
            'employee_id': str(trece_id), 'document_type': 'Memo', 'subject': 'Uploaded memo',
            'body': 'Memo details', 'issue_now': 'true',
            'attachment': (BytesIO(original_pdf), 'memo.pdf'),
        }, content_type='multipart/form-data', follow_redirects=True)
        assert b'Company PDF emails accepted for delivery' in response.data
        assert [message[0] for message in messages] == [
            ['staff1@example.test'], ['trece1@example.test'], ['trece2@example.test'],
        ]
        assert messages[0][1] is None
        assert all(message[1][0][1] == original_pdf for message in messages[1:])
        messages.clear()

        assert client.post('/hr-documents', data={
            'employee_id': str(auto_id), 'document_type': 'Memo',
            'subject': 'Draft memo', 'body': 'Generated printable text',
        }).status_code == 302
        assert not messages
        with app.app_context():
            document_id = HRDocument.query.filter_by(employee_id=auto_id).one().id
        assert client.post('/hr-documents', data={
            'action': 'issue', 'document_id': str(document_id),
        }).status_code == 302
        assert [message[0] for message in messages] == [
            ['staff2@example.test'], ['auto1@example.test'], ['auto2@example.test'],
        ]
        assert messages[0][1] is None
        pdf_bytes = messages[1][1][0][1]
        assert messages[2][1][0][1] == pdf_bytes
        assert 'Generated printable text' in PdfReader(BytesIO(pdf_bytes)).pages[0].extract_text()
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter(HRDocument.employee_id.in_([trece_id, auto_id])).delete(synchronize_session=False)
            PayslipVerification.query.filter(PayslipVerification.employee_id.in_([trece_id, auto_id])).delete(synchronize_session=False)
            Employee.query.filter(Employee.id.in_([admin_id, trece_id, auto_id])).delete(synchronize_session=False)
            db.session.commit()


def test_company_pdf_email_failure_retry_and_unknown_company(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    monkeypatch.setitem(app.config, 'HR_DOCUMENT_TRECE_EMAILS', 'one@example.test,two@example.test')
    messages = []
    def send(recipients, subject, body, attachments=None, **kwargs):
        messages.append(recipients)
        return recipients != ['two@example.test']
    monkeypatch.setattr(hris, 'send_notification_email', send)
    with app.app_context():
        admin = Employee(first_name='Retry', last_name='Admin', role='admin')
        staff = Employee(first_name='Retry', last_name='Staff', role='staff', company='Trece-Uno')
        db.session.add_all([admin, staff])
        db.session.commit()
        admin_id, staff_id = admin.id, staff.id
    client = app.test_client()
    with app.app_context():
        log_in(client, db.session.get(Employee, admin_id))
    try:
        response = client.post('/hr-documents', data={
            'employee_id': str(staff_id), 'document_type': 'Memo', 'subject': 'Retry memo',
            'body': 'Body', 'issue_now': 'true',
        }, follow_redirects=True)
        assert b'PDF email failed for 1 company recipient' in response.data
        with app.app_context():
            document_id = HRDocument.query.filter_by(employee_id=staff_id).one().id
        with client.session_transaction() as session:
            csrf = session['hr_document_csrf']
        assert client.post('/hr-documents', data={
            'action': 'email_company_pdf', 'document_id': str(document_id),
        }).status_code == 400
        messages.clear()
        response = client.post('/hr-documents', data={
            'action': 'email_company_pdf', 'document_id': str(document_id), 'csrf_token': csrf,
        }, follow_redirects=True)
        assert b'PDF email failed for 1 company recipient' in response.data
        assert messages == [['one@example.test'], ['two@example.test']]
        messages.clear()
        with app.app_context():
            db.session.get(Employee, staff_id).company = 'Unknown'
            db.session.commit()
        response = client.post('/hr-documents', data={
            'action': 'email_company_pdf', 'document_id': str(document_id), 'csrf_token': csrf,
        }, follow_redirects=True)
        assert b'employee company is not recognized' in response.data
        assert not messages
        with app.app_context():
            db.session.get(Employee, staff_id).company = 'Trece-Uno'
            db.session.commit()
        monkeypatch.setitem(app.config, 'HR_DOCUMENT_TRECE_EMAILS', 'one@example.test')
        response = client.post('/hr-documents', data={
            'action': 'email_company_pdf', 'document_id': str(document_id), 'csrf_token': csrf,
        }, follow_redirects=True)
        assert b'check the company email configuration' in response.data
        assert not messages
        with client.session_transaction() as session:
            session['_user_id'] = str(staff_id)
        assert client.post('/hr-documents', data={
            'action': 'email_company_pdf', 'document_id': str(document_id), 'csrf_token': csrf,
        }).status_code == 403
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter_by(employee_id=staff_id).delete()
            PayslipVerification.query.filter_by(employee_id=staff_id).delete()
            Employee.query.filter(Employee.id.in_([admin_id, staff_id])).delete(synchronize_session=False)
            db.session.commit()


def test_admin_issues_private_pdf_and_staff_can_typed_sign_once():
    with app.app_context():
        admin = Employee(first_name='HR', last_name='Admin', role='admin')
        staff = Employee(first_name='HR', last_name='Staff', role='staff', company='Trece-Uno')
        other_staff = Employee(first_name='Other', last_name='Staff', role='staff', company='Trece-Uno')
        db.session.add_all([admin, staff, other_staff])
        db.session.flush()
        liability = EmployeeLiability(
            employee_id=staff.id,
            category='Cash Shortage',
            description='Test deduction',
            total_amount=1000,
            deduction_per_cutoff=250,
            status='Open',
            amount_deducted=100,
            acknowledgment_status='Pending',
        )
        db.session.add(liability)
        db.session.commit()
        admin_id, staff_id, other_staff_id = admin.id, staff.id, other_staff.id
        liability_id = liability.id
    document_id = None
    try:
        admin_client = app.test_client()
        with app.app_context():
            log_in(admin_client, db.session.get(Employee, admin_id))
        response = admin_client.post(
            '/hr-documents',
            data={
                'employee_id': str(staff_id),
                'document_type': 'Liability Agreement',
                'subject': 'Deduction agreement',
                'body': 'Agreed deduction schedule: PHP 250 per cutoff.',
                'liability_id': str(liability_id),
                'signature_required': '1',
                'issue_now': 'true',
                'attachment': (BytesIO(b'%PDF-1.4\nTest agreement PDF'), 'deduction-agreement.pdf'),
            },
            content_type='multipart/form-data',
        )
        assert response.status_code == 302
        with app.app_context():
            document = HRDocument.query.filter_by(employee_id=staff_id).one()
            document_id = document.id
            assert document.status == 'Issued'
            assert document.attachment_sha256
            assert document.attachment_filename.endswith('.pdf')
            assert liability_cutoff_deduction(staff_id) == 250

        staff_client = app.test_client()
        with app.app_context():
            log_in(staff_client, db.session.get(Employee, staff_id))
        response = staff_client.get('/hr-documents')
        assert response.status_code == 200
        assert b'Deduction agreement' in response.data
        assert b'voluntarily authorize' in response.data
        assert staff_client.get(f'/hr-documents/{document_id}/attachment').status_code == 200

        other_client = app.test_client()
        with app.app_context():
            log_in(other_client, db.session.get(Employee, other_staff_id))
        assert other_client.get(f'/hr-documents/{document_id}/attachment').status_code == 403
        assert other_client.post(
            '/hr-documents',
            data={
                'action': 'sign',
                'document_id': str(document_id),
                'signature_method': 'typed',
                'signature_name': 'HR Staff',
                'signature_confirmation': '1',
            },
        ).status_code == 403

        drawn_document = admin_client.post(
            '/hr-documents',
            data={
                'employee_id': str(other_staff_id),
                'document_type': 'Memo',
                'subject': 'Drawn-signature memo',
                'signature_required': '1',
                'issue_now': 'true',
            },
        )
        assert drawn_document.status_code == 302
        with app.app_context():
            drawn_record = HRDocument.query.filter_by(subject='Drawn-signature memo').one()
            drawn_document_id = drawn_record.id
        image_data = 'data:image/png;base64,' + base64.b64encode(tiny_signature_png()).decode('ascii')
        response = other_client.post(
            '/hr-documents',
            data={
                'action': 'sign',
                'document_id': str(drawn_document_id),
                'signature_method': 'drawn',
                'signature_name': 'Other Staff',
                'signature_confirmation': '1',
                'signature_image': image_data,
            },
        )
        assert response.status_code == 302
        with app.app_context():
            drawn_record = db.session.get(HRDocument, drawn_document_id)
            assert drawn_record.employee_signature_method == 'drawn'
            assert drawn_record.employee_signature_image == image_data
        assert other_client.get(f'/hr-documents/{drawn_document_id}/download').status_code == 200

        response = staff_client.post(
            '/hr-documents',
            data={
                'action': 'sign',
                'document_id': str(document_id),
                'signature_method': 'typed',
                'signature_name': 'HR Staff',
                'signature_confirmation': '1',
            },
        )
        assert response.status_code == 302
        with app.app_context():
            document = db.session.get(HRDocument, document_id)
            assert document.status == 'Signed'
            assert document.employee_signature_method == 'typed'
            assert document.employee_signature_name == 'HR Staff'
            assert document.employee_signed_at is not None
            assert 'voluntarily authorize' in document.employee_signature_statement
            assert document.liability.acknowledgment_status == 'Acknowledged'
            assert liability_cutoff_deduction(staff_id) == 250
        assert staff_client.post(
            '/hr-documents',
            data={
                'action': 'sign',
                'document_id': str(document_id),
                'signature_method': 'typed',
                'signature_name': 'HR Staff',
                'signature_confirmation': '1',
            },
        ).status_code == 409
        signed_pdf = staff_client.get(f'/hr-documents/{document_id}/download')
        assert signed_pdf.status_code == 200
        assert signed_pdf.mimetype == 'application/pdf'

        wet_document = admin_client.post(
            '/hr-documents',
            data={
                'employee_id': str(other_staff_id),
                'document_type': 'Memo',
                'subject': 'Paper-signed memo',
                'signature_required': '1',
                'issue_now': 'true',
            },
        )
        assert wet_document.status_code == 302
        with app.app_context():
            wet_record = HRDocument.query.filter_by(subject='Paper-signed memo').one()
            wet_document_id = wet_record.id
        response = admin_client.post(
            '/hr-documents',
            data={
                'action': 'record_wet_signature',
                'document_id': str(wet_document_id),
                'wet_signed_copy': (BytesIO(b'%PDF-1.4\nWet-signed memo PDF'), 'signed-memo.pdf'),
            },
            content_type='multipart/form-data',
        )
        assert response.status_code == 302
        with app.app_context():
            wet_record = db.session.get(HRDocument, wet_document_id)
            assert wet_record.employee_signature_method == 'wet'
            assert wet_record.wet_signed_sha256
            assert wet_record.wet_signed_by == admin_id
        assert admin_client.get(f'/hr-documents/{wet_document_id}/wet-signed').status_code == 200
    finally:
        with app.app_context():
            db.session.rollback()
            for document in HRDocument.query.filter(
                HRDocument.employee_id.in_((staff_id, other_staff_id))
            ).all():
                db.session.delete(document)
            PayslipVerification.query.filter(
                PayslipVerification.employee_id.in_((staff_id, other_staff_id, admin_id))
            ).delete(synchronize_session=False)
            liability = db.session.get(EmployeeLiability, liability_id)
            if liability:
                db.session.delete(liability)
            for employee_id in (staff_id, other_staff_id, admin_id):
                employee = db.session.get(Employee, employee_id)
                if employee:
                    db.session.delete(employee)
            db.session.commit()


def test_hr_documents_do_not_show_drafts_to_staff_and_reject_bad_uploads():
    with app.app_context():
        admin = Employee(first_name='Draft', last_name='Admin', role='admin')
        staff = Employee(first_name='Draft', last_name='Staff', role='staff', company='Auto Expert')
        db.session.add_all([admin, staff])
        db.session.flush()
        draft = HRDocument(
            employee_id=staff.id,
            document_type='Memo',
            subject='Unissued memo',
            body='Draft only',
            status='Draft',
            signature_required=True,
        )
        db.session.add(draft)
        db.session.commit()
        admin_id, staff_id, document_id = admin.id, staff.id, draft.id
    try:
        staff_client = app.test_client()
        with app.app_context():
            log_in(staff_client, db.session.get(Employee, staff_id))
        response = staff_client.get('/hr-documents')
        assert response.status_code == 200
        assert b'Unissued memo' not in response.data

        admin_client = app.test_client()
        with app.app_context():
            log_in(admin_client, db.session.get(Employee, admin_id))
        response = admin_client.post(
            '/hr-documents',
            data={
                'employee_id': str(staff_id),
                'document_type': 'Memo',
                'subject': 'Invalid upload',
                'issue_now': 'true',
                'signature_required': '1',
                'attachment': (BytesIO(b'not a pdf'), 'not-a-pdf.pdf'),
            },
            content_type='multipart/form-data',
        )
        assert response.status_code == 302
        with app.app_context():
            assert HRDocument.query.filter_by(subject='Invalid upload').count() == 0
    finally:
        with app.app_context():
            db.session.rollback()
            db.session.delete(db.session.get(HRDocument, document_id))
            db.session.delete(db.session.get(Employee, staff_id))
            db.session.delete(db.session.get(Employee, admin_id))
            db.session.commit()


def test_hr_documents_can_be_archived_restored_and_regenerate_missing_loan_pdf(
    monkeypatch, tmp_path,
):
    monkeypatch.setitem(
        app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path / 'hr_documents')
    )
    with app.app_context():
        admin = Employee(first_name='Archive', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Archive', last_name='Staff', role='staff',
            email='archive.staff@example.com', loan_balance=23500,
        )
        db.session.add_all([admin, staff])
        db.session.flush()
        loan = Loan(
            employee_id=staff.id,
            amount=15000,
            date_needed=date.today(),
            reason='Family problem',
            status='Approved',
            balance_applied=True,
            deduction_per_cutoff=500,
        )
        db.session.add(loan)
        db.session.flush()
        document = HRDocument(
            employee_id=staff.id,
            created_by=admin.id,
            document_type='Loan Deduction Agreement',
            subject='Outstanding loan agreement',
            body='Loan Amount: PHP 15,000.00\nReason filed by employee: Family problem',
            status='Draft',
            related_reference=f'LOAN-{loan.id:06d}',
            attachment_filename='missing-agreement.pdf',
            attachment_original_name='Loan_Agreement.pdf',
        )
        db.session.add(document)
        db.session.commit()
        admin_id, staff_id, document_id = admin.id, staff.id, document.id

    email_messages = []
    monkeypatch.setattr(
        hris,
        'send_notification_email',
        lambda recipients, subject, body, attachments=None, **kwargs: (
            email_messages.append((recipients, subject, body, attachments)) or True
        ),
    )
    admin_client = app.test_client()
    staff_client = app.test_client()
    with app.app_context():
        log_in(admin_client, db.session.get(Employee, admin_id))
        log_in(staff_client, db.session.get(Employee, staff_id))
    try:
        pdf_response = admin_client.get(
            f'/hr-documents/{document_id}/attachment'
        )
        assert pdf_response.status_code == 200
        assert pdf_response.data.startswith(b'%PDF-')
        pdf_text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(pdf_response.data)).pages
        )
        assert 'New loan amount (this application): PHP 15,000.00' in pdf_text
        assert 'Current total outstanding loan balance' in pdf_text
        assert 'PHP 23,500.00' in pdf_text

        download_response = admin_client.get(
            f'/hr-documents/{document_id}/download'
        )
        assert download_response.status_code == 200
        download_text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(download_response.data)).pages
        )
        assert 'PHP 23,500.00' in download_text

        assert admin_client.post('/hr-documents', data={
            'action': 'archive', 'document_id': str(document_id),
        }).status_code == 302
        assert b'Outstanding loan agreement' not in staff_client.get(
            '/hr-documents'
        ).data
        assert staff_client.get(
            f'/hr-documents/{document_id}/download'
        ).status_code == 404
        assert staff_client.get(
            f'/hr-documents/{document_id}/attachment'
        ).status_code == 404
        assert b'Outstanding loan agreement' in admin_client.get(
            '/hr-documents'
        ).data
        with app.app_context():
            assert db.session.get(HRDocument, document_id).archived_at is not None

        assert admin_client.post('/hr-documents', data={
            'action': 'restore', 'document_id': str(document_id),
        }).status_code == 302
        assert b'Outstanding loan agreement' in admin_client.get(
            '/hr-documents'
        ).data
        with app.app_context():
            assert db.session.get(HRDocument, document_id).archived_at is None

        assert admin_client.post('/hr-documents', data={
            'action': 'issue', 'document_id': str(document_id),
        }).status_code == 302
        assert b'Outstanding loan agreement' in staff_client.get(
            '/hr-documents'
        ).data
        assert len(email_messages) == 1
        issued_pdf = email_messages[0][3][0][1]
        issued_pdf_text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(issued_pdf)).pages
        )
        assert 'PHP 23,500.00' in issued_pdf_text
        with app.app_context():
            issued_document = db.session.get(HRDocument, document_id)
            assert issued_document.status == 'Issued'
            assert 'PHP 23,500.00' in issued_document.body
            assert issued_document.attachment_filename != 'missing-agreement.pdf'

        issued_attachment = staff_client.get(
            f'/hr-documents/{document_id}/attachment'
        )
        assert issued_attachment.status_code == 200
        assert 'PHP 23,500.00' in '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(BytesIO(issued_attachment.data)).pages
        )
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter_by(id=document_id).delete()
            Loan.query.filter_by(employee_id=staff_id).delete()
            PayslipVerification.query.filter(
                PayslipVerification.employee_id.in_((staff_id, admin_id))
            ).delete(synchronize_session=False)
            for employee_id in (staff_id, admin_id):
                db.session.delete(db.session.get(Employee, employee_id))
            db.session.commit()


def test_generated_loan_draft_edit_is_preserved_in_preview_and_issue(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    messages = []
    monkeypatch.setattr(
        hris, 'send_notification_email',
        lambda recipients, subject, body, attachments=None, **kwargs: (
            messages.append(attachments) or True
        ),
    )
    with app.app_context():
        admin = Employee(first_name='Edit', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Edit', last_name='Staff', role='staff',
            email='edit.staff@example.com', loan_balance=17500,
        )
        db.session.add_all([admin, staff])
        db.session.flush()
        loan = Loan(
            employee_id=staff.id, amount=15000, date_needed=date.today(),
            reason='Test', status='Approved', balance_applied=True,
            deduction_per_cutoff=500,
        )
        db.session.add(loan)
        db.session.flush()
        reference = f'LOAN-{loan.id:06d}'
        document = HRDocument(
            employee_id=staff.id, created_by=admin.id,
            document_type='Loan Deduction Agreement',
            subject=f'Employee Loan Agreement - {reference}',
            body='EMPLOYEE LOAN AGREEMENT\nLoan Amount: PHP 15,000.00',
            status='Draft', related_reference=reference,
            attachment_filename='missing.pdf',
            attachment_original_name=f'Loan_Agreement_{reference}.pdf',
        )
        db.session.add(document)
        db.session.commit()
        admin_id, staff_id, document_id = admin.id, staff.id, document.id

    client = app.test_client()
    with app.app_context():
        log_in(client, db.session.get(Employee, admin_id))
    try:
        page = client.get('/hr-documents')
        assert b'Current total outstanding loan balance' in page.data
        preview = client.get(f'/hr-documents/{document_id}/attachment')
        assert preview.status_code == 200
        single_page = PdfReader(BytesIO(preview.data))
        assert len(single_page.pages) == 1
        assert_loan_pdf_vertical_margins(single_page)
        with client.session_transaction() as session:
            csrf = session['hr_document_csrf']
        body = (
            'EMPLOYEE LOAN AGREEMENT\n'
            'Only one regular company loan deduction applies per employee each cutoff, '
            'including additional loans. The final deduction cannot exceed the remaining balance. '
            'A cutoff may be skipped only with an approved skip request.'
        ) + '\n' + ('Additional agreement terms for review.\n' * 40)
        assert client.post('/hr-documents', data={
            'action': 'edit_draft', 'document_id': str(document_id),
            'csrf_token': csrf, 'subject': 'Edited loan agreement', 'body': body,
        }).status_code == 302
        for endpoint in ('download', 'attachment'):
            response = client.get(f'/hr-documents/{document_id}/{endpoint}')
            assert response.status_code == 200
            reader = PdfReader(BytesIO(response.data))
            assert_loan_pdf_vertical_margins(reader)
            text = '\n'.join(
                page.extract_text() or ''
                for page in reader.pages
            )
            if endpoint == 'download':
                assert 'Downloaded by:' in text
                assert 'Downloaded at:' in text
                assert 'Confidential HR document.' in text
            assert 'including additional loans.' in text.replace('\n', ' ')
            assert 'Current total outstanding loan balance' not in text
            assert 'Employee Signature / Date' in text
            assert 'Authorized Employer Signature / Date' in text
            assert 'HR / Witness Signature / Date' in text
            assert len(reader.pages) > 1
            assert 'Employee Signature / Date' in reader.pages[-1].extract_text()
            assert len(reader.pages[-1].images)
            assert all(
                stringWidth(line, 'Helvetica', 10) <= 512
                for line in text.splitlines()
                if 'deduction applies' in line or 'additional loans' in line
            )
        with monkeypatch.context() as missing_qr:
            missing_qr.setattr(hris, 'qrcode', None)
            failed_issue = client.post('/hr-documents', data={
                'action': 'issue', 'document_id': str(document_id),
            }, follow_redirects=True)
            assert b'verified loan agreement PDF could not be generated' in failed_issue.data
            with app.app_context():
                assert db.session.get(HRDocument, document_id).status == 'Draft'
            assert not messages
        assert client.post('/hr-documents', data={
            'action': 'issue', 'document_id': str(document_id),
        }).status_code == 302
        assert messages
        emailed_pdf = messages[0][0][1]
        emailed_reader = PdfReader(BytesIO(emailed_pdf))
        assert_loan_pdf_vertical_margins(emailed_reader)
        emailed = '\n'.join(
            page.extract_text() or ''
            for page in emailed_reader.pages
        )
        assert 'including additional loans.' in emailed.replace('\n', ' ')
        assert 'Status: Issued' in emailed
        assert 'Employee Signature / Date' in emailed
        assert 'Authorized Employer Signature / Date' in emailed
        assert 'HR / Witness Signature / Date' in emailed
        assert any(len(page.images) for page in emailed_reader.pages)
        assert client.get(f'/hr-documents/{document_id}/attachment').data == emailed_pdf
        with app.app_context():
            saved = db.session.get(HRDocument, document_id)
            assert saved.status == 'Issued'
            assert saved.body == body.strip()
            assert saved.draft_edited
            assert saved.attachment_sha256 == hashlib.sha256(emailed_pdf).hexdigest()
            saved.employee_signed_at = datetime.utcnow()
            db.session.commit()
            signed_reader = PdfReader(hris.hr_document_pdf(saved, require_verification=True))
            assert 'EMPLOYEE ELECTRONIC SIGNATURE RECORD' in signed_reader.pages[-1].extract_text()
            assert_loan_pdf_vertical_margins(signed_reader)
        assert client.post('/hr-documents', data={
            'action': 'edit_draft', 'document_id': str(document_id),
            'csrf_token': csrf, 'subject': 'Changed after issue', 'body': 'Changed',
        }).status_code == 409
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter_by(id=document_id).delete()
            Loan.query.filter_by(employee_id=staff_id).delete()
            PayslipVerification.query.filter(
                PayslipVerification.employee_id.in_((staff_id, admin_id))
            ).delete(synchronize_session=False)
            for employee_id in (staff_id, admin_id):
                db.session.delete(db.session.get(Employee, employee_id))
            db.session.commit()


def test_draft_with_uploaded_pdf_requires_matching_replacement(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    messages = []
    monkeypatch.setattr(
        hris, 'send_notification_email',
        lambda recipients, subject, body, attachments=None, **kwargs: (
            messages.append(attachments) or True
        ),
    )
    with app.app_context():
        admin = Employee(first_name='Upload', last_name='Admin', role='admin')
        staff = Employee(
            first_name='Upload', last_name='Staff', role='staff',
            email='upload.staff@example.com',
        )
        db.session.add_all([admin, staff])
        db.session.flush()
        filename, old_path = hris.store_hr_pdf(staff.id, b'%PDF-original')
        document = HRDocument(
            employee_id=staff.id, document_type='Loan Deduction Agreement', subject='Uploaded agreement',
            body='Original text', status='Draft', attachment_filename=filename,
            attachment_original_name='memo.pdf',
        )
        db.session.add(document)
        db.session.commit()
        admin_id, staff_id, document_id = admin.id, staff.id, document.id
    admin_client = app.test_client()
    staff_client = app.test_client()
    with app.app_context():
        log_in(admin_client, db.session.get(Employee, admin_id))
        log_in(staff_client, db.session.get(Employee, staff_id))
    try:
        admin_client.get('/hr-documents')
        with admin_client.session_transaction() as session:
            csrf = session['hr_document_csrf']
        data = {
            'action': 'edit_draft', 'document_id': str(document_id),
            'csrf_token': csrf, 'subject': 'Updated memo', 'body': 'Updated text',
        }
        assert staff_client.post('/hr-documents', data=data).status_code == 403
        response = admin_client.post('/hr-documents', data=data, follow_redirects=True)
        assert b'Replace the uploaded PDF' in response.data
        with app.app_context():
            assert db.session.get(HRDocument, document_id).body == 'Original text'
        Path(old_path).unlink()
        response = admin_client.post('/hr-documents', data={
            'action': 'issue', 'document_id': str(document_id),
        }, follow_redirects=True)
        assert b'uploaded agreement PDF is missing' in response.data
        with app.app_context():
            assert db.session.get(HRDocument, document_id).status == 'Draft'
        response = admin_client.post('/hr-documents', data={
            **data, 'attachment': (BytesIO(b'%PDF-replacement'), 'updated.pdf'),
        }, content_type='multipart/form-data')
        assert response.status_code == 302
        assert not Path(old_path).exists()
        with app.app_context():
            document = db.session.get(HRDocument, document_id)
            assert document.body == 'Updated text'
            assert document.attachment_original_name == 'updated.pdf'
        assert admin_client.get(
            f'/hr-documents/{document_id}/attachment'
        ).data == b'%PDF-replacement'
        assert admin_client.post('/hr-documents', data={
            'action': 'issue', 'document_id': str(document_id),
        }).status_code == 302
        assert messages[0][0][1] == b'%PDF-replacement'
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter_by(id=document_id).delete()
            for employee_id in (staff_id, admin_id):
                db.session.delete(db.session.get(Employee, employee_id))
            db.session.commit()


def test_archived_signed_document_permanent_deletion_requires_admin_and_confirmation(monkeypatch, tmp_path):
    monkeypatch.setitem(app.config, 'HR_DOCUMENTS_FOLDER', str(tmp_path))
    with app.app_context():
        admin = Employee(first_name='Delete', last_name='Admin', role='admin')
        staff = Employee(first_name='Delete', last_name='Staff', role='staff')
        db.session.add_all([admin, staff])
        db.session.flush()
        original, original_path = hris.store_hr_pdf(staff.id, b'%PDF-original')
        signed, signed_path = hris.store_hr_pdf(staff.id, b'%PDF-signed')
        document = HRDocument(
            employee_id=staff.id, document_type='Memo', subject='Archived signed',
            body='Test', status='Signed', attachment_filename=original,
            wet_signed_filename=signed,
        )
        db.session.add(document)
        db.session.commit()
        admin_id, staff_id, document_id = admin.id, staff.id, document.id
    admin_client = app.test_client()
    staff_client = app.test_client()
    with app.app_context():
        log_in(admin_client, db.session.get(Employee, admin_id))
        log_in(staff_client, db.session.get(Employee, staff_id))
    try:
        admin_client.get('/hr-documents')
        with admin_client.session_transaction() as session:
            csrf = session['hr_document_csrf']
        delete = {
            'action': 'delete_permanently', 'document_id': str(document_id),
            'csrf_token': csrf, 'confirm_delete': 'DELETE',
        }
        assert staff_client.post('/hr-documents', data=delete).status_code == 403
        assert admin_client.post('/hr-documents', data=delete).status_code == 409
        assert admin_client.post('/hr-documents', data={
            'action': 'archive', 'document_id': str(document_id),
        }, follow_redirects=True).get_data(as_text=True).find('Successfully archived') >= 0
        assert admin_client.post('/hr-documents', data={
            **delete, 'confirm_delete': '',
        }).status_code == 400
        assert admin_client.post('/hr-documents', data={
            **delete, 'csrf_token': 'bad',
        }).status_code == 400
        assert admin_client.post('/hr-documents', data=delete).status_code == 302
        assert not Path(original_path).exists()
        assert not Path(signed_path).exists()
        with app.app_context():
            assert db.session.get(HRDocument, document_id) is None
    finally:
        with app.app_context():
            db.session.rollback()
            HRDocument.query.filter_by(id=document_id).delete()
            AuditLog.query.filter_by(employee_id=admin_id).delete()
            for employee_id in (staff_id, admin_id):
                db.session.delete(db.session.get(Employee, employee_id))
            db.session.commit()
