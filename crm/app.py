"""CRM backend API.

Start it with:
    python -m crm
which binds 127.0.0.1 on CRM_PORT (default 8080). With uvicorn directly, pass the
same port: requests whose Host header is not 127.0.0.1:<CRM_PORT> or
localhost:<CRM_PORT> are refused (DNS rebinding protection).

Security model:
- POST /login checks an argon2 password and sets an HttpOnly, Secure,
  SameSite=Strict session cookie. Every other route needs that cookie (401).
- Every state-changing request also needs the session's CSRF token in the
  X-CSRF-Token header (403). GET /session returns it again after a page reload.
- No CORS middleware: browsers block cross-origin reads.
- Failed logins are limited per username and per client (429).
- The audit actor is the logged-in user; request bodies cannot name one.

Every change commits once, together with its audit_log row, so a failure leaves
neither behind. Reviews lock the row (SELECT ... FOR UPDATE) so simultaneous
reviews apply once. Logs carry ids and usernames only, never contact details or
passwords.
"""
import logging
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from crm.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SESSION_LIFETIME_SECONDS,
    LoginRateLimiter,
    new_token,
    password_matches,
    token_digest,
    tokens_equal,
)
from crm.review import review_contact, review_warehouse
from crm.schemas import (
    DEFAULT_PAGE_SIZE,
    MAXIMUM_OFFSET,
    MAXIMUM_PAGE_SIZE,
    ContactResponse,
    LoginRequest,
    ReviewRequest,
    ReviewStatus,
    SearchRunCreate,
    SearchRunResponse,
    SessionResponse,
    WarehouseDetailResponse,
    WarehouseResponse,
)
from database.models import AuditLog, LoginSession, SearchRun
from database.repositories import (
    AuditLogRepository,
    ContactRepository,
    LoginSessionRepository,
    SearchRunRepository,
    UserRepository,
    WarehouseRepository,
)
from database.session import session_factory

logger = logging.getLogger("crm")

APP_DATABASE_USER = "crm_app"
DEFAULT_PORT = 8080
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
STATIC_DIRECTORY = Path(__file__).parent / "static"
# Sent on every response, pages and API alike. No inline scripts or styles are allowed.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

PageLimit = Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)]
PageOffset = Annotated[int, Query(ge=0, le=MAXIMUM_OFFSET)]
CityFilter = Annotated[str | None, Query(min_length=1, max_length=120)]


def configured_port() -> int:
    return int(os.environ.get("CRM_PORT") or DEFAULT_PORT)


def app_session_factory() -> sessionmaker[Session]:
    """Sessions for DATABASE_URL, refusing any login other than crm_app."""
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set; the CRM needs the crm_app connection URL")
    user_name = make_url(database_url).username
    if user_name != APP_DATABASE_USER:
        raise RuntimeError(
            f"DATABASE_URL logs in as '{user_name}'; the CRM must connect as '{APP_DATABASE_USER}'"
        )
    return session_factory(database_url)


def record_change(
    session: Session, actor: str, action: str, entity: str, entity_id: Any, details: dict
) -> None:
    """Add one audit row to the current transaction. Details never hold contact data."""
    AuditLogRepository(session).save(
        AuditLog(actor=actor, action=action, entity=entity, entity_id=str(entity_id), details=details)
    )


def not_found(entity_label: str, entity_id: uuid.UUID) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"{entity_label} {entity_id} not found")


