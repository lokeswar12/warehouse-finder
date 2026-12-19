"""Review decisions: pure rules, no web or database code."""
from datetime import datetime

from database.models import Contact, Warehouse


def review_warehouse(warehouse: Warehouse, decision: str, actor: str, decided_at: datetime) -> bool:
    """Apply a decision. Return False when the warehouse already has that status."""
    if warehouse.status == decision:
        return False
    warehouse.status = decision
    if decision == "verified":
        warehouse.verified_at = decided_at
        warehouse.verified_by = actor
    else:
        warehouse.verified_at = None
        warehouse.verified_by = None
    return True


def review_contact(contact: Contact, decision: str) -> bool:
    """Apply a decision. Return False when the contact already has that status."""
    if contact.status == decision:
        return False
    contact.status = decision
    return True
