"""Check that both database URLs in .env can connect. Logs no passwords."""
import logging
import os
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

logger = logging.getLogger("check_connection")

URL_VARIABLES = {
    "DATABASE_URL": "app user (crm_app)",
    "DATABASE_ADMIN_URL": "migration user (crm_owner)",
}


def can_connect(variable_name: str, purpose: str) -> bool:
    database_url = os.getenv(variable_name)
    if not database_url:
        logger.error("%s for the %s is missing in .env", variable_name, purpose)
        return False
    try:
        engine = create_engine(database_url)
        with engine.connect() as connection:
            user_name, database_name = connection.execute(
                text("select current_user, current_database()")
            ).one()
        engine.dispose()
    except Exception as error:  # log the error type and first line, never the URL
        first_line = (str(error).splitlines() or [""])[0]
        logger.error(
            "%s could not connect as the %s: %s: %s",
            variable_name,
            purpose,
            type(error).__name__,
            first_line,
        )
        return False
    logger.info("%s connected as user=%s to database=%s", variable_name, user_name, database_name)
    return True


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv()
    results = [can_connect(name, purpose) for name, purpose in URL_VARIABLES.items()]
    if all(results):
        logger.info("All database connections work")
        return 0
    logger.error("%d of %d database connections failed", results.count(False), len(results))
    return 1


if __name__ == "__main__":
    sys.exit(main())
