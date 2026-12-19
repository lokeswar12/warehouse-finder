"""CRM API tests: every endpoint, bad input, not-found cases, audit atomicity and security.

The app under test connects as crm_app to wh_finder_test, exactly like production.
Seeding, user creation and cleanup use crm_owner, which may truncate tables.
Requests go to https://127.0.0.1:8080 so the Host check passes and the Secure
session cookie is sent back.
"""
import getpass
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text

import crm.app
from crm.app import app_session_factory, create_app
from crm.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, LoginRateLimiter
from crm.users import create_user
from crm.users import main as users_main
from database.models import Contact, SearchRun, Warehouse
from database.repositories import AuditLogRepository, ContactRepository, WarehouseRepository
from database.session import session_factory
from tests.conftest import TEST_APP_DATABASE_URL, TEST_DATABASE_URL, alembic_config, needs_app_database

pytestmark = needs_app_database

CONTACT_PHONE = "+91 98200 11111"
CONTACT_EMAIL = "owner@example.com"
MISSING_IDENTIFIER = "00000000-0000-0000-0000-000000000000"
APP_PORT = 8080
BASE_URL = f"https://127.0.0.1:{APP_PORT}"
TEST_USERNAME = "tester"
TEST_PASSWORD = "correct horse battery staple"


@pytest.fixture
def owner_factory():
    command.upgrade(alembic_config(), "head")
    factory = session_factory(TEST_DATABASE_URL)
    yield factory
    with factory.begin() as session:
        session.execute(
            text(
                "TRUNCATE app.audit_log, app.contacts, app.warehouses, app.search_runs,"
                " app.login_sessions, app.users CASCADE"
            )
        )
    factory.kw["bind"].dispose()


def add_user(owner_factory, username: str, password: str = TEST_PASSWORD) -> None:
    create_user(username, owner_factory, prompt=lambda message: password)


@pytest.fixture
def app_factory(owner_factory):
    factory = session_factory(TEST_APP_DATABASE_URL)
    yield factory
    factory.kw["bind"].dispose()


@pytest.fixture
def application(app_factory):
    return create_app(app_factory, port=APP_PORT, login_limiter=LoginRateLimiter())


def open_client(application) -> TestClient:
    return TestClient(application, base_url=BASE_URL, raise_server_exceptions=False)


def log_in(test_client: TestClient, username: str = TEST_USERNAME, password: str = TEST_PASSWORD):
    response = test_client.post("/login", json={"username": username, "password": password})
    if response.status_code == 200:
        test_client.headers[CSRF_HEADER_NAME] = response.json()["csrf_token"]
    return response


@pytest.fixture
def anonymous(application):
    with open_client(application) as test_client:
        yield test_client


@pytest.fixture
def client(application, owner_factory):
    """A client logged in as TEST_USERNAME that sends its CSRF token on every request."""
    add_user(owner_factory, TEST_USERNAME)
    with open_client(application) as test_client:
        assert log_in(test_client).status_code == 200
        yield test_client


@pytest.fixture
def seeded(owner_factory):
    """Two warehouses in different cities; the first has one contact."""
    with owner_factory.begin() as session:
        bhiwandi = WarehouseRepository(session).save(
            Warehouse(
                osm_type="way", osm_id=101, name="Bhiwandi Park", city="Bhiwandi",
                latitude=Decimal("19.296700"), longitude=Decimal("73.063100"),
            )
        )
        pune = WarehouseRepository(session).save(
            Warehouse(
                osm_type="node", osm_id=202, name="Chakan Depot", city="Pune",
                latitude=Decimal("18.760000"), longitude=Decimal("73.860000"),
            )
        )
        contact = ContactRepository(session).save(
            Contact(
                warehouse=bhiwandi, company="Example Realty", role="broker",
                phone=CONTACT_PHONE, email=CONTACT_EMAIL, source_url="https://example.com/listing/1",
            )
        )
    return {
        "bhiwandi": str(bhiwandi.warehouse_id),
        "pune": str(pune.warehouse_id),
        "contact": str(contact.contact_id),
    }


