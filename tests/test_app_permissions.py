"""What the app login (crm_app) may and may not do after all migrations."""
import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from database.models import AuditLog
from database.repositories import AuditLogRepository, WarehouseRepository
from database.session import session_factory
from tests.conftest import TEST_APP_DATABASE_URL, alembic_config, needs_app_database
from tests.test_repository import new_warehouse

pytestmark = needs_app_database


@pytest.fixture
def app_factory():
    command.upgrade(alembic_config(), "head")
    factory = session_factory(TEST_APP_DATABASE_URL)
    yield factory
    factory.kw["bind"].dispose()


def test_app_can_write_and_read_warehouses(app_factory):
    with app_factory() as session:
        repository = WarehouseRepository(session)
        saved = repository.save(new_warehouse(osm_id=777))
        assert repository.find(saved.warehouse_id).osm_id == 777
        session.rollback()


def test_app_can_append_to_audit_log(app_factory):
    with app_factory() as session:
        entry = AuditLogRepository(session).save(
            AuditLog(actor="tester", action="create", entity="warehouse")
        )
        assert entry.audit_log_id is not None
        session.rollback()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.audit_log SET actor = 'someone else'",
        "DELETE FROM app.audit_log",
        "UPDATE app.alembic_version SET version_num = 'forged'",
        "CREATE TABLE app.sneaky (value int)",
        "DROP TABLE app.warehouses",
    ],
    ids=["edit_audit", "delete_audit", "forge_version", "create_table", "drop_table"],
)
def test_app_cannot_change_history_or_schema(app_factory, statement):
    with app_factory() as session, pytest.raises(ProgrammingError, match="permission denied|must be owner"):
        session.execute(text(statement))
