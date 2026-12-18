from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from sqlalchemy.orm import validates
from utils.names import format_person_name, format_suffix_name

db = SQLAlchemy()


class CalendarReminder(db.Model):
    __tablename__ = "calendar_reminders"
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    notes = db.Column(db.Text, nullable=False, default="")
    company = db.Column(db.String(50), nullable=False)
    scheduled_at = db.Column(db.DateTime, nullable=False)
    recurrence = db.Column(db.String(20), nullable=False, default="once")
    active = db.Column(db.Boolean, nullable=False, default=True)
    revision = db.Column(db.Integer, nullable=False, default=1)
    created_by = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class CalendarReminderDelivery(db.Model):
    __tablename__ = "calendar_reminder_deliveries"
    __table_args__ = (
        db.UniqueConstraint("reminder_id", "occurrence_at", "stage", "employee_id",
                            name="uq_reminder_occurrence_recipient_stage"),
    )
    id = db.Column(db.Integer, primary_key=True)
    reminder_id = db.Column(db.Integer, db.ForeignKey("calendar_reminders.id"), nullable=False)
    occurrence_at = db.Column(db.DateTime, nullable=False)
    stage = db.Column(db.String(20), nullable=False)
    employee_id = db.Column(db.Integer, nullable=False)
    revision = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False)
    detail = db.Column(db.String(255), nullable=False, default="")
    attempted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)


class GovContributionSetting(db.Model):
    """One effective-dated version of SSS, PhilHealth and Pag-IBIG rules."""
    __tablename__ = "gov_contribution_settings"
    id = db.Column(db.Integer, primary_key=True)
    effective_month = db.Column(db.Date, nullable=False, unique=True)
    philhealth_rate = db.Column(db.Float, nullable=False)
    philhealth_floor = db.Column(db.Float, nullable=False)
    philhealth_ceiling = db.Column(db.Float, nullable=False)
    default_workweek = db.Column(db.Integer, nullable=False, default=5)
    pagibig_low_threshold = db.Column(db.Float, nullable=False)
    pagibig_employee_rate_low = db.Column(db.Float, nullable=False)
    pagibig_employee_rate_high = db.Column(db.Float, nullable=False)
    pagibig_employer_rate = db.Column(db.Float, nullable=False)
    pagibig_max_fund_salary = db.Column(db.Float, nullable=False)
    source_reference = db.Column(db.String(255), nullable=False, default="")
    created_by = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    sss_brackets = db.relationship(
        "SSSContributionBracket", backref="setting", cascade="all, delete-orphan",
        order_by="SSSContributionBracket.salary_from",
    )


class SSSContributionBracket(db.Model):
    __tablename__ = "sss_contribution_table"
    id = db.Column(db.Integer, primary_key=True)
    setting_id = db.Column(db.Integer, db.ForeignKey("gov_contribution_settings.id"), nullable=False, index=True)
    salary_from = db.Column(db.Float, nullable=False)
    salary_to = db.Column(db.Float, nullable=True)
    msc = db.Column(db.Float, nullable=False)
    employee_share = db.Column(db.Float, nullable=False)
    employer_share = db.Column(db.Float, nullable=False)
    ec = db.Column(db.Float, nullable=False)


class GovContributionAudit(db.Model):
    __tablename__ = "gov_contribution_audit"
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, nullable=True)
    actor_name = db.Column(db.String(120), nullable=False, default="")
    action = db.Column(db.String(80), nullable=False)
    entity_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.Text, nullable=False, default="{}")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


