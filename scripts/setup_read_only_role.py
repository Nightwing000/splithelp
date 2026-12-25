from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from sql_validation import ALLOWED_COLUMNS  # noqa: E402

ENV_PATH = PROJECT_ROOT / ".env"
ROLE_NAME = "splitter_readonly"
DATABASE_NAME = "expense_splitter"
# pg_sleep and other pg_catalog built-ins stay executable by every role, so
# the validator is not the only thing standing between a slow query and a
# pinned connection.
STATEMENT_TIMEOUT = "5s"

# Row-level security: the validator limits tables and columns, not rows, so
# without this any user could ask about any group. run_query() sets
# app.user_id for its transaction; these policies then show the read-only
# role only rows from that user's groups, and nothing when it is unset.
# The table owner (splitter_user, used for writes) is not affected.
#
# A security-definer function runs as its owner, who bypasses RLS. Without
# it, the GroupMembers policy would have to query GroupMembers itself, which
# Postgres rejects as infinite recursion.
VISIBLE_GROUPS_FUNCTION = """
CREATE OR REPLACE FUNCTION app_visible_group_ids() RETURNS SETOF BIGINT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
    SELECT group_id FROM GroupMembers
    WHERE user_id = NULLIF(current_setting('app.user_id', true), '')::BIGINT
$$
"""
ROW_POLICIES = {
    "groups": "id IN (SELECT app_visible_group_ids())",
    "groupmembers": "group_id IN (SELECT app_visible_group_ids())",
    "expenses": "group_id IN (SELECT app_visible_group_ids())",
    # Expenses is itself filtered by its policy, so these follow it.
    "expensepayments": "expense_id IN (SELECT id FROM Expenses)",
    "expensesplits": "expense_id IN (SELECT id FROM Expenses)",
    # People who share at least one group with the asker.
    "users": "id IN (SELECT user_id FROM GroupMembers)",
}
POLICY_NAME = "readonly_own_groups"


def _required_environment(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"{name} is required in {ENV_PATH}. "
            "Do not commit that value."
        )
    return value


def _connection_string() -> str:
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    admin_user = os.environ.get("POSTGRES_ADMIN_USER", "splitter_user")
    admin_password = os.environ.get(
        "POSTGRES_ADMIN_PASSWORD", "devpassword"
    )
    return (
        f"host={host} port={port} dbname={DATABASE_NAME} "
        f"user={admin_user} password={admin_password}"
    )


def _role_exists(cur) -> bool:
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)",
        (ROLE_NAME,),
    )
    return cur.fetchone()[0]


def _create_or_update_role(cur, password: str) -> None:
    role_identifier = sql.Identifier(ROLE_NAME)
    password_literal = sql.Literal(password)

    if _role_exists(cur):
        cur.execute(
            sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(
                role_identifier,
                password_literal,
            )
        )
    else:
        cur.execute(
            sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                role_identifier,
                password_literal,
            )
        )


def _configure_privileges(cur) -> None:
    role = sql.Identifier(ROLE_NAME)
    database = sql.Identifier(DATABASE_NAME)
    # Columns, not whole tables: SELECT * on a table with an excluded column
    # then fails in PostgreSQL. Adding a column means rerunning this script.
    column_grants = [
        sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(column) for column in sorted(columns)),
            sql.Identifier("public", table),
            role,
        )
        for table, columns in ALLOWED_COLUMNS.items()
    ]

    statements = (
        sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(database, role),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role),
        sql.SQL("REVOKE ALL ON SCHEMA public FROM {}").format(role),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role),
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(
            role
        ),
        *column_grants,
        sql.SQL(
            "REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {}"
        ).format(role),
        sql.SQL(
            "REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM {}"
        ).format(role),
        sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
            role, sql.Literal(STATEMENT_TIMEOUT)
        ),
    )

    for statement in statements:
        cur.execute(statement)


def _configure_row_level_security(cur) -> None:
    role = sql.Identifier(ROLE_NAME)
    cur.execute(sql.SQL(VISIBLE_GROUPS_FUNCTION))
    cur.execute(sql.SQL("REVOKE ALL ON FUNCTION app_visible_group_ids() FROM PUBLIC"))
    cur.execute(
        sql.SQL("GRANT EXECUTE ON FUNCTION app_visible_group_ids() TO {}").format(role)
    )
    for table, condition in ROW_POLICIES.items():
        table_identifier = sql.Identifier("public", table)
        policy = sql.Identifier(POLICY_NAME)
        cur.execute(
            sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table_identifier)
        )
        # Drop and recreate so rerunning the script picks up changes.
        cur.execute(
            sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(policy, table_identifier)
        )
        cur.execute(
            sql.SQL("CREATE POLICY {} ON {} FOR SELECT TO {} USING (" + condition + ")").format(
                policy, table_identifier, role
            )
        )


def configure_role() -> None:
    load_dotenv(dotenv_path=ENV_PATH)
    readonly_password = _required_environment("POSTGRES_READONLY_PASSWORD")

    with psycopg.connect(_connection_string()) as conn:
        with conn.cursor() as cur:
            _create_or_update_role(cur, readonly_password)
            _configure_privileges(cur)
            _configure_row_level_security(cur)

    print(f"Configured read-only role: {ROLE_NAME}")


def verify_role() -> None:
    load_dotenv(dotenv_path=ENV_PATH)
    readonly_password = _required_environment("POSTGRES_READONLY_PASSWORD")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    connection_string = (
        f"host={host} port={port} dbname={DATABASE_NAME} "
        f"user={ROLE_NAME} password={readonly_password}"
    )

    with psycopg.connect(connection_string) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            assert cur.fetchone() == (1,)

            try:
                cur.execute("CREATE TABLE public.read_only_probe (id integer)")
            except psycopg.errors.InsufficientPrivilege:
                conn.rollback()
            else:
                raise RuntimeError(
                    "Read-only verification failed: DDL was allowed."
                )

            try:
                cur.execute("INSERT INTO public.users (name, email) "
                            "VALUES ('probe', 'probe@example.com')")
            except psycopg.errors.InsufficientPrivilege:
                conn.rollback()
            else:
                raise RuntimeError(
                    "Read-only verification failed: INSERT was allowed."
                )

            cur.execute("SELECT COUNT(*) FROM Groups")
            if cur.fetchone()[0] != 0:
                raise RuntimeError(
                    "Read-only verification failed: rows are visible without app.user_id."
                )

    print(f"Verified read-only role: {ROLE_NAME}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Configure or verify the NL-to-SQL PostgreSQL role."
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify SELECT succeeds, writes are rejected and rows are hidden.",
    )
    args = parser.parse_args()

    if args.verify:
        verify_role()
    else:
        configure_role()


if __name__ == "__main__":
    main()
