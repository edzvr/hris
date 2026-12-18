import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


def test_superseded_verification_migration_is_idempotent_and_preserves_records():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'ef0a1b2c3d4e_supersede_payroll_verifications.py'
    )
    spec = importlib.util.spec_from_file_location('verification_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql(
            'CREATE TABLE payslip_verifications (id INTEGER PRIMARY KEY, document_id VARCHAR(32))'
        )
        connection.exec_driver_sql(
            "INSERT INTO payslip_verifications (id, document_id) VALUES (1, 'PAY-OLD')"
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'superseded_at' in {
            column['name']
            for column in sa.inspect(connection).get_columns('payslip_verifications')
        }
        row = connection.exec_driver_sql(
            'SELECT document_id, superseded_at FROM payslip_verifications WHERE id = 1'
        ).one()
        assert tuple(row) == ('PAY-OLD', None)


def test_allowance_split_migration_is_idempotent_and_defaults_off():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f1b2c3d4e5f6_add_de_minimis_split_start.py'
    )
    spec = importlib.util.spec_from_file_location('allowance_split_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('INSERT INTO employees (id) VALUES (1)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert connection.exec_driver_sql(
            'SELECT de_minimis_split_start FROM employees WHERE id = 1'
        ).scalar_one() is None


def test_thirteenth_month_commitment_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f2b3c4d5e6f7_add_thirteenth_month_commitments.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_commitment_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        inspector = sa.inspect(connection)
        assert 'thirteenth_month_commitments' in inspector.get_table_names()
        assert {'employee_id', 'year'} == set(
            inspector.get_unique_constraints('thirteenth_month_commitments')[0]['column_names']
        )


def test_thirteenth_month_historical_basis_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f3c4d5e6f7a8_add_thirteenth_month_historical_basis.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_historical_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        inspector = sa.inspect(connection)
        assert 'thirteenth_month_historical_basis' in inspector.get_table_names()
        assert {'employee_id', 'year'} == set(
            inspector.get_unique_constraints('thirteenth_month_historical_basis')[0]['column_names']
        )


def test_thirteenth_month_historical_revision_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f4d5e6f7a8b9_add_thirteenth_historical_revisions.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_revision_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE thirteenth_month_historical_basis (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_historical_revisions' in sa.inspect(connection).get_table_names()


def test_thirteenth_month_provisional_target_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f5d6e7f8a9b0_add_thirteenth_provisional_targets.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_target_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_provisional_targets' in sa.inspect(connection).get_table_names()


def test_thirteenth_month_sil_proposal_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f6e7f8a9b0c1_add_thirteenth_sil_proposals.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_sil_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_sil_proposals' in sa.inspect(connection).get_table_names()


def test_sil_proposal_kind_migration_preserves_existing_conversion():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f7a8b9c0d1e2_add_sil_proposal_kind.py'
    )
    spec = importlib.util.spec_from_file_location('sil_proposal_kind_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE thirteenth_month_sil_proposals (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('INSERT INTO thirteenth_month_sil_proposals (id) VALUES (1)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert connection.exec_driver_sql(
            'SELECT kind FROM thirteenth_month_sil_proposals WHERE id = 1'
        ).scalar_one() == 'cash_conversion'


def test_christmas_bonus_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f8a9b0c1d2e3_add_christmas_bonus_proposals.py'
    )
    spec = importlib.util.spec_from_file_location('christmas_bonus_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_christmas_bonuses' in sa.inspect(connection).get_table_names()


def test_historical_source_type_migration_preserves_existing_pre_hris_records():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'f9a0b1c2d3e4_add_historical_source_type.py'
    )
    spec = importlib.util.spec_from_file_location('historical_source_type_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE thirteenth_month_historical_basis (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('INSERT INTO thirteenth_month_historical_basis (id) VALUES (1)')
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert connection.exec_driver_sql(
            'SELECT source_type FROM thirteenth_month_historical_basis WHERE id = 1'
        ).scalar_one() == 'pre_hris'


def test_commitment_revision_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'a0b1c2d3e4f5_commitment_revisions.py'
    )
    spec = importlib.util.spec_from_file_location('commitment_revisions_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_commitment_revisions' in sa.inspect(connection).get_table_names()


def test_thirteenth_month_payment_migration_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'b1c2d3e4f5a6_thirteenth_month_payments.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_month_payment_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        assert 'thirteenth_month_payments' in sa.inspect(connection).get_table_names()


def test_thirteenth_month_payment_breakdown_migration_backfills_and_is_idempotent():
    migration_path = (
        Path(__file__).resolve().parents[1] / 'migrations' / 'versions'
        / 'c2d3e4f5a6b7_payment_breakdown_audit.py'
    )
    spec = importlib.util.spec_from_file_location('thirteenth_payment_breakdown_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE employees (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE thirteenth_month_commitments (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql(
            'CREATE TABLE thirteenth_month_payments ('
            'id INTEGER PRIMARY KEY, employee_id INTEGER, commitment_id INTEGER, year INTEGER, '
            'amount NUMERIC(12, 2), paid_date DATE, source_reference VARCHAR(200), '
            'recorded_by INTEGER, recorded_at DATETIME)'
        )
        connection.exec_driver_sql(
            "INSERT INTO thirteenth_month_payments (id, amount) VALUES (1, 16153.75)"
        )
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
        columns = {column['name'] for column in sa.inspect(connection).get_columns('thirteenth_month_payments')}
        assert {'thirteenth_amount', 'sil_amount', 'bonus_amount'} <= columns
        row = connection.exec_driver_sql(
            'SELECT amount, thirteenth_amount, sil_amount, bonus_amount '
            'FROM thirteenth_month_payments WHERE id = 1'
        ).one()
        assert tuple(row) == (16153.75, 16153.75, 0, 0)
        assert 'thirteenth_month_payment_revisions' in sa.inspect(connection).get_table_names()