# ------------------ EMPLOYEE ------------------
class Employee(db.Model, UserMixin):
    __tablename__ = "employees"   # ✅ important para tugma sa foreign keys

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(50))
    middle_name = db.Column(db.String(50))
    last_name = db.Column(db.String(50))
    suffix_name = db.Column(db.String(20))
    registration_name_key = db.Column(db.String(240), nullable=True)
    dob = db.Column(db.Date, nullable=True)
    role = db.Column(db.String(20))          # Staff/Admin/Employee
    is_archived = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("FALSE"))
    archived_at = db.Column(db.DateTime, nullable=True)
    registration_pending = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("FALSE"))
    job_description = db.Column(db.String(150), nullable=True)
    job_duties_draft = db.Column(db.Text, nullable=True)
    job_duties_draft_title = db.Column(db.String(150), nullable=True)
    job_duties_published = db.Column(db.Text, nullable=True)
    job_duties_published_title = db.Column(db.String(150), nullable=True)
    company = db.Column(db.String(50))       # Trece-Uno / Auto Expert
    email = db.Column(db.String(100))        # not unique
    contact_no = db.Column(db.String(20))
    password = db.Column(db.String(200))
    profile_pic = db.Column(db.String(200))
    registered_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=True)
    address = db.Column(db.String(200))
    date_started = db.Column(db.Date)
    employment_status = db.Column(db.String(30), nullable=True)
    probation_end_date = db.Column(db.Date, nullable=True)
    regularization_date = db.Column(db.Date, nullable=True)
    payroll_attendance_exempt = db.Column(db.Boolean, nullable=False, default=False)
    manual_monthly_sss = db.Column(db.Float, nullable=False, default=0.0)
    manual_monthly_philhealth = db.Column(db.Float, nullable=False, default=0.0)
    manual_monthly_pagibig = db.Column(db.Float, nullable=False, default=0.0)
    manual_contribution_cutoff_start = db.Column(db.Date, nullable=True)
    contribution_workweek = db.Column(db.Integer, nullable=True)
    tax_status = db.Column(db.String(30), nullable=True)
    gender = db.Column(db.String(20), nullable=True)
    civil_status = db.Column(db.String(30), nullable=True)
    immediate_supervisor = db.Column(db.String(120), nullable=True)
    work_location = db.Column(db.String(100), nullable=True)
    sss = db.Column(db.String(50))
    philhealth = db.Column(db.String(50))
    tin = db.Column(db.String(50))
    pagibig = db.Column(db.String(50))
    bank_name = db.Column(db.String(100), nullable=True)
    bank_account_name = db.Column(db.String(150), nullable=True)
    bank_account_number = db.Column(db.String(100), nullable=True)
    biometric_id = db.Column(db.String(50), nullable=True, unique=True)
    emergency_person = db.Column(db.String(100))
    emergency_contact = db.Column(db.String(100))
    emergency_address = db.Column(db.String(200))
    resume_summary = db.Column(db.Text, nullable=True)
    resume_education = db.Column(db.Text, nullable=True)
    resume_experience = db.Column(db.Text, nullable=True)
    resume_skills = db.Column(db.Text, nullable=True)
    resume_references = db.Column(db.Text, nullable=True)
    sil_credits = db.Column(db.Integer, default=5)
    sil_eligible = db.Column(db.Boolean, nullable=False, default=True)
    merit_points = db.Column(db.Integer, default=0)
    demerit_points = db.Column(db.Integer, default=0)

    # Payroll-related fields
    daily_rate = db.Column(db.Float, default=695.0)
    allowance = db.Column(db.Float, default=0.0)
    rice_allowance_per_day = db.Column(db.Float, default=95.0)
    rice_allowance_is_de_minimis = db.Column(db.Boolean, nullable=False, default=True)
    rice_allowance_ceiling = db.Column(db.Float, default=2500.0)
    de_minimis_split_start = db.Column(db.Date, nullable=True)
    laundry_allowance = db.Column(db.Float, default=0.0)
    medical_allowance = db.Column(db.Float, default=0.0)
    uniform_allowance = db.Column(db.Float, default=0.0)
    christmas_gift_allowance = db.Column(db.Float, default=0.0)
    meal_allowance = db.Column(db.Float, default=0.0)
    incentives = db.Column(db.Float, default=0.0)
    loan_balance = db.Column(db.Float, default=0.0)
    loan_deduction_per_cutoff = db.Column(db.Float, nullable=False, default=500.0, server_default="500")
    sl_credits = db.Column(db.Integer, default=5)
    payroll_preparation_access = db.Column(db.Boolean, nullable=False, default=False)
    admin_payroll_access = db.Column(db.Boolean, nullable=False, default=False)
    hide_from_payroll_summary_pdf = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.text("FALSE")
    )

    # Relationships
    attendances = db.relationship("Attendance", back_populates="employee", lazy=True)
    leave_requests = db.relationship("LeaveRequest", backref="employee", lazy=True)
    loans = db.relationship("Loan", backref="employee", lazy=True)
    payrolls = db.relationship("Payroll", backref="employee", lazy=True)
    redemptions = db.relationship("RedemptionHistory", backref="employee", lazy=True)
    liabilities = db.relationship(
        "EmployeeLiability",
        foreign_keys="EmployeeLiability.employee_id",
        backref="employee",
        lazy=True,
    )
    
    # Password helpers
    def set_password(self, raw_password):
        self.password = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password, raw_password)

    @validates("first_name", "middle_name", "last_name", "suffix_name")
    def normalize_name(self, key, value):
        formatter = format_suffix_name if key == "suffix_name" else format_person_name
        return formatter(value) or None

    def full_name(self):
        name_parts = [
            format_person_name(self.first_name),
            format_person_name(self.middle_name),
            format_person_name(self.last_name),
            format_suffix_name(self.suffix_name),
        ]
        return " ".join(part for part in name_parts if part)


