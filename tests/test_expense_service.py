from datetime import date
from decimal import Decimal

import pytest

from expense_service import ExpenseService, NotAMemberError
from netting import Transaction
from repositories.group_repository import Group
from repositories.user_repository import User
from splitting import LineItem

GROUP_ID = 1
ISHAN, ALEX, PRIYA = 1, 2, 3
STRANGER = 9


def _user(user_id, name, deleted_at=None):
    return User(id=user_id, name=name, email=f"{name.lower()}@example.com", created_at=None, deleted_at=deleted_at)


class FakeGroups:
    """Group 1 has three members; every other group is empty."""

    def __init__(self):
        self.members = {GROUP_ID: [_user(PRIYA, "Priya"), _user(ISHAN, "Ishan"), _user(ALEX, "Alex")]}
        self.created = []

    def list_members(self, group_id):
        return list(self.members.get(group_id, []))

    def get_by_id(self, group_id):
        return Group(id=group_id, name="Goa Trip", created_by=ISHAN, created_at=None)

    def create(self, name, created_by_user_id):
        self.created.append((name, created_by_user_id))
        return Group(id=7, name=name, created_by=created_by_user_id, created_at=None)

    def add_member(self, group_id, user_id):
        self.members[group_id].append(_user(user_id, f"User{user_id}"))

    def list_groups_for_user(self, user_id):
        return [self.get_by_id(GROUP_ID)] if user_id in (ISHAN, ALEX, PRIYA) else []


class FakeUsers:
    def __init__(self):
        self.by_email = {"sam@example.com": _user(STRANGER, "Sam"), "gone@example.com": _user(8, "Gone", "2026-01-01")}
        self.created = []

    def get_by_email(self, email):
        return self.by_email.get(email)

    def create(self, name, email):
        self.created.append((name, email))
        return _user(20, name)


class FakeExpenses:
    def __init__(self, balances=None):
        self.created = []
        self.balances = balances or {}

    def create_expense(self, group_id, description, payments, splits, spent_on=None, merchant=None):
        self.created.append(
            {
                "group_id": group_id,
                "description": description,
                "paid": {p.user_id: p.amount for p in payments},
                "owed": {s.user_id: s.amount_owed for s in splits},
                "split_types": {s.split_type for s in splits},
                "spent_on": spent_on,
                "merchant": merchant,
            }
        )
        return "the created expense"

    def get_group_balances(self, group_id):
        return self.balances


@pytest.fixture
def expenses():
    return FakeExpenses()


@pytest.fixture
def asked():
    return []


@pytest.fixture
def groups():
    return FakeGroups()


@pytest.fixture
def users():
    return FakeUsers()


@pytest.fixture
def service(groups, expenses, asked, users):
    return ExpenseService(
        groups=groups,
        expenses=expenses,
        answer_question=lambda question, user_id: asked.append((question, user_id)) or "the answer",
        users=users,
    )


# --- who may do what ---------------------------------------------------------


@pytest.mark.parametrize(
    ("user_id", "group_id"),
    [(STRANGER, GROUP_ID), (ISHAN, 2)],  # ISHAN is a member, but not of group 2
)
def test_non_members_are_refused_everywhere(service, expenses, asked, user_id, group_id):
    calls = [
        lambda: service.add_equal_expense(user_id, group_id, "Taxi", Decimal("90"), ISHAN, [ISHAN]),
        lambda: service.add_itemized_expense(
            user_id, group_id, "Taxi", Decimal("90"), ISHAN, [LineItem(Decimal("90"), [ISHAN])]
        ),
        lambda: service.settle(user_id, group_id, ALEX, Decimal("10")),
        lambda: service.balances(user_id, group_id),
        lambda: service.ask(user_id, group_id, "Who owes money?"),
        lambda: service.group_details(user_id, group_id),
        lambda: service.list_expenses(user_id, group_id),
        lambda: service.add_member(user_id, group_id, "Sam", "sam@example.com"),
        lambda: service.preview_equal_shares(user_id, group_id, Decimal("90"), [ISHAN]),
        lambda: service.preview_itemized_shares(
            user_id, group_id, Decimal("90"), [LineItem(Decimal("90"), [ISHAN])]
        ),
    ]

    for call in calls:
        with pytest.raises(NotAMemberError):
            call()
    assert expenses.created == []
    assert asked == []


# --- equal split ---------------------------------------------------------------


def test_equal_expense(service, expenses):
    result = service.add_equal_expense(
        ISHAN,
        GROUP_ID,
        "Taxi",
        Decimal("100"),
        ISHAN,
        [ISHAN, ALEX, PRIYA],
        spent_on=date(2026, 11, 8),
        merchant="City Cabs",
    )

    assert result == "the created expense"
    assert expenses.created == [
        {
            "group_id": GROUP_ID,
            "description": "Taxi",
            "paid": {ISHAN: Decimal("100")},
            "owed": {ISHAN: Decimal("33.34"), ALEX: Decimal("33.33"), PRIYA: Decimal("33.33")},
            "split_types": {"equal"},
            "spent_on": date(2026, 11, 8),
            "merchant": "City Cabs",
        }
    ]