def audit_rows(owner_factory, entity: str, entity_id: str):
    with owner_factory() as session:
        return [
            {"actor": audit_row.actor, "action": audit_row.action, "details": audit_row.details}
            for audit_row in AuditLogRepository(session).for_entity(entity, entity_id)
        ]


def table_text(owner_factory, table_name: str) -> str:
    """Every row of an app table as JSON text, to search for leaked secrets."""
    with owner_factory() as session:
        rows = session.execute(text(f"select row_to_json(record)::text from app.{table_name} record")).scalars()
        return "\n".join(rows)


# ---- warehouses: list ----

def test_list_warehouses_returns_all(client, seeded):
    response = client.get("/warehouses")
    assert response.status_code == 200
    assert {item["warehouse_id"] for item in response.json()} == {seeded["bhiwandi"], seeded["pune"]}


def test_list_warehouses_filters_by_city_ignoring_case(client, seeded):
    response = client.get("/warehouses", params={"city": "pune"})
    assert [item["warehouse_id"] for item in response.json()] == [seeded["pune"]]


def test_list_warehouses_filters_by_status(client, seeded):
    client.post(f"/warehouses/{seeded['pune']}/review", json={"status": "verified"})
    verified = client.get("/warehouses", params={"status": "verified"}).json()
    unverified = client.get("/warehouses", params={"status": "unverified"}).json()
    assert [item["warehouse_id"] for item in verified] == [seeded["pune"]]
    assert [item["warehouse_id"] for item in unverified] == [seeded["bhiwandi"]]


def test_list_warehouses_pages_with_limit_and_offset(client, seeded):
    first_page = client.get("/warehouses", params={"limit": 1, "offset": 0}).json()
    second_page = client.get("/warehouses", params={"limit": 1, "offset": 1}).json()
    third_page = client.get("/warehouses", params={"limit": 1, "offset": 2}).json()
    assert len(first_page) == 1 and len(second_page) == 1 and third_page == []
    assert {first_page[0]["warehouse_id"], second_page[0]["warehouse_id"]} == {seeded["bhiwandi"], seeded["pune"]}


@pytest.mark.parametrize(
    "params",
    [
        {"status": "deleted"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 10_001},
        {"city": ""},
        {"city": "x" * 121},
    ],
    ids=["unknown_status", "limit_zero", "limit_over_cap", "negative_offset", "offset_over_cap", "blank_city", "long_city"],
)
def test_list_warehouses_rejects_bad_query(client, params):
    response = client.get("/warehouses", params=params)
    assert response.status_code == 422
    assert "Traceback" not in response.text


# ---- warehouses: get ----

def test_get_warehouse_includes_contacts(client, seeded):
    response = client.get(f"/warehouses/{seeded['bhiwandi']}")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Bhiwandi Park"
    assert [contact["contact_id"] for contact in body["contacts"]] == [seeded["contact"]]


def test_get_unknown_warehouse_is_404(client):
    response = client.get(f"/warehouses/{MISSING_IDENTIFIER}")
    assert response.status_code == 404
    assert response.json() == {"detail": f"Warehouse {MISSING_IDENTIFIER} not found"}


def test_get_warehouse_with_malformed_id_is_422(client):
    assert client.get("/warehouses/not-a-uuid").status_code == 422


# ---- warehouses: review ----

def test_verify_warehouse_sets_verifier_and_writes_audit(client, seeded, owner_factory):
    response = client.post(f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "verified"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "verified"
    assert body["verified_by"] == TEST_USERNAME
    assert body["verified_at"] is not None
    assert audit_rows(owner_factory, "warehouse", seeded["bhiwandi"]) == [
        {"actor": TEST_USERNAME, "action": "warehouse.verified", "details": {"from": "unverified", "to": "verified"}}
    ]


def test_reject_warehouse_clears_verifier(client, seeded, owner_factory):
    client.post(f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "verified"})
    response = client.post(f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "rejected"})
    body = response.json()
    assert body["status"] == "rejected"
    assert body["verified_at"] is None and body["verified_by"] is None
    actions = [audit_row["action"] for audit_row in audit_rows(owner_factory, "warehouse", seeded["bhiwandi"])]
    assert actions == ["warehouse.verified", "warehouse.rejected"]