class MedicalAssistanceRequest(db.Model):
    __tablename__ = "medical_assistance_requests"
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False, index=True)
    category = db.Column(db.String(20), nullable=False)
    requested_amount = db.Column(db.Numeric(12, 2), nullable=False)
    approved_amount = db.Column(db.Numeric(12, 2), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="Pending")
    approval_year = db.Column(db.Integer, nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    decision_note = db.Column(db.String(300), nullable=True)
    employee = db.relationship("Employee", foreign_keys=[employee_id])
    documents = db.relationship(
        "MedicalAssistanceDocument", backref="application", cascade="all, delete-orphan",
        order_by="MedicalAssistanceDocument.id",
    )


class MedicalAssistanceDocument(db.Model):
    __tablename__ = "medical_assistance_documents"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("medical_assistance_requests.id"), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    content_type = db.Column(db.String(30), nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    content = db.deferred(db.Column(db.LargeBinary, nullable=False))


class JobDescriptionOption(db.Model):
    __tablename__ = "job_description_options"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False, unique=True)


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    token = db.Column(db.String(100), unique=True, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, default=False, nullable=False)

    employee = db.relationship("Employee", backref="reset_tokens")


class AttendanceAdminEdit(db.Model):
    __tablename__ = "attendance_admin_edits"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    attendance_date = db.Column(db.Date, nullable=False)
    performed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    attendance_id = db.Column(db.Integer, nullable=False)
    original_row = db.Column(db.Text, nullable=True)
    corrected_row = db.Column(db.Text, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, nullable=True)
    employee_name = db.Column(db.String(120), nullable=False)
    company = db.Column(db.String(50), nullable=True)
    action = db.Column(db.String(120), nullable=False)
    path = db.Column(db.String(255), nullable=True)
    ip_address = db.Column(db.String(64), nullable=True)
    status_code = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

# ------------------ ATTENDANCE ------------------
class Attendance(db.Model):
    __tablename__ = "attendances"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    clock_in = db.Column(db.DateTime, nullable=True)
    clock_out = db.Column(db.DateTime, nullable=True)
    status = db.Column(db.String(20), nullable=False)
    hours = db.Column(db.Float, nullable=True)
    company = db.Column(db.String(50), nullable=True)

    overtime_hours = db.Column(db.Float, default=0.0)
    is_weekday_ot = db.Column(db.Boolean, default=False)
    is_restday_ot = db.Column(db.Boolean, default=False)
    is_holiday_ot = db.Column(db.Boolean, default=False)
    ot_status = db.Column(db.String(20), default="Pending")
    nov30_work_approved = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.text("FALSE")
    )
    nov30_work_approved_by = db.Column(db.Integer, nullable=True)
    nov30_work_approved_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship("Employee", back_populates="attendances")

    def __repr__(self):
        return f"<Attendance {self.date} - {self.status}>"