def create_app(
    factory: sessionmaker[Session] | None = None,
    port: int | None = None,
    login_limiter: LoginRateLimiter | None = None,
) -> FastAPI:
    factory = factory or app_session_factory()
    port = port or configured_port()
    login_limiter = login_limiter or LoginRateLimiter()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    application = FastAPI(title="Warehouse Finder CRM", version="0.2.0")

    @application.middleware("http")
    async def require_local_host(request: Request, call_next):
        if request.headers.get("host", "").lower() not in allowed_hosts:
            logger.warning("Refused request with unexpected Host header on %s", request.url.path)
            return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": "Invalid Host header"})
        return await call_next(request)

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        # Type only: database error messages can quote row values such as phone numbers.
        logger.error("Unexpected %s on %s %s", type(error).__name__, request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )

    def database_session() -> Iterator[Session]:
        # Closing a session rolls back anything the endpoint did not commit.
        with factory() as session:
            yield session

    SessionDependency = Annotated[Session, Depends(database_session)]

    def require_login(request: Request, session: SessionDependency) -> LoginSession:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        login = token and LoginSessionRepository(session).find_active(token_digest(token), datetime.now(UTC))
        if not login or not login.user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Login required")
        if request.method not in SAFE_METHODS and not tokens_equal(
            login.csrf_token, request.headers.get(CSRF_HEADER_NAME)
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Missing or invalid CSRF token")
        return login

    LoginDependency = Annotated[LoginSession, Depends(require_login)]

    @application.post("/login", response_model=SessionResponse)
    def login(credentials: LoginRequest, request: Request, response: Response, session: SessionDependency):
        username = credentials.username.lower()
        client = request.client.host if request.client else "unknown"
        if login_limiter.is_blocked(username, client):
            logger.warning("Login rate limit hit from client %s", client)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed logins; try again later",
                headers={"Retry-After": str(int(login_limiter.window_seconds))},
            )
        user = UserRepository(session).find_by_username(username)
        usable_hash = user.password_hash if user is not None and user.is_active else None
        if not password_matches(usable_hash, credentials.password):
            login_limiter.record_failure(username, client)
            # No username: people sometimes type their password into that field.
            logger.warning("Failed login from client %s", client)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
        login_limiter.record_success(username)
        token = new_token()
        # shortcut: expired login_sessions rows are never purged; add a cleanup job if the table grows.
        login_session = LoginSessionRepository(session).save(
            LoginSession(
                user_id=user.user_id,
                token_hash=token_digest(token),
                csrf_token=new_token(),
                expires_at=datetime.now(UTC) + timedelta(seconds=SESSION_LIFETIME_SECONDS),
            )
        )
        record_change(session, user.username, "user.login", "user", user.user_id, {})
        session.commit()
        response.set_cookie(
            SESSION_COOKIE_NAME,
            token,
            max_age=SESSION_LIFETIME_SECONDS,
            path="/",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        logger.info("User %s logged in", user.username)
        return SessionResponse(username=user.username, csrf_token=login_session.csrf_token)

    protected = APIRouter(dependencies=[Depends(require_login)])

    @protected.get("/session", response_model=SessionResponse)
    def current_session(login: LoginDependency):
        return SessionResponse(username=login.user.username, csrf_token=login.csrf_token)

    @protected.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(login: LoginDependency, response: Response, session: SessionDependency):
        username = login.user.username
        record_change(session, username, "user.logout", "user", login.user_id, {})
        LoginSessionRepository(session).delete(login)
        session.commit()
        response.delete_cookie(SESSION_COOKIE_NAME, path="/", secure=True, httponly=True, samesite="strict")
        logger.info("User %s logged out", username)

    @protected.get("/warehouses", response_model=list[WarehouseResponse])
    def list_warehouses(
        session: SessionDependency,
        status_filter: Annotated[ReviewStatus | None, Query(alias="status")] = None,
        city: CityFilter = None,
        limit: PageLimit = DEFAULT_PAGE_SIZE,
        offset: PageOffset = 0,
    ):
        warehouses = WarehouseRepository(session).search(status_filter, city, limit, offset)
        return [WarehouseResponse.model_validate(warehouse) for warehouse in warehouses]

    @protected.get("/warehouses/{warehouse_id}", response_model=WarehouseDetailResponse)
    def get_warehouse(warehouse_id: uuid.UUID, session: SessionDependency):
        warehouse = WarehouseRepository(session).find_with_contacts(warehouse_id)
        if warehouse is None:
            raise not_found("Warehouse", warehouse_id)
        return WarehouseDetailResponse.model_validate(warehouse)

    @protected.post("/warehouses/{warehouse_id}/review", response_model=WarehouseResponse)
    def review_warehouse_endpoint(
        warehouse_id: uuid.UUID, review: ReviewRequest, login: LoginDependency, session: SessionDependency
    ):
        actor = login.user.username
        # Row lock: a simultaneous review waits here, then sees this one's result.
        warehouse = WarehouseRepository(session).find_for_update(warehouse_id)
        if warehouse is None:
            raise not_found("Warehouse", warehouse_id)
        previous_status = warehouse.status
        if review_warehouse(warehouse, review.status, actor, datetime.now(UTC)):
            record_change(
                session,
                actor,
                f"warehouse.{review.status}",
                "warehouse",
                warehouse_id,
                {"from": previous_status, "to": review.status},
            )
            session.commit()
            logger.info("Warehouse %s marked %s by %s", warehouse_id, review.status, actor)
        return WarehouseResponse.model_validate(warehouse)

    @protected.get("/contacts", response_model=list[ContactResponse])
    def list_contacts(
        session: SessionDependency,
        warehouse_id: uuid.UUID | None = None,
        limit: PageLimit = DEFAULT_PAGE_SIZE,
        offset: PageOffset = 0,
    ):
        if warehouse_id is not None and WarehouseRepository(session).find(warehouse_id) is None:
            raise not_found("Warehouse", warehouse_id)
        contacts = ContactRepository(session).search(warehouse_id, limit, offset)
        return [ContactResponse.model_validate(contact) for contact in contacts]

    @protected.post("/contacts/{contact_id}/review", response_model=ContactResponse)
    def review_contact_endpoint(
        contact_id: uuid.UUID, review: ReviewRequest, login: LoginDependency, session: SessionDependency
    ):
        actor = login.user.username
        contact = ContactRepository(session).find_for_update(contact_id)
        if contact is None:
            raise not_found("Contact", contact_id)
        previous_status = contact.status
        if review_contact(contact, review.status):
            record_change(
                session,
                actor,
                f"contact.{review.status}",
                "contact",
                contact_id,
                {"from": previous_status, "to": review.status},
            )
            session.commit()
            logger.info("Contact %s marked %s by %s", contact_id, review.status, actor)
        return ContactResponse.model_validate(contact)

    @protected.post("/search-runs", response_model=SearchRunResponse, status_code=status.HTTP_201_CREATED)
    def create_search_run(request_body: SearchRunCreate, login: LoginDependency, session: SessionDependency):
        actor = login.user.username
        search_run = SearchRunRepository(session).save(SearchRun(query=request_body.query, area=request_body.area))
        record_change(
            session, actor, "search_run.created", "search_run", search_run.search_run_id, {"status": "queued"}
        )
        session.commit()
        session.refresh(search_run)
        logger.info("Search run %s queued by %s", search_run.search_run_id, actor)
        return SearchRunResponse.model_validate(search_run)

    @protected.get("/search-runs", response_model=list[SearchRunResponse])
    def list_search_runs(
        session: SessionDependency,
        limit: PageLimit = DEFAULT_PAGE_SIZE,
        offset: PageOffset = 0,
    ):
        search_runs = SearchRunRepository(session).newest_first(limit, offset)
        return [SearchRunResponse.model_validate(search_run) for search_run in search_runs]

    @protected.get("/search-runs/{search_run_id}", response_model=SearchRunResponse)
    def get_search_run(search_run_id: uuid.UUID, session: SessionDependency):
        search_run = SearchRunRepository(session).find(search_run_id)
        if search_run is None:
            raise not_found("Search run", search_run_id)
        return SearchRunResponse.model_validate(search_run)

    application.include_router(protected)

    # The screens are public files; every call they make goes through the login check above.
    @application.get("/", include_in_schema=False)
    def index_page():
        return FileResponse(STATIC_DIRECTORY / "index.html")

    application.mount("/static", StaticFiles(directory=STATIC_DIRECTORY), name="static")
    return application
