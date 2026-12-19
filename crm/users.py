"""Manage CRM users. The password is always typed at a prompt, never passed as an argument.

    python -m crm.users create <username>

Connects as crm_owner (DATABASE_ADMIN_URL): the app login crm_app cannot create users.
"""
import argparse
import getpass
import logging
import os
import re
import sys
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from crm.auth import MINIMUM_PASSWORD_LENGTH, hash_password
from database.models import User
from database.repositories import UserRepository
from database.session import session_factory

logger = logging.getLogger("crm.users")

USERNAME_PATTERN = re.compile(r"^[a-z0-9_.-]{3,64}$")


def admin_session_factory() -> sessionmaker[Session]:
    admin_url = os.environ.get("DATABASE_ADMIN_URL")
    if not admin_url:
        raise SystemExit("DATABASE_ADMIN_URL is not set; user management needs the crm_owner URL")
    return session_factory(admin_url)


def prompt_new_password(prompt: Callable[[str], str]) -> str:
    password = prompt("New password: ")
    if len(password) < MINIMUM_PASSWORD_LENGTH:
        raise SystemExit(f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters")
    if prompt("Repeat password: ") != password:
        raise SystemExit("Passwords do not match")
    return password


def create_user(
    username: str,
    factory: sessionmaker[Session],
    prompt: Callable[[str], str] | None = None,
) -> None:
    prompt = prompt or getpass.getpass
    if not USERNAME_PATTERN.fullmatch(username):
        raise SystemExit("Username must be 3-64 characters: lowercase letters, digits, _ . -")
    password_hash = hash_password(prompt_new_password(prompt))
    with factory.begin() as session:
        repository = UserRepository(session)
        if repository.find_by_username(username) is not None:
            raise SystemExit(f"User '{username}' already exists")
        repository.save(User(username=username, password_hash=password_hash))
    logger.info("Created CRM user %s", username)


def main(arguments: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m crm.users", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    create_command = commands.add_parser("create", help="create a user; prompts for the password")
    create_command.add_argument("username")
    parsed = parser.parse_args(arguments)
    if parsed.command == "create":
        create_user(parsed.username, admin_session_factory())


if __name__ == "__main__":
    sys.exit(main())
