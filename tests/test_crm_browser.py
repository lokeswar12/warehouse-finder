"""Real headless browser against a real uvicorn server on wh_finder_test.

Uses the Microsoft Edge already installed on Windows (Playwright channel "msedge"),
so no browser is downloaded.
"""
import json
import socket
import threading
import time
from decimal import Decimal

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from crm.app import create_app
from crm.auth import LoginRateLimiter
from database.models import Contact, Warehouse
from database.repositories import ContactRepository, WarehouseRepository
from tests.test_crm_api import (  # noqa: F401 (fixtures)
    TEST_PASSWORD,
    TEST_USERNAME,
    add_user,
    app_factory,
    audit_rows,
    owner_factory,
)

HOSTILE_NAME = "<img src=x onerror=alert(1)>"
HOSTILE_SOURCE = "javascript:alert(1)"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def live_server(app_factory):
    port_number = free_port()
    application = create_app(app_factory, port=port_number, login_limiter=LoginRateLimiter())
    server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port_number, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port_number}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def browser_seed(owner_factory):
    with owner_factory.begin() as session:
        bhiwandi = WarehouseRepository(session).save(
            Warehouse(osm_type="way", osm_id=101, name="Bhiwandi Park", city="Bhiwandi",
                      latitude=Decimal("19.2967"), longitude=Decimal("73.0631"), confidence=Decimal("0.80"))
        )
        WarehouseRepository(session).save(
            Warehouse(osm_type="node", osm_id=202, name="Chakan Depot", city="Pune",
                      latitude=Decimal("18.76"), longitude=Decimal("73.86"))
        )
        ContactRepository(session).save(
            Contact(warehouse=bhiwandi, name="Ravi Broker", role="broker", source_url="https://example.com/listing/1")
        )
        hostile = ContactRepository(session).save(
            Contact(warehouse=bhiwandi, name=HOSTILE_NAME, role="unknown", source_url="https://example.com/listing/2")
        )
    add_user(owner_factory, TEST_USERNAME)
    return {"bhiwandi": str(bhiwandi.warehouse_id), "hostile": str(hostile.contact_id)}


@pytest.fixture
def page(live_server):
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(base_url=live_server)
        browser_page = context.new_page()
        browser_page.dialogs = []
        browser_page.on("dialog", lambda dialog: (browser_page.dialogs.append(dialog.message), dialog.dismiss()))
        browser_page.console_errors = []
        browser_page.on("console", lambda note: note.type == "error" and "status of 401" not in note.text and browser_page.console_errors.append(note.text))
        yield browser_page
        browser.close()


def poison_source_links(route):
    """The database refuses non-http source URLs, so a hostile one is injected on the wire."""
    response = route.fetch()
    contacts = response.json()
    for contact in contacts:
        if contact["name"] == HOSTILE_NAME:
            contact["source_url"] = HOSTILE_SOURCE
    route.fulfill(response=response, body=json.dumps(contacts))


def test_screens_end_to_end(page, browser_seed, owner_factory):
    page.goto("/")
    expect(page.locator("#login-view")).to_be_visible()
    expect(page.locator("#app-view")).to_be_hidden()

    page.fill("input[name=username]", TEST_USERNAME)
    page.fill("input[name=password]", "wrong password!")
    page.click("#login-form button[type=submit]")
    expect(page.locator("#message")).to_have_text("Invalid username or password")

    page.fill("input[name=password]", TEST_PASSWORD)
    page.click("#login-form button[type=submit]")
    expect(page.locator("#current-user")).to_have_text(TEST_USERNAME)

    rows = page.locator("#warehouse-table tbody tr")
    expect(rows).to_have_count(2)
    expect(page.locator("#warehouse-table")).to_contain_text("Bhiwandi Park")
    expect(page.locator("#warehouse-table")).to_contain_text("Chakan Depot")

    page.locator("#warehouse-table tbody tr", has_text="Bhiwandi Park").click()
    detail = page.locator("#warehouse-detail")
    expect(detail).to_contain_text("Ravi Broker")
    osm_link = detail.get_by_role("link", name="View on OpenStreetMap")
    expect(osm_link).to_have_attribute("href", "https://www.openstreetmap.org/way/101")
    expect(osm_link).to_have_attribute("rel", "noopener noreferrer")
    expect(osm_link).to_have_attribute("target", "_blank")

    detail.get_by_role("button", name="Verify").click()
    expect(page.locator("#warehouse-table tbody tr", has_text="Bhiwandi Park")).to_contain_text("verified")
    expect(detail).to_contain_text(f"Verified by{TEST_USERNAME}")
    assert audit_rows(owner_factory, "warehouse", browser_seed["bhiwandi"]) == [
        {"actor": TEST_USERNAME, "action": "warehouse.verified", "details": {"from": "unverified", "to": "verified"}}
    ]

    page.route("**/contacts?*", poison_source_links)
    page.get_by_role("tab", name="Contacts").click()
    hostile_row = page.locator(f'#contact-table tr[data-contact-id="{browser_seed["hostile"]}"]')
    expect(hostile_row).to_contain_text(HOSTILE_NAME)
    expect(hostile_row).to_contain_text(HOSTILE_SOURCE)
    assert page.locator("img").count() == 0
    assert hostile_row.locator("a").count() == 0
    assert page.locator('a[href^="javascript:"]').count() == 0
    safe_row = page.locator("#contact-table tr", has_text="Ravi Broker")
    expect(safe_row.get_by_role("link", name="https://example.com/listing/1")).to_have_attribute(
        "rel", "noopener noreferrer"
    )

    hostile_row.get_by_role("button", name="Reject").click()
    expect(hostile_row).to_contain_text("rejected")
    assert audit_rows(owner_factory, "contact", browser_seed["hostile"])[0]["actor"] == TEST_USERNAME

    page.get_by_role("tab", name="Search").click()
    page.fill("input[name=query]", "warehouses for rent")
    page.fill("input[name=area]", "Bhiwandi")
    page.click("#search-form button[type=submit]")
    expect(page.locator("#search-table tbody tr").first).to_contain_text("queued")

    page.click("#logout-button")
    expect(page.locator("#login-view")).to_be_visible()
    expect(page.locator("#app-view")).to_be_hidden()
    assert page.request.get("/session").status == 401

    assert page.dialogs == [], "a script ran from untrusted data"
    assert page.console_errors == [], page.console_errors


def test_expired_session_returns_to_login(page, browser_seed):
    page.goto("/")
    page.fill("input[name=username]", TEST_USERNAME)
    page.fill("input[name=password]", TEST_PASSWORD)
    page.click("#login-form button[type=submit]")
    expect(page.locator("#current-user")).to_have_text(TEST_USERNAME)
    page.context.clear_cookies()
    page.get_by_role("tab", name="Contacts").click()
    expect(page.locator("#login-view")).to_be_visible()
    expect(page.locator("#message")).to_have_text("Please log in.")
