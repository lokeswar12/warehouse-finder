from alembic import command

from tests.conftest import alembic_config, needs_database

pytestmark = needs_database


def test_migrations_apply_and_match_models():
    config = alembic_config()
    command.upgrade(config, "head")
    # Fails when a model changed without a matching migration file.
    command.check(config)


def test_migrations_round_trip():
    config = alembic_config()
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")