def test_payer_can_be_someone_else_who_is_not_sharing(service, expenses):
    # Ishan records it, Alex paid, only Priya owes.
    service.add_equal_expense(ISHAN, GROUP_ID, "Book", Decimal("50"), ALEX, [PRIYA])

    assert expenses.created[0]["paid"] == {ALEX: Decimal("50")}
    assert expenses.created[0]["owed"] == {PRIYA: Decimal("50.00")}


# --- itemized split --------------------------------------------------------------


def test_itemized_expense(service, expenses):
    # 1080 of sky shots is Ishan's alone; everyone shares the other 2920.
    service.add_itemized_expense(
        ISHAN,
        GROUP_ID,
        "Fireworks",
        Decimal("4000"),
        ALEX,
        [LineItem(Decimal("1080"), [ISHAN]), LineItem(Decimal("2920"), [ISHAN, ALEX, PRIYA])],
        merchant="Cracker Bazaar",
    )

    created = expenses.created[0]
    assert created["paid"] == {ALEX: Decimal("4000")}
    assert created["owed"] == {
        ISHAN: Decimal("2053.34"),
        ALEX: Decimal("973.33"),
        PRIYA: Decimal("973.33"),
    }
    assert created["split_types"] == {"exact"}
    assert created["merchant"] == "Cracker Bazaar"


# --- bad input saves nothing -------------------------------------------------------


@pytest.mark.parametrize(
    ("description", "total", "payer_id", "sharer_ids"),
    [
        ("Taxi", Decimal("90"), STRANGER, [ISHAN]),
        ("Taxi", Decimal("90"), ISHAN, [ISHAN, STRANGER]),
        ("Taxi", Decimal("90"), ISHAN, []),
        ("Taxi", Decimal("0"), ISHAN, [ISHAN]),
        ("   ", Decimal("90"), ISHAN, [ISHAN]),
    ],
)
def test_bad_equal_expense_is_rejected(service, expenses, description, total, payer_id, sharer_ids):
    with pytest.raises(ValueError):
        service.add_equal_expense(ISHAN, GROUP_ID, description, total, payer_id, sharer_ids)
    assert expenses.created == []


def test_item_shared_with_a_non_member_is_rejected(service, expenses):
    # User ids come from the browser, so anyone could send a stranger's id.
    items = [LineItem(Decimal("50"), [ISHAN]), LineItem(Decimal("40"), [STRANGER])]

    with pytest.raises(ValueError):
        service.add_itemized_expense(ISHAN, GROUP_ID, "Dinner", Decimal("90"), ISHAN, items)
    assert expenses.created == []


# --- settling up ---------------------------------------------------------------------


def test_settle_is_stored_as_an_expense_the_recipient_owes(service, expenses):
    service.settle(ALEX, GROUP_ID, ISHAN, Decimal("400"))

    created = expenses.created[0]
    assert created["description"] == "Settlement: Alex paid Ishan"
    assert created["paid"] == {ALEX: Decimal("400")}
    assert created["owed"] == {ISHAN: Decimal("400")}
    assert created["split_types"] == {"exact"}


@pytest.mark.parametrize(
    ("recipient_id", "amount"),
    [
        (ALEX, Decimal("400")),  # yourself
        (STRANGER, Decimal("400")),
        (ISHAN, Decimal("0")),
        (ISHAN, Decimal("-5")),
        (ISHAN, Decimal("10.005")),
    ],
)
def test_bad_settlement_is_rejected(service, expenses, recipient_id, amount):
    with pytest.raises(ValueError):
        service.settle(ALEX, GROUP_ID, recipient_id, amount)
    assert expenses.created == []


# --- balances ------------------------------------------------------------------------


def test_balances_include_every_member_and_suggested_payments(service, expenses):
    expenses.balances = {ISHAN: Decimal("400.00"), ALEX: Decimal("-400.00")}

    result = service.balances(PRIYA, GROUP_ID)

    assert result.balances == {
        ISHAN: Decimal("400.00"),
        ALEX: Decimal("-400.00"),
        PRIYA: Decimal("0"),
    }
    assert result.suggested_payments == [Transaction(ALEX, ISHAN, Decimal("400.00"))]


# --- questions -------------------------------------------------------------------------


def test_question_says_who_is_asking_and_in_which_group(service, asked):
    assert service.ask(ALEX, GROUP_ID, "How much do I owe?") == "the answer"

    question, user_id = asked[0]
    assert "How much do I owe?" in question
    # "user named" matters: it makes retrieval match the Users table.
    assert "user named Alex" in question
    assert "Goa Trip" in question
    # The asker's id scopes the read-only query to their own groups.
    assert user_id == ALEX


