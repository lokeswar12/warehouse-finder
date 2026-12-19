import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from database.models import AuditLog, Contact, LoginSession, SearchRun, User, Warehouse
from database.repositories.base import Repository


class SearchRunRepository(Repository[SearchRun]):
    model = SearchRun

    def newest_first(self, limit: int, offset: int) -> list[SearchRun]:
        statement = (
            select(SearchRun)
            .order_by(SearchRun.created_at.desc(), SearchRun.search_run_id)
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(statement))


class WarehouseRepository(Repository[Warehouse]):
    model = Warehouse

    def search(
        self, status: str | None, city: str | None, limit: int, offset: int
    ) -> list[Warehouse]:
        statement = select(Warehouse)
        if status is not None:
            statement = statement.where(Warehouse.status == status)
        if city is not None:
            # Case-insensitive exact match; lower() instead of ILIKE so % and _ stay literal.
            statement = statement.where(func.lower(Warehouse.city) == city.lower())
        statement = (
            statement.order_by(Warehouse.created_at.desc(), Warehouse.warehouse_id)
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(statement))

    def find_with_contacts(self, warehouse_id: uuid.UUID) -> Warehouse | None:
        statement = (
            select(Warehouse)
            .where(Warehouse.warehouse_id == warehouse_id)
            .options(selectinload(Warehouse.contacts))
        )
        return self.session.scalars(statement).one_or_none()


class ContactRepository(Repository[Contact]):
    model = Contact

    def search(self, warehouse_id: uuid.UUID | None, limit: int, offset: int) -> list[Contact]:
        statement = select(Contact)
        if warehouse_id is not None:
            statement = statement.where(Contact.warehouse_id == warehouse_id)
        statement = (
            statement.order_by(Contact.created_at.desc(), Contact.contact_id)
            .limit(limit)
            .offset(offset)
        )
        return list(self.session.scalars(statement))


class AuditLogRepository(Repository[AuditLog]):
    model = AuditLog

    def for_entity(self, entity: str, entity_id: str) -> list[AuditLog]:
        statement = (
            select(AuditLog)
            .where(AuditLog.entity == entity, AuditLog.entity_id == entity_id)
            .order_by(AuditLog.audit_log_id)
        )
        return list(self.session.scalars(statement))


class UserRepository(Repository[User]):
    model = User

    def find_by_username(self, username: str) -> User | None:
        return self.session.scalars(select(User).where(User.username == username)).one_or_none()


class LoginSessionRepository(Repository[LoginSession]):
    model = LoginSession

    def find_active(self, token_hash: str, moment: datetime) -> LoginSession | None:
        """The unexpired session for this token hash, with its user loaded."""
        statement = (
            select(LoginSession)
            .where(LoginSession.token_hash == token_hash, LoginSession.expires_at > moment)
            .options(selectinload(LoginSession.user))
        )
        return self.session.scalars(statement).one_or_none()


__all__ = [
    "AuditLogRepository",
    "ContactRepository",
    "LoginSessionRepository",
    "Repository",
    "SearchRunRepository",
    "UserRepository",
    "WarehouseRepository",
]
