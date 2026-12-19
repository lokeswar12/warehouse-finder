from datetime import UTC, datetime
from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database.models import Contact, SearchRun, Warehouse
from database.repositories import ContactRepository, SearchRunRepository, WarehouseRepository
from database.session import session_factory
from tests.conftest import TEST_DATABASE_URL, alembic_config, needs_database

pytestmark = needs_database


@pytest.fixture
def factory():
    command.upgrade(alembic_config(), "head")
    factory = session_factory(TEST_DATABASE_URL)
    yield factory
    with factory.begin() as session:
        session.execute(text("TRUNCATE app.search_runs, app.warehouses, app.contacts CASCADE"))
    factory.kw["bind"].dispose()


def new_warehouse(osm_id: int = 1001, **overrides) -> Warehouse:
    fields = {
        "osm_type": "way",
        "osm_id": osm_id,
        "name": "Bhiwandi Logistics Park",
        "city": "Bhiwandi",
        "latitude": Decimal("19.296700"),
        "longitude": Decimal("73.063100"),
    }
    return Warehouse(**(fields | overrides))


def new_contact(warehouse: Warehouse, **overrides) -> Contact:
    fields = {
        "warehouse": warehouse,
        "company": "Example Realty",
        "role": "broker",
        "phone": "+91 98200 00000",
        "source_url": "https://example.com/listing/1",
    }
    return Contact(**(fields | overrides))


def test_saved_warehouse_reads_back_with_defaults(factory):
    with factory.begin() as session:
        search_run = SearchRunRepository(session).save(SearchRun(query="warehouses in Bhiwandi"))
        warehouse = WarehouseRepository(session).save(new_warehouse(search_run=search_run))
        saved_key = warehouse.warehouse_id

    with factory() as session:
        loaded = WarehouseRepository(session).find(saved_key)
        assert loaded.name == "Bhiwandi Logistics Park"
        assert loaded.status == "unverified"
        assert loaded.search_run.query == "warehouses in Bhiwandi"
        assert loaded.search_run.status == "queued"


def test_repository_does_not_commit(factory):
    with factory() as session:
        WarehouseRepository(session).save(new_warehouse())
        session.rollback()
    with factory() as session:
        assert WarehouseRepository(session).list() == []


def test_deleting_warehouse_deletes_its_contacts(factory):
    with factory.begin() as session:
        warehouse = WarehouseRepository(session).save(new_warehouse())
        ContactRepository(session).save(new_contact(warehouse))
    with factory.begin() as session:
        repository = WarehouseRepository(session)
        repository.delete(repository.find(warehouse.warehouse_id))
    with factory() as session:
        assert ContactRepository(session).list() == []


def test_same_osm_place_cannot_be_saved_twice(factory):
    with factory.begin() as session:
        WarehouseRepository(session).save(new_warehouse(osm_id=42))
    with factory() as session, pytest.raises(IntegrityError):
        WarehouseRepository(session).save(new_warehouse(osm_id=42))


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": "example.com/no-scheme"},
        {"company": None, "name": None},
        {"phone": "call me"},
        {"role": "landlord"},
    ],
    ids=["source_not_url", "no_name_or_company", "bad_phone", "unknown_role"],
)
def test_invalid_contact_is_rejected(factory, overrides):
    with factory() as session, pytest.raises(IntegrityError):
        warehouse = WarehouseRepository(session).save(new_warehouse())
        ContactRepository(session).save(new_contact(warehouse, **overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "verified"},
        {"verified_at": datetime.now(UTC)},
        {"latitude": Decimal("91")},
        {"confidence": Decimal("1.5")},
        {"area_sqft": 0},
        {"osm_type": "area"},
    ],
    ids=["verified_without_time", "time_without_verified", "latitude", "confidence", "area", "osm_type"],
)
def test_invalid_warehouse_is_rejected(factory, overrides):
    with factory() as session, pytest.raises(IntegrityError):
        WarehouseRepository(session).save(new_warehouse(**overrides))


def test_verified_warehouse_with_time_is_accepted(factory):
    with factory.begin() as session:
        warehouse = WarehouseRepository(session).save(
            new_warehouse(status="verified", verified_at=datetime.now(UTC), verified_by="ops")
        )
    assert warehouse.status == "verified"