def test_blank_question_is_rejected(service, asked):
    with pytest.raises(ValueError):
        service.ask(ALEX, GROUP_ID, "   ")
    assert asked == []


def test_balances_keep_someone_who_left_the_group(service, expenses):
    # A debt must not vanish from view because the person was removed.
    expenses.balances = {ISHAN: Decimal("50.00"), 42: Decimal("-50.00")}

    result = service.balances(ISHAN, GROUP_ID)

    assert result.balances[42] == Decimal("-50.00")
    assert result.suggested_payments == [Transaction(42, ISHAN, Decimal("50.00"))]


# --- previews ------------------------------------------------------------------------


def test_previews_return_shares_and_save_nothing(service, expenses):
    assert service.preview_equal_shares(ISHAN, GROUP_ID, Decimal("100"), [ISHAN, ALEX, PRIYA]) == {
        ISHAN: Decimal("33.34"),
        ALEX: Decimal("33.33"),
        PRIYA: Decimal("33.33"),
    }
    items = [LineItem(Decimal("10"), [ISHAN]), LineItem(Decimal("20"), [ALEX])]
    assert service.preview_itemized_shares(ISHAN, GROUP_ID, Decimal("31"), items) == {
        ISHAN: Decimal("10.33"),
        ALEX: Decimal("20.67"),
    }
    assert expenses.created == []


def test_preview_rejects_a_non_member_sharer(service):
    with pytest.raises(ValueError):
        service.preview_equal_shares(ISHAN, GROUP_ID, Decimal("10"), [ISHAN, STRANGER])


# --- groups and members -----------------------------------------------------------------


def test_create_group_trims_the_name(service, groups):
    group = service.create_group(ISHAN, "  Kried  ")

    assert group.name == "Kried"
    assert groups.created == [("Kried", ISHAN)]


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_bad_group_name_is_rejected(service, groups, name):
    with pytest.raises(ValueError):
        service.create_group(ISHAN, name)
    assert groups.created == []


def test_group_details_lists_members_by_name(service):
    group, members = service.group_details(PRIYA, GROUP_ID)

    assert group.name == "Goa Trip"
    assert [member.name for member in members] == ["Alex", "Ishan", "Priya"]


def test_add_existing_user_by_email_case_insensitively(service, groups, users):
    added = service.add_member(ISHAN, GROUP_ID, "", "  SAM@Example.com ")

    assert added.id == STRANGER
    assert STRANGER in {member.id for member in groups.members[GROUP_ID]}
    assert users.created == []


def test_add_new_person_creates_their_account(service, groups, users):
    added = service.add_member(ISHAN, GROUP_ID, "Arnav", "arnav@example.com")

    assert users.created == [("Arnav", "arnav@example.com")]
    assert added.id in {member.id for member in groups.members[GROUP_ID]}


@pytest.mark.parametrize(
    ("name", "email"),
    [
        ("Arnav", "not-an-email"),
        ("Arnav", "arnav@nodot"),
        ("", "new@example.com"),  # a new account needs a name
        ("Alex", "alex@example.com"),  # already in the group
        ("Gone", "gone@example.com"),  # soft-deleted account
    ],
)
def test_bad_member_is_rejected(service, users, name, email):
    users.by_email["alex@example.com"] = _user(ALEX, "Alex")

    with pytest.raises(ValueError):
        service.add_member(ISHAN, GROUP_ID, name, email)
    assert users.created == []


# --- members without an email ------------------------------------------------------------


def test_member_with_a_name_but_no_email(service, groups, users):
    added = service.add_member(ISHAN, GROUP_ID, "Arnav", "  ")

    assert users.created == [("Arnav", None)]
    assert added.id in {member.id for member in groups.members[GROUP_ID]}


def test_two_email_less_members_cannot_share_a_name(service, users):
    # Nothing but the name would tell them apart in the form or in questions.
    with pytest.raises(ValueError, match="already"):
        service.add_member(ISHAN, GROUP_ID, "alex", None)
    assert users.created == []


def test_member_with_neither_name_nor_email_is_numbered(service, users):
    service.add_member(ISHAN, GROUP_ID)

    assert users.created == [("Member 1", None)]


def test_numbered_members_continue_the_groups_numbering(service, groups, users):
    groups.members[GROUP_ID].append(_user(30, "Member 2"))

    added = service.add_numbered_members(ISHAN, GROUP_ID, 3)

    assert [name for name, _ in users.created] == ["Member 1", "Member 3", "Member 4"]
    assert len(added) == 3


@pytest.mark.parametrize("count", [0, -1, 51])
def test_numbered_member_count_is_limited(service, users, count):
    with pytest.raises(ValueError):
        service.add_numbered_members(ISHAN, GROUP_ID, count)
    assert users.created == []


def test_numbered_members_need_membership(service):
    with pytest.raises(NotAMemberError):
        service.add_numbered_members(STRANGER, GROUP_ID, 2)