class DailyRateHistory(db.Model):
    __tablename__ = "daily_rate_history"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False, index=True)
    daily_rate = db.Column(db.Float, nullable=False)
    effective_date = db.Column(db.Date, nullable=False)
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class AttendanceReconciliation(db.Model):
    __tablename__ = "attendance_reconciliations"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    attendance_date = db.Column(db.Date, nullable=False)
    performed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    retained_attendance_id = db.Column(db.Integer, nullable=False)
    original_rows = db.Column(db.Text, nullable=False)
    corrected_row = db.Column(db.Text, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    backup_audit_id = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class AttendanceCorrection(db.Model):
    __tablename__ = "attendance_corrections"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    attendance_id = db.Column(db.Integer, db.ForeignKey("attendances.id"), nullable=True)
    correction_date = db.Column(db.Date, nullable=False)
    requested_clock_in = db.Column(db.DateTime, nullable=True)
    requested_clock_out = db.Column(db.DateTime, nullable=True)
    reason = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Pending")
    admin_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    employee = db.relationship("Employee", foreign_keys=[employee_id], backref="attendance_corrections")
    attendance = db.relationship("Attendance", backref="corrections")
    reviewer = db.relationship("Employee", foreign_keys=[reviewed_by])


class AttendanceSyncEvent(db.Model):
    __tablename__ = "attendance_sync_events"

    id = db.Column(db.String(36), primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    kind = db.Column(db.String(20), nullable=False)
    payload_hash = db.Column(db.String(64), nullable=False)
    response_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class AttendanceRuleSettings(db.Model):
    __tablename__ = "attendance_rule_settings"

    id = db.Column(db.Integer, primary_key=True)
    block_from_date = db.Column(db.Date, nullable=False)


class OTApplication(db.Model):
    __tablename__ = "ot_applications"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    ot_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Pending")
    decision_note = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    decided_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship("Employee", backref="ot_applications")

# ------------------ HOLIDAY ------------------
class Holiday(db.Model):
    __tablename__ = "holidays"

    id = db.Column(db.Integer, primary_key=True)
    date = db.Column(db.Date, unique=True, nullable=False)
    description = db.Column(db.String(100), nullable=False)
    holiday_type = db.Column(db.String(40), nullable=False, default="Special Non-Working Holiday")

# ------------------ LEAVE ------------------
class LeaveRequest(db.Model):
    __tablename__ = "leave_requests"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    leave_type = db.Column(db.String(50), nullable=False)
    days = db.Column(db.Integer, nullable=False, default=1)
    reason = db.Column(db.String(200))
    status = db.Column(db.String(20), default="Pending")
    approver = db.Column(db.String(100))
    decision_date = db.Column(db.DateTime)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    request_date = db.Column(db.DateTime, default=datetime.utcnow)
    date_filed = db.Column(db.DateTime, default=datetime.utcnow)
    is_paid = db.Column(db.Boolean, default=True)
    
class LeaveHistory(db.Model):
    __tablename__ = "leave_history"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    cutoff_start = db.Column(db.Date, nullable=False)
    cutoff_end = db.Column(db.Date, nullable=False)
    approved_count = db.Column(db.Integer, default=0)
    total_requests = db.Column(db.Integer, default=0)
    rejected_count = db.Column(db.Integer, default=0)

# ------------------ LOAN ------------------
class Loan(db.Model):
    __tablename__ = "loans"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    date_needed = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    status = db.Column(db.String(20), default="Pending")
    remarks = db.Column(db.String(200))
    approver = db.Column(db.String(100))
    decision_date = db.Column(db.DateTime)
    date_filed = db.Column(db.DateTime, default=datetime.utcnow)
    loan_type = db.Column(db.String(30), nullable=False, default="Employee Loan")
    balance_applied = db.Column(db.Boolean, nullable=False, default=False)
    deduction_per_cutoff = db.Column(db.Float, nullable=False, default=500.0, server_default="500")


class LoanDeductionSkipRequest(db.Model):
    __tablename__ = "loan_deduction_skip_requests"
    __table_args__ = (
        db.Index(
            "ix_loan_deduction_skip_employee_cutoff",
            "employee_id",
            "cutoff_start",
            "status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    cutoff_start = db.Column(db.Date, nullable=False)
    cutoff_end = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Pending")
    decision_note = db.Column(db.String(500), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship(
        "Employee", foreign_keys=[employee_id], backref="loan_deduction_skip_requests",
    )
    reviewer = db.relationship("Employee", foreign_keys=[reviewed_by])


class LoanCheck(db.Model):
    """Loan balance/deduction submitted by the shared-task staff for Admin comparison."""
    __tablename__ = "loan_checks"
    __table_args__ = (
        db.UniqueConstraint("employee_id", "cutoff_start", name="uq_loan_check_employee_cutoff"),
    )

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    cutoff_start = db.Column(db.Date, nullable=False)
    balance = db.Column(db.Float, nullable=False)
    deduction = db.Column(db.Float, nullable=False)
    submitted_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    submitter = db.relationship("Employee", foreign_keys=[submitted_by])


class LoanHistory(db.Model):
    __tablename__ = "loan_history"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    cutoff_start = db.Column(db.Date, nullable=False)
    cutoff_end = db.Column(db.Date, nullable=False)
    total_amount = db.Column(db.Float, default=0)
    deductions_applied = db.Column(db.Float, default=0)


class PayslipVerification(db.Model):
    __tablename__ = "payslip_verifications"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    payroll_id = db.Column(db.Integer, db.ForeignKey("payrolls.id"), nullable=True)
    document_type = db.Column(db.String(40), nullable=False, default="payslip")
    document_id = db.Column(db.String(32), unique=True, nullable=False, index=True)
    document_label = db.Column(db.String(120), nullable=True)
    net_pay = db.Column(db.Float, default=0.0, nullable=False)
    cutoff_start = db.Column(db.Date, nullable=True)
    cutoff_end = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    verification_hash = db.Column(db.String(128), nullable=False)
    superseded_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship("Employee", backref="payslip_verifications")
    payroll = db.relationship("Payroll", backref="verification_records")

# ------------------ EVALUATION ------------------
class Evaluation(db.Model):
    __tablename__ = "evaluations"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    evaluator_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    rating = db.Column(db.Integer, nullable=True)
    remarks = db.Column(db.String(255))
    date = db.Column(db.DateTime, default=datetime.utcnow)
    category = db.Column(db.String(50), default="core")  # halimbawa: core, attitude, etc.
    approval_status = db.Column(db.String(20), nullable=False, default="Pending")
    points_applied = db.Column(db.Boolean, nullable=False, default=False)
    employee = db.relationship(
        "Employee",
        foreign_keys=[employee_id],
        backref=db.backref("evaluations", lazy=True),
    )
    evaluator = db.relationship(
        "Employee",
        foreign_keys=[evaluator_id],
        backref=db.backref("evaluations_given", lazy=True),
    )

    @property
    def score(self):
        return self.rating

    @score.setter
    def score(self, value):
        self.rating = value


class EvaluationQuestion(db.Model):
    __tablename__ = "evaluation_questions"

    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(255), nullable=False)
    category = db.Column(db.String(50), nullable=False, default="core")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

        

# ------------------ QUIZ ------------------
class Quiz(db.Model):
    __tablename__ = "quizzes"
    id = db.Column(db.Integer, primary_key=True)
    question = db.Column(db.String(300), nullable=False)
    choice_a = db.Column(db.String(100), nullable=False)
    choice_b = db.Column(db.String(100), nullable=False)
    choice_c = db.Column(db.String(100))
    choice_d = db.Column(db.String(100))
    correct_answer = db.Column(db.String(1), nullable=False)
    points = db.Column(db.Integer, default=1)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    category = db.Column(db.String(100))

class QuizResult(db.Model):
    __tablename__ = "quiz_results"
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quizzes.id"), nullable=True)
    score = db.Column(db.Integer, nullable=False)
    total_points = db.Column(db.Integer, nullable=False)
    date_taken = db.Column(db.DateTime, default=datetime.utcnow)
    employee = db.relationship("Employee", backref="quiz_results")
    quiz = db.relationship("Quiz", backref="results")
    is_official = db.Column(db.Boolean, default=True)

# ------------------ BULLETIN ------------------
class Bulletin(db.Model):
    __tablename__ = "bulletins"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    content = db.Column(db.Text, nullable=False)
    author = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ------------------ PAYROLL ------------------
class Payroll(db.Model):
    __tablename__ = "payrolls"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    cutoff_start = db.Column(db.Date, nullable=False)
    cutoff_end = db.Column(db.Date, nullable=False)
    gross_income = db.Column(db.Float, default=0.0)
    total_deductions = db.Column(db.Float, default=0.0)
    net_pay = db.Column(db.Float, default=0.0)
    sss = db.Column(db.Float, default=0.0)
    philhealth = db.Column(db.Float, default=0.0)
    pagibig = db.Column(db.Float, default=0.0)
    contribution_salary_base = db.Column(db.Float, nullable=True)
    employer_sss = db.Column(db.Float, nullable=True)
    employer_sss_ec = db.Column(db.Float, nullable=True)
    employer_philhealth = db.Column(db.Float, nullable=True)
    employer_pagibig = db.Column(db.Float, nullable=True)
    sss_override = db.Column(db.Float, nullable=True)
    philhealth_override = db.Column(db.Float, nullable=True)
    pagibig_override = db.Column(db.Float, nullable=True)
    withholding_tax = db.Column(db.Float, default=0.0)
    withholding_tax_override = db.Column(db.Float, nullable=True)
    loan = db.Column(db.Float, default=0.0)
    loan_deduction_override = db.Column(db.Float, nullable=True)
    sss_loan = db.Column(db.Float, default=0.0)
    pagibig_loan = db.Column(db.Float, default=0.0)
    cash_advance = db.Column(db.Float, default=0.0)
    liability_deduction = db.Column(db.Float, default=0.0)
    liability_deduction_override = db.Column(db.Float, nullable=True)
    other_deductions = db.Column(db.Float, nullable=False, default=0.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_paid = db.Column(db.Boolean, default=False)
    loan_deduction_applied = db.Column(db.Boolean, nullable=False, default=False)
    liability_deduction_applied = db.Column(db.Boolean, nullable=False, default=False)
    confirmation_status = db.Column(db.String(30), nullable=True)
    confirmation_note = db.Column(db.Text, nullable=True)
    confirmed_at = db.Column(db.DateTime, nullable=True)
    payslip_snapshot = db.Column(db.Text, nullable=True)


class ThirteenthMonthCommitment(db.Model):
    __tablename__ = "thirteenth_month_commitments"
    __table_args__ = (db.UniqueConstraint("employee_id", "year"),)

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    guaranteed_amount = db.Column(db.Numeric(12, 2), nullable=False)
    earned_basic_at_approval = db.Column(db.Numeric(12, 2), nullable=False)
    projected_days = db.Column(db.Integer, nullable=False)
    projected_daily_rate = db.Column(db.Numeric(12, 2), nullable=False)
    as_of = db.Column(db.Date, nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    approved_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthCommitmentRevision(db.Model):
    __tablename__ = "thirteenth_month_commitment_revisions"

    id = db.Column(db.Integer, primary_key=True)
    commitment_id = db.Column(db.Integer, db.ForeignKey("thirteenth_month_commitments.id"), nullable=False)
    previous_values = db.Column(db.Text, nullable=False)
    new_amount = db.Column(db.Numeric(12, 2), nullable=False)
    review_warnings = db.Column(db.Text, nullable=False)
    document_id = db.Column(db.String(32), nullable=False)
    approved_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    approved_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthPayment(db.Model):
    __tablename__ = "thirteenth_month_payments"
    __table_args__ = (db.UniqueConstraint("employee_id", "year"),)

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    commitment_id = db.Column(db.Integer, db.ForeignKey("thirteenth_month_commitments.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    thirteenth_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    sil_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    bonus_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0, server_default="0")
    paid_date = db.Column(db.Date, nullable=False)
    source_reference = db.Column(db.String(200), nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    employee = db.relationship("Employee", foreign_keys=[employee_id])


class ThirteenthMonthPaymentRevision(db.Model):
    __tablename__ = "thirteenth_month_payment_revisions"

    id = db.Column(db.Integer, primary_key=True)
    payment_id = db.Column(db.Integer, db.ForeignKey("thirteenth_month_payments.id"), nullable=False)
    previous_values = db.Column(db.Text, nullable=False)
    corrected_values = db.Column(db.Text, nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    corrected_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    corrected_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthHistoricalBasis(db.Model):
    __tablename__ = "thirteenth_month_historical_basis"
    __table_args__ = (db.UniqueConstraint("employee_id", "year"),)

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    source_type = db.Column(db.String(24), nullable=False, default="pre_hris", server_default="pre_hris")
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    basic_pay = db.Column(db.Numeric(12, 2), nullable=False)
    recorded_days = db.Column(db.Numeric(6, 2), nullable=False)
    source_reference = db.Column(db.String(200), nullable=False)
    review_note = db.Column(db.String(300), nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthHistoricalRevision(db.Model):
    __tablename__ = "thirteenth_month_historical_revisions"

    id = db.Column(db.Integer, primary_key=True)
    basis_id = db.Column(db.Integer, db.ForeignKey("thirteenth_month_historical_basis.id"), nullable=False)
    previous_values = db.Column(db.Text, nullable=False)
    corrected_values = db.Column(db.Text, nullable=False)
    reason = db.Column(db.String(300), nullable=False)
    corrected_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    corrected_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthProvisionalTarget(db.Model):
    __tablename__ = "thirteenth_month_provisional_targets"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    target_amount = db.Column(db.Numeric(12, 2), nullable=False)
    is_pending = db.Column(db.Boolean, nullable=False, default=True)
    note = db.Column(db.String(300), nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthSILProposal(db.Model):
    __tablename__ = "thirteenth_month_sil_proposals"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    days = db.Column(db.Numeric(6, 2), nullable=False)
    daily_rate = db.Column(db.Numeric(12, 2), nullable=False)
    kind = db.Column(db.String(24), nullable=False, default="cash_conversion")
    note = db.Column(db.String(300), nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class ThirteenthMonthChristmasBonus(db.Model):
    __tablename__ = "thirteenth_month_christmas_bonuses"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    recorded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class EmployeeLiability(db.Model):
    __tablename__ = "employee_liabilities"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    category = db.Column(db.String(80), nullable=False, default="Uncollected Company Receivable")
    description = db.Column(db.Text, nullable=False)
    customer_name = db.Column(db.String(150), nullable=True)
    agreement_date = db.Column(db.Date, nullable=True)
    total_amount = db.Column(db.Float, nullable=False, default=0.0)
    deduction_per_cutoff = db.Column(db.Float, nullable=False, default=0.0)
    amount_deducted = db.Column(db.Float, nullable=False, default=0.0)
    amount_recovered = db.Column(db.Float, nullable=False, default=0.0)
    amount_refunded = db.Column(db.Float, nullable=False, default=0.0)
    status = db.Column(db.String(30), nullable=False, default="Active")
    acknowledgment_status = db.Column(db.String(30), nullable=False, default="Acknowledged")
    reference = db.Column(db.String(120), nullable=True)
    remarks = db.Column(db.Text, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    creator = db.relationship("Employee", foreign_keys=[created_by])

    @property
    def remaining_balance(self):
        if self.balance_is_open:
            return 0.0
        return max(float(self.total_amount or 0) - float(self.amount_deducted or 0) - float(self.amount_recovered or 0), 0.0)

    @property
    def balance_is_open(self):
        return self.status == 'Open' or float(self.total_amount or 0) <= 0

    @property
    def refundable_balance(self):
        return max(min(float(self.amount_deducted or 0), float(self.amount_recovered or 0)) - float(self.amount_refunded or 0), 0.0)


class EmployerTaxProfile(db.Model):
    __tablename__ = "employer_tax_profiles"

    id = db.Column(db.Integer, primary_key=True)
    company = db.Column(db.String(50), nullable=False, unique=True)
    legal_employer_entity = db.Column(db.String(150), nullable=True)
    registered_company_name = db.Column(db.String(150), nullable=True)
    employer_tin = db.Column(db.String(50), nullable=True)
    registered_business_address = db.Column(db.String(255), nullable=True)
    authorized_signatory_name = db.Column(db.String(150), nullable=True)
    authorized_signatory_position = db.Column(db.String(100), nullable=True)
    tax_year = db.Column(db.Integer, nullable=True)

# ------------------ MERIT / DEMERIT ------------------
class MeritDemerit(db.Model):
    __tablename__ = 'merit_demerit'
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'))
    date = db.Column(db.Date, default=datetime.utcnow)
    merit_points = db.Column(db.Integer, default=0)
    demerit_points = db.Column(db.Integer, default=0)
    source = db.Column(db.String(50), nullable=True)
    reference = db.Column(db.String(255), nullable=True)

    employee = db.relationship("Employee", backref="merit_demerit_records")


class RedemptionHistory(db.Model):
    __tablename__ = 'redemption_history'
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employees.id'))
    points_redeemed = db.Column(db.Integer, nullable=False)
    cash_value = db.Column(db.Float, nullable=False)
    date_redeemed = db.Column(db.DateTime, default=datetime.utcnow)


class IncidentReport(db.Model):
    __tablename__ = "incident_reports"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    reported_employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    category = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=False)
    signature = db.Column(db.Text, nullable=False)
    staff_signature = db.Column(db.Text, nullable=True)
    admin_signature = db.Column(db.Text, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    employee = db.relationship(
        "Employee",
        foreign_keys=[employee_id],
        backref="incident_reports"
    )
    reported_employee = db.relationship(
        "Employee",
        foreign_keys=[reported_employee_id],
        backref="incidents_reported_against"
    )
    reviewer = db.relationship("Employee", foreign_keys=[reviewed_by])


class EmployeeDocument(db.Model):
    __tablename__ = "employee_documents"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    phase = db.Column(db.String(30), nullable=False)
    document_type = db.Column(db.String(120), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False)
    retention_years = db.Column(db.Integer, nullable=True)
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    employee = db.relationship("Employee", backref="employee_documents")


class HRDocument(db.Model):
    __tablename__ = "hr_documents"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    document_type = db.Column(db.String(60), nullable=False)
    subject = db.Column(db.String(180), nullable=False)
    body = db.Column(db.Text, nullable=False)
    response_due_date = db.Column(db.Date, nullable=True)
    effective_date = db.Column(db.Date, nullable=True)
    related_reference = db.Column(db.String(120), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="Draft")
    draft_edited = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    employee_response = db.Column(db.Text, nullable=True)
    acknowledged_at = db.Column(db.DateTime, nullable=True)
    archived_at = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    issued_at = db.Column(db.DateTime, nullable=True)
    document_id = db.Column(db.String(32), nullable=True)
    attachment_filename = db.Column(db.String(255), nullable=True)
    attachment_original_name = db.Column(db.String(255), nullable=True)
    attachment_sha256 = db.Column(db.String(64), nullable=True)
    signature_required = db.Column(db.Boolean, nullable=False, default=True)
    employee_signature_name = db.Column(db.String(150), nullable=True)
    employee_signature_image = db.Column(db.Text, nullable=True)
    employee_signature_method = db.Column(db.String(20), nullable=True)
    employee_signature_statement = db.Column(db.Text, nullable=True)
    employee_signed_at = db.Column(db.DateTime, nullable=True)
    employee_signature_ip = db.Column(db.String(64), nullable=True)
    employee_signature_user_agent = db.Column(db.String(255), nullable=True)
    liability_id = db.Column(db.Integer, db.ForeignKey("employee_liabilities.id"), nullable=True)
    wet_signed_filename = db.Column(db.String(255), nullable=True)
    wet_signed_original_name = db.Column(db.String(255), nullable=True)
    wet_signed_sha256 = db.Column(db.String(64), nullable=True)
    wet_signed_at = db.Column(db.DateTime, nullable=True)
    wet_signed_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)

    employee = db.relationship("Employee", foreign_keys=[employee_id], backref="hr_documents")
    creator = db.relationship("Employee", foreign_keys=[created_by])
    liability = db.relationship("EmployeeLiability")
    wet_signer = db.relationship("Employee", foreign_keys=[wet_signed_by])


class HRTemplate(db.Model):
    __tablename__ = "hr_templates"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(180), nullable=False)
    category = db.Column(db.String(80), nullable=False)
    description = db.Column(db.Text, nullable=True)
    source_filename = db.Column(db.String(255), nullable=True)
    stored_filename = db.Column(db.String(255), nullable=True)
    original_filename = db.Column(db.String(255), nullable=True)
    online_url = db.Column(db.String(2048), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class StaffConcern(db.Model):
    __tablename__ = "staff_concerns"

    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    concern_type = db.Column(db.String(40), nullable=False, default="Clarification")
    subject = db.Column(db.String(180), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="Open")
    admin_response = db.Column(db.Text, nullable=True)
    responded_by = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    responded_at = db.Column(db.DateTime, nullable=True)

    employee = db.relationship("Employee", foreign_keys=[employee_id], backref="staff_concerns")
    responder = db.relationship("Employee", foreign_keys=[responded_by])


class StaffMessage(db.Model):
    __tablename__ = "staff_messages"
    __table_args__ = (
        db.Index("ix_staff_messages_recipient_created", "recipient_id", "created_at"),
        db.Index("ix_staff_messages_sender_created", "sender_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    recipient_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    message_type = db.Column(db.String(20), nullable=False, default="direct")
    subject = db.Column(db.String(180), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    read_at = db.Column(db.DateTime, nullable=True)

    sender = db.relationship("Employee", foreign_keys=[sender_id])
    recipient = db.relationship("Employee", foreign_keys=[recipient_id])
