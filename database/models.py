"""Database tables for the warehouse finder CRM.

All tables live in the "app" schema. Status-like fields are plain text
guarded by CHECK constraints, so adding a value later is a simple migration.
Each primary key is named after its table (warehouse_id, contact_id, ...),
so the same name means the same thing in every table that references it.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

SCHEMA = "app"

# Stable, readable names for indexes and constraints (Alembic needs these).
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


def uuid_primary_key() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def created_at_column() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SearchRun(Base):
    """One search typed by a user, e.g. 'warehouses in Bhiwandi'."""

    __tablename__ = "search_runs"

    search_run_id: Mapped[uuid.UUID] = uuid_primary_key()
    query: Mapped[str] = mapped_column(String(300), nullable=False)
    area: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    osm_queries: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tavily_credits: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    warehouses: Mapped[list[Warehouse]] = relationship(back_populates="search_run")

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','done','failed')", name="status_valid"
        ),
        CheckConstraint("length(trim(query)) > 0", name="query_not_blank"),
    )


class Warehouse(Base):
    """A warehouse location found on OpenStreetMap, enriched by research."""

    __tablename__ = "warehouses"

    warehouse_id: Mapped[uuid.UUID] = uuid_primary_key()
    # OpenStreetMap identity: type is node / way / relation, plus its numeric id
    osm_type: Mapped[str] = mapped_column(String(10), nullable=False)
    osm_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str | None] = mapped_column(String(300))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(120))
    latitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    longitude: Mapped[Decimal] = mapped_column(Numeric(9, 6), nullable=False)
    area_sqft: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unverified")
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    notes: Mapped[str | None] = mapped_column(Text)
    search_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.search_runs.search_run_id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by: Mapped[str | None] = mapped_column(String(120))

    search_run: Mapped[SearchRun | None] = relationship(back_populates="warehouses")
    contacts: Mapped[list[Contact]] = relationship(
        back_populates="warehouse", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("osm_type", "osm_id", name="uq_warehouses_osm"),
        CheckConstraint("osm_type IN ('node','way','relation')", name="osm_type_valid"),
        CheckConstraint(
            "status IN ('unverified','verified','rejected')", name="status_valid"
        ),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1", name="confidence_range"
        ),
        CheckConstraint("area_sqft IS NULL OR area_sqft > 0", name="area_positive"),
        CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL)", name="verified_has_time"
        ),
        Index("ix_warehouses_status", "status"),
        Index("ix_warehouses_city", "city"),
    )


class Contact(Base):
    """A person or company linked to a warehouse. Must cite a public source."""

    __tablename__ = "contacts"

    contact_id: Mapped[uuid.UUID] = uuid_primary_key()
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.warehouses.warehouse_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str | None] = mapped_column(String(200))
    company: Mapped[str | None] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unknown")
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(254))
    website: Mapped[str | None] = mapped_column(String(500))
    source_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="unverified")
    created_at: Mapped[datetime] = created_at_column()

    warehouse: Mapped[Warehouse] = relationship(back_populates="contacts")

    __table_args__ = (
        CheckConstraint(
            "role IN ('owner','broker','company','unknown')", name="role_valid"
        ),
        CheckConstraint(
            "status IN ('unverified','verified','rejected')", name="status_valid"
        ),
        # Every contact must come from a real public web page
        CheckConstraint("source_url ~ '^https?://'", name="source_is_url"),
        CheckConstraint(
            "name IS NOT NULL OR company IS NOT NULL", name="has_name_or_company"
        ),
        CheckConstraint(
            "phone IS NULL OR phone ~ '^\\+?[0-9 ()-]{7,20}$'", name="phone_format"
        ),
        Index("ix_contacts_warehouse_id", "warehouse_id"),
    )


class AuditLog(Base):
    """Append-only record of every change: who did what, to which row, when."""

    __tablename__ = "audit_log"

    audit_log_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = created_at_column()
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    entity: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict | None] = mapped_column(JSONB)

    __table_args__ = (Index("ix_audit_log_entity", "entity", "entity_id"),)


class User(Base):
    """A person who can log in to the CRM. Only an argon2 hash of the password is stored."""

    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = uuid_primary_key()
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("username", name="uq_users_username"),
        CheckConstraint("username ~ '^[a-z0-9_.-]{3,64}$'", name="username_format"),
        CheckConstraint("password_hash ~ '^[$]argon2id[$]'", name="password_is_argon2"),
    )


class LoginSession(Base):
    """A logged-in browser. Only a SHA-256 hash of the cookie token is stored."""

    __tablename__ = "login_sessions"

    session_id: Mapped[uuid.UUID] = uuid_primary_key()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.users.user_id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_login_sessions_token_hash"),
        Index("ix_login_sessions_user_id", "user_id"),
    )