def test_repeating_a_decision_changes_nothing_and_writes_no_audit(client, seeded, owner_factory):
    first = client.post(f"/warehouses/{seeded['pune']}/review", json={"status": "verified"}).json()
    second = client.post(f"/warehouses/{seeded['pune']}/review", json={"status": "verified"}).json()
    assert second["verified_at"] == first["verified_at"]
    assert len(audit_rows(owner_factory, "warehouse", seeded["pune"])) == 1


def test_review_unknown_warehouse_is_404(client):
    response = client.post(f"/warehouses/{MISSING_IDENTIFIER}/review", json={"status": "verified"})
    assert response.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"status": "unverified"},
        {"status": "approved"},
        {},
        {"status": "verified", "verified_by": "someone"},
    ],
    ids=["back_to_unverified", "unknown_status", "missing_status", "extra_field"],
)
def test_review_warehouse_rejects_bad_body(client, seeded, owner_factory, body):
    response = client.post(f"/warehouses/{seeded['bhiwandi']}/review", json=body)
    assert response.status_code == 422
    assert audit_rows(owner_factory, "warehouse", seeded["bhiwandi"]) == []


# ---- atomicity: status change and audit row commit or roll back together ----

def test_status_change_and_audit_row_commit_together(client, seeded, owner_factory):
    client.post(f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "verified"})
    with owner_factory() as session:
        assert WarehouseRepository(session).find(uuid.UUID(seeded["bhiwandi"])).status == "verified"
    assert len(audit_rows(owner_factory, "warehouse", seeded["bhiwandi"])) == 1


