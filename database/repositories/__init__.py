from database.models import AuditLog, Contact, SearchRun, Warehouse
from database.repositories.base import Repository


class SearchRunRepository(Repository[SearchRun]):
    model = SearchRun


class WarehouseRepository(Repository[Warehouse]):
    model = Warehouse


class ContactRepository(Repository[Contact]):
    model = Contact


class AuditLogRepository(Repository[AuditLog]):
    model = AuditLog


__all__ = [
    "AuditLogRepository",
    "ContactRepository",
    "Repository",
    "SearchRunRepository",
    "WarehouseRepository",
]
