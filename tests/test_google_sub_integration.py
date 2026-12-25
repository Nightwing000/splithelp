"""Users.google_sub, against the Docker database. Skips when it is down."""
import os
import uuid

import psycopg
import pytest
from dotenv import load_dotenv

from nl_to_sql import ENV_PATH


@pytest.fixture(scope="module")
def pool():
    from psycopg_pool import ConnectionPool

    load_dotenv(dotenv_path=ENV_PATH)
    conninfo = (
        f"host={os.environ.get('POSTGRES_HOST', '127.0.0.1')} "
        f"port={os.environ.get('POSTGRES_PORT', '5432')} dbname=expense_splitter "
        f"user={os.environ.get('POSTGRES_ADMIN_USER', 'splitter_user')} "
        f"password={os.environ.get('POSTGRES_ADMIN_PASSWORD', 'devpassword')} "
        "connect_timeout=3"
    )
    try:
        psycopg.connect(conninfo).close()
    except psycopg.OperationalError:
        pytest.skip("Docker PostgreSQL is not reachable")

    from scripts.apply_migrations import apply_migrations

    with ConnectionPool(conninfo, open=True) as pool:
        apply_migrations(pool)
        yield pool


@pytest.fixture
def users(pool):
    from repositories.user_repository import UserRepository

    return UserRepository(pool)


def _new_user(users):
    return users.create("Test Google", f"google-{uuid.uuid4().hex[:8]}@test.invalid")


def _new_sub():
    return f"test-sub-{uuid.uuid4().hex}"


def test_linked_user_is_found_by_google_sub(users):
    user, sub = _new_user(users), _new_sub()

    assert users.link_google_sub(user.id, sub) is True
    assert users.get_by_google_sub(sub) == user


def test_unknown_google_sub_returns_none(users):
    assert users.get_by_google_sub(_new_sub()) is None


def test_existing_link_is_never_overwritten(users):
    # Otherwise a second Google account with a recycled email address could
    # take over the first person's balances.
    user, first, second = _new_user(users), _new_sub(), _new_sub()
    users.link_google_sub(user.id, first)

    assert users.link_google_sub(user.id, second) is False
    assert users.get_by_google_sub(first) == user
    assert users.get_by_google_sub(second) is None


def test_one_google_account_cannot_link_to_two_users(users):
    sub = _new_sub()
    users.link_google_sub(_new_user(users).id, sub)

    with pytest.raises(psycopg.errors.UniqueViolation):
        users.link_google_sub(_new_user(users).id, sub)


def test_many_users_can_have_no_google_account(users):
    # UNIQUE allows any number of NULLs.
    assert _new_user(users).id != _new_user(users).id


@pytest.mark.parametrize(
    "sql",
    ["SELECT google_sub FROM Users", "SELECT * FROM Users", "SELECT u FROM Users u"],
)
def test_read_only_role_cannot_read_google_sub(pool, sql):
    password = os.environ.get("POSTGRES_READONLY_PASSWORD")
    if not password:
        pytest.skip("POSTGRES_READONLY_PASSWORD is not set")
    with psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        dbname="expense_splitter",
        user="splitter_readonly",
        password=password,
        connect_timeout=3,
    ) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql)


def test_members_can_have_no_email(users):
    # Migration 003: NULL emails, any number of them, despite UNIQUE.
    first = users.create("Member 1", None)
    second = users.create("Member 2", None)

    assert first.email is None and second.email is None
    assert users.get_by_email(None) is None