def test_failed_audit_write_rolls_back_status_change(client, seeded, owner_factory, monkeypatch):
    def failing_save(self, record):
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(AuditLogRepository, "save", failing_save)
    response = client.post(f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "verified"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    monkeypatch.undo()
    with owner_factory() as session:
        warehouse = WarehouseRepository(session).find(uuid.UUID(seeded["bhiwandi"]))
        assert warehouse.status == "unverified"
        assert warehouse.verified_at is None
    assert audit_rows(owner_factory, "warehouse", seeded["bhiwandi"]) == []


# ---- row lock: simultaneous reviews ----

def review_twice_at_once(application, owner_factory, warehouse_id: str, monkeypatch) -> list[int]:
    """Two logged-in clients verify one warehouse at the same moment.

    The review is slowed so both requests are inside the endpoint together:
    without a row lock, both read 'unverified' and both write.
    """
    original_review = crm.app.review_warehouse

    def slow_review(*arguments):
        time.sleep(0.5)
        return original_review(*arguments)

    monkeypatch.setattr(crm.app, "review_warehouse", slow_review)
    add_user(owner_factory, "alice")
    add_user(owner_factory, "bob")
    start_line = threading.Barrier(2)
    with open_client(application) as alice, open_client(application) as robert:
        assert log_in(alice, "alice").status_code == 200
        assert log_in(robert, "bob").status_code == 200

        def review(test_client: TestClient) -> int:
            start_line.wait()
            return test_client.post(f"/warehouses/{warehouse_id}/review", json={"status": "verified"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(review, [alice, robert]))


def test_simultaneous_reviews_make_one_change_and_one_audit_row(application, seeded, owner_factory, monkeypatch):
    status_codes = review_twice_at_once(application, owner_factory, seeded["bhiwandi"], monkeypatch)
    assert status_codes == [200, 200]
    rows = audit_rows(owner_factory, "warehouse", seeded["bhiwandi"])
    assert len(rows) == 1
    with owner_factory() as session:
        assert WarehouseRepository(session).find(uuid.UUID(seeded["bhiwandi"])).verified_by == rows[0]["actor"]


def test_without_the_row_lock_the_same_race_writes_twice(application, seeded, owner_factory, monkeypatch):
    """Control: proves the race above is real, so its single audit row comes from the lock."""
    monkeypatch.setattr(WarehouseRepository, "find_for_update", WarehouseRepository.find)
    review_twice_at_once(application, owner_factory, seeded["bhiwandi"], monkeypatch)
    assert len(audit_rows(owner_factory, "warehouse", seeded["bhiwandi"])) == 2


# ---- contacts ----

def test_list_contacts_returns_all_and_filters_by_warehouse(client, seeded):
    everyone = client.get("/contacts").json()
    at_bhiwandi = client.get("/contacts", params={"warehouse_id": seeded["bhiwandi"]}).json()
    at_pune = client.get("/contacts", params={"warehouse_id": seeded["pune"]}).json()
    assert [contact["contact_id"] for contact in everyone] == [seeded["contact"]]
    assert [contact["contact_id"] for contact in at_bhiwandi] == [seeded["contact"]]
    assert at_pune == []


def test_list_contacts_for_unknown_warehouse_is_404(client):
    response = client.get("/contacts", params={"warehouse_id": MISSING_IDENTIFIER})
    assert response.status_code == 404


@pytest.mark.parametrize(
    "params",
    [{"warehouse_id": "nope"}, {"limit": 1000}, {"offset": -5}],
    ids=["malformed_warehouse_id", "limit_over_cap", "negative_offset"],
)
def test_list_contacts_rejects_bad_query(client, params):
    assert client.get("/contacts", params=params).status_code == 422


def test_review_contact_writes_audit_without_contact_details(client, seeded, owner_factory, caplog):
    caplog.set_level(logging.DEBUG)
    response = client.post(f"/contacts/{seeded['contact']}/review", json={"status": "verified"})
    assert response.status_code == 200
    assert response.json()["status"] == "verified"
    rows = audit_rows(owner_factory, "contact", seeded["contact"])
    assert rows == [
        {"actor": TEST_USERNAME, "action": "contact.verified", "details": {"from": "unverified", "to": "verified"}}
    ]
    for secret in (CONTACT_PHONE, CONTACT_EMAIL):
        assert secret not in str(rows)
        assert secret not in caplog.text


def test_review_unknown_contact_is_404(client):
    response = client.post(f"/contacts/{MISSING_IDENTIFIER}/review", json={"status": "rejected"})
    assert response.status_code == 404
    assert response.json() == {"detail": f"Contact {MISSING_IDENTIFIER} not found"}


def test_review_contact_rejects_bad_body(client, seeded, owner_factory):
    response = client.post(f"/contacts/{seeded['contact']}/review", json={"status": "maybe"})
    assert response.status_code == 422
    assert audit_rows(owner_factory, "contact", seeded["contact"]) == []


# ---- search runs ----

def test_create_search_run_is_queued_and_audited(client, owner_factory):
    response = client.post("/search-runs", json={"query": "  warehouses in Bhiwandi ", "area": "Bhiwandi"})
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "queued"
    assert body["query"] == "warehouses in Bhiwandi"
    assert body["created_at"] is not None
    rows = audit_rows(owner_factory, "search_run", body["search_run_id"])
    assert rows == [{"actor": TEST_USERNAME, "action": "search_run.created", "details": {"status": "queued"}}]


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 301},
        {"query": "warehouses", "area": "y" * 201},
        {},
        {"query": "warehouses", "status": "done"},
    ],
    ids=["empty_query", "blank_query", "long_query", "long_area", "missing_query", "status_not_allowed"],
)
def test_create_search_run_rejects_bad_body(client, owner_factory, body):
    assert client.post("/search-runs", json=body).status_code == 422
    with owner_factory() as session:
        assert session.execute(text("select count(*) from app.search_runs")).scalar() == 0


def test_list_search_runs_newest_first_with_paging(client, owner_factory):
    with owner_factory.begin() as session:
        session.add(SearchRun(query="older", created_at=text("now() - interval '1 hour'")))
        session.add(SearchRun(query="newer"))
    queries = [search_run["query"] for search_run in client.get("/search-runs").json()]
    assert queries == ["newer", "older"]
    second_page = client.get("/search-runs", params={"limit": 1, "offset": 1}).json()
    assert [search_run["query"] for search_run in second_page] == ["older"]
    assert client.get("/search-runs", params={"limit": 101}).status_code == 422


def test_get_search_run_and_404(client):
    created = client.post("/search-runs", json={"query": "warehouses in Pune"}).json()
    response = client.get(f"/search-runs/{created['search_run_id']}")
    assert response.status_code == 200
    assert response.json()["query"] == "warehouses in Pune"
    assert client.get(f"/search-runs/{MISSING_IDENTIFIER}").status_code == 404
    assert client.get("/search-runs/not-a-uuid").status_code == 422


