"""Row-level security on splitter_readonly, against the Docker database.

A question can only see the asker's own groups. Skips when PostgreSQL is
down or POSTGRES_READONLY_PASSWORD is unset (e.g. in CI).
"""
import os
import uuid
from decimal import Decimal

import psycopg
import pytest
from dotenv import load_dotenv

from nl_to_sql import ENV_PATH


def _conninfo(user, password):
    return (
        f"host={os.environ.get('POSTGRES_HOST', '127.0.0.1')} "
        f"port={os.environ.get('POSTGRES_PORT', '5432')} dbname=expense_splitter "
        f"user={user} password={password} connect_timeout=3"
    )


@pytest.fixture(scope="module")
def pools():
    from psycopg_pool import ConnectionPool

    load_dotenv(dotenv_path=ENV_PATH)
    readonly_password = os.environ.get("POSTGRES_READONLY_PASSWORD")
    if not readonly_password:
        pytest.skip("POSTGRES_READONLY_PASSWORD is not set")
    admin = _conninfo(
        os.environ.get("POSTGRES_ADMIN_USER", "splitter_user"),
        os.environ.get("POSTGRES_ADMIN_PASSWORD", "devpassword"),
    )
    try:
        psycopg.connect(admin).close()
    except psycopg.OperationalError:
        pytest.skip("Docker PostgreSQL is not reachable")

    with ConnectionPool(admin, open=True) as write_pool, ConnectionPool(
        _conninfo("splitter_readonly", readonly_password), open=True
    ) as read_pool:
        yield write_pool, read_pool


@pytest.fixture(scope="module")
def two_groups(pools):
    """Group A: alice and bob. Group B: carol only. Each has one expense."""
    from repositories.expense_repository import ExpensePayment, ExpenseRepository, ExpenseSplit
    from repositories.group_repository import GroupRepository
    from repositories.user_repository import UserRepository

    write_pool, _ = pools
    tag = uuid.uuid4().hex[:8]
    users, groups, expenses = UserRepository(write_pool), GroupRepository(write_pool), ExpenseRepository(write_pool)
    alice, bob, carol = (users.create(n, f"{n}-{tag}@test.invalid") for n in ("alice", "bob", "carol"))
    group_a = groups.create(f"RLS A {tag}", alice.id)
    groups.add_member(group_a.id, bob.id)
    group_b = groups.create(f"RLS B {tag}", carol.id)
    for group, user in ((group_a, alice), (group_b, carol)):
        expenses.create_expense(
            group.id,
            "Lunch",
            [ExpensePayment(user.id, Decimal("10.00"))],
            [ExpenseSplit(user.id, "exact", Decimal("10.00"))],
        )
    return {"alice": alice, "bob": bob, "carol": carol, "a": group_a, "b": group_b}


def _visible(read_pool, user_id, sql):
    with read_pool.connection() as conn:
        if user_id is not None:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        return [row[0] for row in conn.execute(sql)]


def test_member_sees_only_their_own_groups(pools, two_groups):
    _, read_pool = pools

    visible = _visible(read_pool, two_groups["alice"].id, "SELECT id FROM Groups")

    assert two_groups["a"].id in visible
    assert two_groups["b"].id not in visible


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT e.group_id FROM Expenses e",
        "SELECT e.group_id FROM ExpensePayments ep JOIN Expenses e ON e.id = ep.expense_id",
        "SELECT e.group_id FROM ExpenseSplits es JOIN Expenses e ON e.id = es.expense_id",
        "SELECT group_id FROM GroupMembers",
    ],
)
def test_other_groups_rows_are_hidden_in_every_table(pools, two_groups, sql):
    _, read_pool = pools

    assert two_groups["a"].id not in _visible(read_pool, two_groups["carol"].id, sql)


def test_payments_in_other_groups_are_hidden_even_without_a_join(pools, two_groups):
    _, read_pool = pools
    carol = two_groups["carol"].id

    paid_by = _visible(read_pool, carol, "SELECT user_id FROM ExpensePayments")

    assert two_groups["alice"].id not in paid_by


def test_users_are_visible_only_when_sharing_a_group(pools, two_groups):
    _, read_pool = pools

    visible = _visible(read_pool, two_groups["bob"].id, "SELECT id FROM Users")

    assert two_groups["alice"].id in visible
    assert two_groups["carol"].id not in visible


def test_no_user_set_means_no_rows(pools, two_groups):
    _, read_pool = pools

    assert _visible(read_pool, None, "SELECT id FROM Groups") == []


def test_the_setting_ends_with_the_transaction(pools, two_groups):
    # A pooled connection must not carry one user's id into the next query.
    _, read_pool = pools
    with read_pool.connection() as conn:
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(two_groups["alice"].id),))
        conn.commit()
        assert conn.execute("SELECT id FROM Groups").fetchall() == []


def test_question_about_another_group_gets_no_rows(pools, two_groups, monkeypatch):
    # The Phase 9 acceptance test: a member of group B asking about group A.
    from nl_to_sql import run_query

    _, read_pool = pools
    monkeypatch.setattr(
        "nl_to_sql.generate_sql",
        lambda _question: f"SELECT description FROM Expenses WHERE group_id = {two_groups['a'].id}",
    )

    assert run_query(read_pool, "What did group A spend?", user_id=two_groups["carol"].id).rows == []
    assert run_query(read_pool, "What did group A spend?", user_id=two_groups["alice"].id).rows == [
        {"description": "Lunch"}
    ]


def test_writes_by_the_owner_role_are_unaffected(pools, two_groups):
    # Expenses are written as splitter_user, the table owner, who bypasses RLS.
    write_pool, _ = pools
    with write_pool.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM Groups WHERE id IN (%s, %s)", (two_groups["a"].id, two_groups["b"].id)).fetchone()[0]
    assert count == 2
