"""Request and response shapes for the CRM API. All client input is validated here."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

ReviewStatus = Literal["unverified", "verified", "rejected"]
ReviewDecision = Literal["verified", "rejected"]
SearchRunStatus = Literal["queued", "running", "done", "failed"]

MAXIMUM_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 50
MAXIMUM_OFFSET = 10_000

LoginName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
LoginPassword = Annotated[str, StringConstraints(min_length=1, max_length=256)]
SearchQuery = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
AreaName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(StrictRequest):
    username: LoginName
    password: LoginPassword


class SessionResponse(BaseModel):
    """Who is logged in, and the CSRF token to send as X-CSRF-Token on every change."""

    username: str
    csrf_token: str


# No actor field: the audit actor is always the logged-in user.
class ReviewRequest(StrictRequest):
    status: ReviewDecision


class SearchRunCreate(StrictRequest):
    query: SearchQuery
    area: AreaName | None = None


class RecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ContactResponse(RecordResponse):
    contact_id: uuid.UUID
    warehouse_id: uuid.UUID
    name: str | None
    company: str | None
    role: str
    phone: str | None
    email: str | None
    website: str | None
    source_url: str
    status: ReviewStatus
    created_at: datetime


class WarehouseResponse(RecordResponse):
    warehouse_id: uuid.UUID
    osm_type: str
    osm_id: int
    name: str | None
    address: str | None
    city: str | None
    latitude: Decimal
    longitude: Decimal
    area_sqft: int | None
    status: ReviewStatus
    confidence: Decimal | None
    notes: str | None
    search_run_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    verified_at: datetime | None
    verified_by: str | None


class WarehouseDetailResponse(WarehouseResponse):
    contacts: list[ContactResponse]


class SearchRunResponse(RecordResponse):
    search_run_id: uuid.UUID
    query: str
    area: str | None
    status: SearchRunStatus
    osm_queries: int
    tavily_credits: int
    result_count: int
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