# ---- audit actor comes from the login, never the body ----

@pytest.mark.parametrize(
    "path_template, body",
    [
        ("/warehouses/{bhiwandi}/review", {"status": "verified", "actor": "mallory"}),
        ("/contacts/{contact}/review", {"status": "verified", "actor": "mallory"}),
        ("/search-runs", {"query": "warehouses", "actor": "mallory"}),
    ],
    ids=["warehouse_review", "contact_review", "search_run"],
)
def test_body_cannot_set_the_audit_actor(client, seeded, owner_factory, path_template, body):
    response = client.post(path_template.format(**seeded), json=body)
    assert response.status_code == 422
    assert "mallory" not in table_text(owner_factory, "audit_log")
    assert "mallory" not in table_text(owner_factory, "warehouses")


def test_audit_actor_is_the_logged_in_user(application, seeded, owner_factory):
    add_user(owner_factory, "alice")
    with open_client(application) as alice:
        log_in(alice, "alice")
        alice.post(f"/warehouses/{seeded['pune']}/review", json={"status": "verified"})
    assert [audit_row["actor"] for audit_row in audit_rows(owner_factory, "warehouse", seeded["pune"])] == ["alice"]


# ---- login, logout, session cookie ----

PROTECTED_ROUTES = [
    ("GET", "/session"),
    ("POST", "/logout"),
    ("GET", "/warehouses"),
    ("GET", "/warehouses/{warehouse_id}"),
    ("POST", "/warehouses/{warehouse_id}/review"),
    ("GET", "/contacts"),
    ("POST", "/contacts/{contact_id}/review"),
    ("GET", "/search-runs"),
    ("POST", "/search-runs"),
    ("GET", "/search-runs/{search_run_id}"),
]


@pytest.mark.parametrize("method, path", PROTECTED_ROUTES, ids=[f"{method} {path}" for method, path in PROTECTED_ROUTES])
def test_anonymous_request_gets_401(anonymous, method, path):
    concrete_path = path.format(
        warehouse_id=MISSING_IDENTIFIER, contact_id=MISSING_IDENTIFIER, search_run_id=MISSING_IDENTIFIER
    )
    response = anonymous.request(method, concrete_path, json={"status": "verified", "query": "warehouses"})
    assert response.status_code == 401
    assert response.json() == {"detail": "Login required"}


def test_every_api_route_but_login_is_in_the_protected_list(application):
    """Fails when a new route is added without a 401 test above."""
    documented = {
        (method.upper(), path)
        for path, operations in application.openapi()["paths"].items()
        for method in operations
    }
    assert documented == set(PROTECTED_ROUTES) | {("POST", "/login")}


def test_login_sets_a_strict_secure_http_only_cookie(anonymous, owner_factory):
    add_user(owner_factory, TEST_USERNAME)
    response = log_in(anonymous)
    assert response.status_code == 200
    assert response.json()["username"] == TEST_USERNAME
    cookie_header = response.headers["set-cookie"]
    assert cookie_header.startswith(f"{SESSION_COOKIE_NAME}=")
    for attribute in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attribute in cookie_header
    token = anonymous.cookies[SESSION_COOKIE_NAME]
    assert token not in table_text(owner_factory, "login_sessions")
    session_response = anonymous.get("/session")
    assert session_response.json() == response.json()


@pytest.mark.parametrize(
    "username, password",
    [(TEST_USERNAME, "wrong password!"), ("nobody", TEST_PASSWORD)],
    ids=["wrong_password", "unknown_user"],
)
def test_bad_login_gets_401_and_no_cookie(anonymous, owner_factory, username, password):
    add_user(owner_factory, TEST_USERNAME)
    response = log_in(anonymous, username, password)
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid username or password"}
    assert SESSION_COOKIE_NAME not in anonymous.cookies


