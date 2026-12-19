import logging
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()
logger = logging.getLogger(__name__)


def session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    # The app connects as crm_app; migrations use DATABASE_ADMIN_URL (crm_owner).
    # UTC sessions: timestamps read back match timestamps the app sets, whatever the server zone.
    engine = create_engine(
        database_url or os.environ["DATABASE_URL"],
        pool_pre_ping=True,
        connect_args={"options": "-c timezone=UTC"},
    )
    logger.info(
        "Database engine ready for user=%s database=%s",
        engine.url.username,
        engine.url.database,
    )
    return sessionmaker(engine, expire_on_commit=False)
