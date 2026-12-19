"""The CRM screens: served locally with strict security headers, no inline code, no HTML parsing of data."""
import re

import pytest
from fastapi.testclient import TestClient

from crm.app import SECURITY_HEADERS, STATIC_DIRECTORY, create_app
from database.session import session_factory
from tests.conftest import TEST_APP_DATABASE_URL, needs_app_database

EXPECTED_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


@pytest.fixture(scope="module")
def page_client():
    factory = session_factory(TEST_APP_DATABASE_URL)
    with TestClient(create_app(factory, port=8080), base_url="https://127.0.0.1:8080") as test_client:
        yield test_client
    factory.kw["bind"].dispose()


@needs_app_database
@pytest.mark.parametrize(
    "path, content_type, status_code",
    [
        ("/", "text/html", 200),
        ("/static/index.html", "text/html", 200),
        ("/static/app.js", "javascript", 200),
        ("/static/app.css", "text/css", 200),
        ("/session", "application/json", 401),
        ("/static/missing.js", "application/json", 404),
    ],
)
def test_pages_and_api_carry_the_security_headers(page_client, path, content_type, status_code):
    response = page_client.get(path)
    assert response.status_code == status_code
    assert content_type in response.headers["content-type"]
    for header_name, expected in EXPECTED_HEADERS.items():
        assert response.headers[header_name] == expected


@needs_app_database
def test_bad_host_response_also_carries_the_headers(page_client):
    response = page_client.get("/", headers={"host": "evil.example:8080"})
    assert response.status_code == 400
    assert response.headers["content-security-policy"] == EXPECTED_HEADERS["content-security-policy"]


def test_header_constant_matches_the_required_policy():
    assert {name.lower(): value for name, value in SECURITY_HEADERS.items()} == EXPECTED_HEADERS


def static_text(file_name: str) -> str:
    return (STATIC_DIRECTORY / file_name).read_text(encoding="utf-8")


def test_html_has_no_inline_script_or_style_and_no_external_assets():
    html = static_text("index.html")
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S | re.I)
    assert scripts and all(not body.strip() for body in scripts), "inline script found"
    assert re.search(r"<script\b(?![^>]*\bsrc=\"/static/)", html, flags=re.I) is None
    assert "<style" not in html.lower() and " style=" not in html.lower()
    assert re.search(r"\son[a-z]+\s*=", html, flags=re.I) is None, "inline event handler found"
    for attribute_value in re.findall(r"(?:src|href)=\"([^\"]+)\"", html):
        assert attribute_value.startswith("/static/") or attribute_value == "https://www.openstreetmap.org/copyright"


def test_script_never_parses_text_as_html():
    script = static_text("app.js")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert forbidden not in script


def test_stylesheet_loads_nothing_external():
    stylesheet = static_text("app.css")
    assert "@import" not in stylesheet and "url(" not in stylesheet


def test_footer_credits_openstreetmap():
    html = static_text("index.html")
    assert (
        '<a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer" target="_blank">'
        "© OpenStreetMap contributors</a>"
    ) in html