def test_inactive_user_cannot_log_in_or_keep_a_session(client, anonymous, owner_factory):
    with owner_factory.begin() as session:
        session.execute(text("update app.users set is_active = false where username = :name"), {"name": TEST_USERNAME})
    assert client.get("/warehouses").status_code == 401
    assert log_in(anonymous).status_code == 401


def test_expired_session_gets_401(client, owner_factory):
    with owner_factory.begin() as session:
        session.execute(text("update app.login_sessions set expires_at = now() - interval '1 second'"))
    assert client.get("/warehouses").status_code == 401


def test_logout_ends_the_session(client, owner_factory):
    stolen_token = client.cookies[SESSION_COOKIE_NAME]
    response = client.post("/logout")
    assert response.status_code == 204
    assert client.get("/session").status_code == 401
    client.cookies.set(SESSION_COOKIE_NAME, stolen_token, domain="127.0.0.1")
    assert client.get("/session").status_code == 401
    assert table_text(owner_factory, "login_sessions") == ""


# ---- CSRF ----

@pytest.mark.parametrize("csrf_token", [None, "", "not-the-token"], ids=["missing", "empty", "wrong"])
@pytest.mark.parametrize(
    "path_template, body",
    [
        ("/warehouses/{bhiwandi}/review", {"status": "verified"}),
        ("/contacts/{contact}/review", {"status": "verified"}),
        ("/search-runs", {"query": "warehouses"}),
        ("/logout", None),
    ],
    ids=["warehouse_review", "contact_review", "search_run", "logout"],
)
def test_change_without_the_right_csrf_token_gets_403(client, seeded, owner_factory, csrf_token, path_template, body):
    del client.headers[CSRF_HEADER_NAME]
    headers = {} if csrf_token is None else {CSRF_HEADER_NAME: csrf_token}
    response = client.post(path_template.format(**seeded), json=body, headers=headers)
    assert response.status_code == 403
    assert response.json() == {"detail": "Missing or invalid CSRF token"}
    assert "warehouse." not in table_text(owner_factory, "audit_log")
    assert table_text(owner_factory, "search_runs") == ""
    assert client.get("/session").status_code == 200


def test_reads_need_no_csrf_token(client, seeded):
    del client.headers[CSRF_HEADER_NAME]
    assert client.get("/warehouses").status_code == 200


def test_csrf_token_of_another_session_is_refused(application, client, seeded, owner_factory):
    add_user(owner_factory, "alice")
    with open_client(application) as alice:
        alice_token = log_in(alice, "alice").json()["csrf_token"]
    response = client.post(
        f"/warehouses/{seeded['bhiwandi']}/review", json={"status": "verified"}, headers={CSRF_HEADER_NAME: alice_token}
    )
    assert response.status_code == 403


# ---- Host header (DNS rebinding) and CORS ----

@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8080", "127.0.0.1", "127.0.0.1:9999", "localhost:80", "192.168.1.5:8080"],
)
def test_bad_host_gets_400(client, host):
    response = client.get("/warehouses", headers={"host": host})
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid Host header"}
    assert client.post("/login", json={"username": "x", "password": "y"}, headers={"host": host}).status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8080", "localhost:8080", "LOCALHOST:8080"])
def test_local_hosts_on_the_configured_port_are_allowed(client, host):
    assert client.get("/warehouses", headers={"host": host}).status_code == 200


def test_no_cors_headers_for_other_origins(client):
    origin = "https://evil.example"
    preflight = client.options(
        "/warehouses/x/review", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}
    )
    read = client.get("/warehouses", headers={"Origin": origin})
    for response in (preflight, read):
        assert "access-control-allow-origin" not in response.headers
        assert "access-control-allow-credentials" not in response.headers


# ---- login rate limit ----

def test_repeated_bad_logins_for_one_username_get_429(application, owner_factory):
    add_user(owner_factory, TEST_USERNAME)
    with open_client(application) as test_client:
        for attempt in range(5):
            assert log_in(test_client, password="wrong password!").status_code == 401
        blocked = log_in(test_client)
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == str(15 * 60)
    assert SESSION_COOKIE_NAME not in blocked.cookies


