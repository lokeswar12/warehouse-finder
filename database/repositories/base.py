import logging
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.orm import DeclarativeBase, Session

logger = logging.getLogger(__name__)


class Repository[ModelType: DeclarativeBase]:
    """Data access for one model. Never commits: the caller owns the transaction."""

    model: type[ModelType]

    def __init__(self, session: Session) -> None:
        self.session = session

    @property
    def model_name(self) -> str:
        return self.model.__name__

    def find(self, primary_key: Any) -> ModelType | None:
        record = self.session.get(self.model, primary_key)
        if record is None:
            logger.debug("%s with key %s not found", self.model_name, primary_key)
        return record

    def find_for_update(self, primary_key: Any) -> ModelType | None:
        """Load and row-lock (SELECT ... FOR UPDATE) until the transaction ends."""
        record = self.session.get(self.model, primary_key, with_for_update=True)
        if record is None:
            logger.debug("%s with key %s not found", self.model_name, primary_key)
        return record

    def list(self, limit: int = 100, offset: int = 0) -> list[ModelType]:
        primary_key_columns = self.model.__mapper__.primary_key
        statement = (
            select(self.model).order_by(*primary_key_columns).limit(limit).offset(offset)
        )
        records = list(self.session.scalars(statement))
        logger.debug(
            "Listed %d %s rows (limit=%d, offset=%d)", len(records), self.model_name, limit, offset
        )
        return records

    def save(self, record: ModelType) -> ModelType:
        self.session.add(record)
        self.session.flush()
        logger.info("Saved new %s with key %s", self.model_name, self.key_of(record))
        return record

    def delete(self, record: ModelType) -> None:
        record_key = self.key_of(record)
        self.session.delete(record)
        self.session.flush()
        logger.info("Deleted %s with key %s", self.model_name, record_key)

    @staticmethod
    def key_of(record: DeclarativeBase) -> str:
        identity = inspect(record).identity
        return "/".join(str(part) for part in identity) if identity else "<unsaved>"
