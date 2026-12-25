"""Everything a signed-in user can do, independent of the web framework.

Every method takes the acting user's id and checks group membership first,
so an API route can't forget it. Money is only written here, by
deterministic code; the LLM path (ask) is read-only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Callable

from repositories.expense_repository import Expense, ExpensePayment, ExpenseSplit
from repositories.user_repository import User
from netting import Transaction, simplify_debts
from repositories.group_repository import Group
from splitting import LineItem, allocate_equal, allocate_items

MAX_NAME_LENGTH = 100  # Users.name and Groups.name are VARCHAR(100).
# Members added without a name are called "Member 1", "Member 2", ...
# Not plain "1": a name like that would be confused with an amount in
# questions ("how much does 1 owe?") and by the answer's number check.
NUMBERED_PREFIX = "Member"
MAX_NUMBERED_AT_ONCE = 50


class NotAMemberError(Exception):
    """The user is not in the group they tried to use."""


@dataclass(frozen=True)
class GroupBalances:
    # Positive: the user is owed money. Negative: the user owes money.
    balances: dict[int, Decimal]
    suggested_payments: list[Transaction]


class ExpenseService:
    def __init__(
        self,
        groups,
        expenses,
        answer_question: Callable[[str, int], str],
        users=None,
    ):
        self.groups = groups
        self.expenses = expenses
        # (question, user_id) -> answer text. user_id scopes the read-only
        # query to the user's own groups (row-level security).
        self.answer_question = answer_question
        self.users = users

    def _members_for(self, user_id: int, group_id: int) -> dict[int, User]:
        members = self.groups.list_members(group_id)
        members_by_id = {user.id: user for user in members}

        if user_id not in members_by_id:
            raise NotAMemberError(
                f"User {user_id} is not a member of group {group_id}."
            )

        return members_by_id

    # --- groups and members -------------------------------------------------

    def list_groups(self, user_id: int) -> list[Group]:
        return self.groups.list_groups_for_user(user_id)

    def create_group(self, user_id: int, name: str) -> Group:
        name = _clean_name(name, "group name")
        return self.groups.create(name, user_id)  # also adds the creator

    def group_details(self, user_id: int, group_id: int) -> tuple[Group, list[User]]:
        members = self._members_for(user_id, group_id)
        members_sorted = sorted(members.values(), key=lambda member: member.name.lower())
        return self.groups.get_by_id(group_id), members_sorted

    def add_member(
        self, user_id: int, group_id: int, name: str = "", email: str | None = None
    ) -> User:
        """Add someone to the group. Name and email are both optional.

        - With an email: the existing account for it, or a new one. They can
          sign in later with Google using that email; the first sign-in
          links their Google account to this row.
        - Name only: a new member without an email, who can't sign in.
        - Neither: a numbered member ("Member 4").
        """
        members = self._members_for(user_id, group_id)
        if not (email or "").strip():
            if not (name or "").strip():
                return self.add_numbered_members(user_id, group_id, 1)[0]
            name = _clean_name(name, "name")
            # Without an email there's nothing else to tell two of them apart.
            if name.lower() in {member.name.lower() for member in members.values()}:
                raise ValueError(f"someone called {name} is already in the group")
            person = self.users.create(name, None)
            self.groups.add_member(group_id, person.id)
            return person

        email = _clean_email(email)
        person = self.users.get_by_email(email)
        if person is None:
            person = self.users.create(_clean_name(name, "name"), email)
        if person.deleted_at is not None:
            raise ValueError("that account has been deleted")
        if person.id in members:
            raise ValueError(f"{person.name} is already in the group")
        self.groups.add_member(group_id, person.id)
        return person

    def add_numbered_members(self, user_id: int, group_id: int, count: int) -> list[User]:
        """Add count members named "Member N", continuing the group's numbering."""
        members = self._members_for(user_id, group_id)
        if not 1 <= count <= MAX_NUMBERED_AT_ONCE:
            raise ValueError(f"add between 1 and {MAX_NUMBERED_AT_ONCE} members at a time")
        taken = {member.name.lower() for member in members.values()}
        added = []
        number = 1
        while len(added) < count:
            name = f"{NUMBERED_PREFIX} {number}"
            if name.lower() not in taken:
                person = self.users.create(name, None)
                self.groups.add_member(group_id, person.id)
                added.append(person)
            number += 1
        return added

    # --- expenses -----------------------------------------------------------

    def list_expenses(self, user_id: int, group_id: int) -> list[Expense]:
        self._members_for(user_id, group_id)
        return self.expenses.list_expenses_for_group(group_id)

    def preview_equal_shares(
        self, user_id: int, group_id: int, total: Decimal, sharer_ids: list[int]
    ) -> dict[int, Decimal]:
        """The shares add_equal_expense would store, without saving anything."""
        members = self._members_for(user_id, group_id)
        shares = allocate_equal(total, sharer_ids)
        _check_people(members, shares)
        return shares

    def preview_itemized_shares(
        self, user_id: int, group_id: int, total: Decimal, items: list[LineItem]
    ) -> dict[int, Decimal]:
        """The shares add_itemized_expense would store, without saving anything."""
        members = self._members_for(user_id, group_id)
        shares = allocate_items(items, total)
        _check_people(members, shares)
        return shares

    def add_equal_expense(
        self,
        user_id: int,
        group_id: int,
        description: str,
        total: Decimal,
        payer_id: int,
        sharer_ids: list[int],
        spent_on: date | None = None,
        merchant: str | None = None,
    ) -> Expense:
        members = self._members_for(user_id, group_id)
        shares = allocate_equal(total, sharer_ids)
        return self._save(
            members, group_id, description, total, payer_id, shares, "equal", spent_on, merchant
        )

    def add_itemized_expense(
        self,
        user_id: int,
        group_id: int,
        description: str,
        total: Decimal,
        payer_id: int,
        items: list[LineItem],
        spent_on: date | None = None,
        merchant: str | None = None,
    ) -> Expense:
        members = self._members_for(user_id, group_id)
        shares = allocate_items(items, total)
        return self._save(
            members, group_id, description, total, payer_id, shares, "exact", spent_on, merchant
        )

    def settle(self, user_id: int, group_id: int, recipient_id: int, amount: Decimal) -> Expense:
        """Record that user_id paid recipient_id back.

        Stored as an expense the payer paid and the recipient owes in full:
        the payer's balance rises by the amount and the recipient's falls by
        it, and payments == splits, so the balance trigger accepts it.
        """
        members = self._members_for(user_id, group_id)

        if recipient_id == user_id:
            raise ValueError("you cannot settle with yourself")
        if recipient_id not in members:
            raise ValueError("recipient must be a member of the group")

        description = f"Settlement: {members[user_id].name} paid {members[recipient_id].name}"
        # One person gets the whole amount; allocate_equal also rejects
        # zero, negative and sub-cent amounts.
        shares = allocate_equal(amount, [recipient_id])
        return self._save(
            members=members,
            group_id=group_id,
            description=description,
            total=amount,
            payer_id=user_id,
            shares=shares,
            split_type="exact",
            spent_on=None,
            merchant=None,
        )

    def balances(self, user_id: int, group_id: int) -> GroupBalances:
        members = self._members_for(user_id, group_id)
        balances = self.expenses.get_group_balances(group_id)
        # Members with no expenses get 0. Someone who left the group keeps
        # their row, so a debt never disappears from view.
        everyone = {**dict.fromkeys(members, Decimal("0")), **balances}
        return GroupBalances(everyone, simplify_debts(balances))

    # --- questions ------------------------------------------------------------

    def ask(self, user_id: int, group_id: int, question: str) -> str:
        members = self._members_for(user_id, group_id)
        question = question.strip()
        if not question:
            raise ValueError("question must not be blank")
        name = members[user_id].name
        group = self.groups.get_by_id(group_id).name
        # Lets the SQL model resolve "I"/"me"/"my" and "this group". "user"
        # and "name" are deliberate: they are keywords of the users schema
        # item, so retrieval puts the Users table in the prompt.
        note = (
            f'(Asked by the user named {name}, in the group named "{group}"; '
            f'"I", "me" and "my" mean the user named {name}.)'
        )
        return self.answer_question(f"{question}\n{note}", user_id)

    # --- helpers --------------------------------------------------------------

    def _save(
        self,
        members: dict[int, User],
        group_id: int,
        description: str,
        total: Decimal,
        payer_id: int,
        shares: dict[int, Decimal],
        split_type: str,
        spent_on: date | None,
        merchant: str | None,
    ) -> Expense:
        if not description.strip():
            raise ValueError("description must not be blank")
        # ValueError, not NotAMemberError: the requester is allowed here, but
        # the form names someone who isn't in the group.
        if payer_id not in members:
            raise ValueError("payer must be a member of the group")
        _check_people(members, shares)

        return self.expenses.create_expense(
            group_id=group_id,
            description=description.strip(),
            payments=[ExpensePayment(user_id=payer_id, amount=total)],
            splits=[
                ExpenseSplit(user_id=sharer_id, split_type=split_type, amount_owed=share)
                for sharer_id, share in shares.items()
            ],
            spent_on=spent_on,
            merchant=(merchant or "").strip() or None,
        )


def _check_people(members: dict[int, User], shares: dict[int, Decimal]) -> None:
    # The keys of shares are everyone being charged, however many items they
    # were spread across. The ids come from the browser, so anyone could send
    # a stranger's id.
    if not shares.keys() <= members.keys():
        raise ValueError("everyone sharing must be a member of the group")


def _clean_name(name: str, label: str) -> str:
    name = (name or "").strip()
    if not name:
        raise ValueError(f"{label} must not be blank")
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"{label} must be at most {MAX_NAME_LENGTH} characters")
    return name


def _clean_email(email: str) -> str:
    # Lowercased so "Priya@X.com" and "priya@x.com" are one account (the
    # UNIQUE constraint on Users.email is case-sensitive).
    email = (email or "").strip().lower()
    local, at, domain = email.partition("@")
    if not (local and at and "." in domain) or " " in email:
        raise ValueError("enter a valid email address")
    return email