def test_repeated_bad_logins_from_one_client_get_429(app_factory, owner_factory):
    application = create_app(app_factory, port=APP_PORT, login_limiter=LoginRateLimiter(per_client=3))
    add_user(owner_factory, TEST_USERNAME)
    with open_client(application) as test_client:
        for username in ("first", "second", "third"):
            assert log_in(test_client, username, "wrong password!").status_code == 401
        assert log_in(test_client).status_code == 429


def test_rate_limit_lifts_after_the_window():
    clock_time = [1000.0]
    limiter = LoginRateLimiter(per_username=2, per_client=50, window_seconds=60, clock=lambda: clock_time[0])
    for attempt in range(2):
        limiter.record_failure("tester", "127.0.0.1")
    assert limiter.is_blocked("tester", "127.0.0.1")
    assert not limiter.is_blocked("someone", "127.0.0.1")
    clock_time[0] += 61
    assert not limiter.is_blocked("tester", "127.0.0.1")


# ---- passwords never stored or logged in plain text ----

def test_password_is_stored_only_as_argon2_and_never_logged(anonymous, owner_factory, monkeypatch, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    secret_password = "Plain-Text-Never-Stored-42"
    monkeypatch.setenv("DATABASE_ADMIN_URL", TEST_DATABASE_URL)
    monkeypatch.setattr(getpass, "getpass", lambda message: secret_password)
    users_main(["create", "alice"])
    assert log_in(anonymous, "alice", secret_password).status_code == 200
    assert log_in(anonymous, "alice", secret_password + "x").status_code == 401
    anonymous.post("/logout")
    with owner_factory() as session:
        stored_hash = session.execute(text("select password_hash from app.users where username = 'alice'")).scalar()
    assert stored_hash.startswith("$argon2id$")
    for table_name in ("users", "login_sessions", "audit_log"):
        assert secret_password not in table_text(owner_factory, table_name)
    captured = capsys.readouterr()
    assert secret_password not in caplog.text + captured.out + captured.err
    assert "Created CRM user alice" in caplog.text


def test_database_refuses_a_plain_text_password(owner_factory):
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError, match="password_is_argon2"):
        with owner_factory.begin() as session:
            session.execute(text("insert into app.users (username, password_hash) values ('plain', 'hunter2hunter2')"))


def test_cli_has_no_password_argument(owner_factory, monkeypatch):
    monkeypatch.setenv("DATABASE_ADMIN_URL", TEST_DATABASE_URL)
    with pytest.raises(SystemExit) as stopped:
        users_main(["create", "alice", "--password", "secret-password-1"])
    assert stopped.value.code == 2


@pytest.mark.parametrize(
    "answers, message",
    [(["short", "short"], "at least 12"), (["long enough password", "different password!"], "do not match")],
    ids=["too_short", "mismatch"],
)
def test_cli_rejects_weak_or_mismatched_password(owner_factory, answers, message):
    replies = iter(answers)
    with pytest.raises(SystemExit, match=message):
        create_user("alice", owner_factory, prompt=lambda prompt_text: next(replies))
    assert table_text(owner_factory, "users") == ""


def test_cli_refuses_duplicate_and_malformed_usernames(owner_factory):
    add_user(owner_factory, "alice")
    with pytest.raises(SystemExit, match="already exists"):
        add_user(owner_factory, "alice")
    with pytest.raises(SystemExit, match="Username must be"):
        add_user(owner_factory, "Alice Smith")


def test_app_login_cannot_create_users(app_factory):
    from sqlalchemy.exc import ProgrammingError

    with pytest.raises(ProgrammingError, match="permission denied"):
        with app_factory.begin() as session:
            session.execute(
                text("insert into app.users (username, password_hash) values ('sneaky', '$argon2id$v=19$x')")
            )


# ---- startup guard ----

def test_app_refuses_a_login_other_than_crm_app(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://crm_owner:CHANGE_ME@localhost:5432/wh_finder_test")
    with pytest.raises(RuntimeError, match="must connect as 'crm_app'"):
        app_session_factory()


def test_session_lifetime_is_eight_hours(client, owner_factory):
    with owner_factory() as session:
        expires_at = session.execute(text("select expires_at from app.login_sessions")).scalar()
    assert timedelta(hours=7, minutes=59) < expires_at - datetime.now(UTC) <= timedelta(hours=8)
