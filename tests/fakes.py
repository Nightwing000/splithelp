"""In-memory repositories with the same methods as repositories/, for tests."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from repositories.expense_repository import Expense
from repositories.group_repository import Group
from repositories.user_repository import User


class MemoryUsers:
    def __init__(self):
        self.rows: dict[int, User] = {}
        self.google: dict[int, str] = {}

    def create(self, name, email):
        if email is not None and any(u.email == email for u in self.rows.values()):
            raise ValueError("duplicate email")  # UNIQUE in the real table
        user = User(len(self.rows) + 1, name, email, None, None)
        self.rows[user.id] = user
        return user

    def get_by_id(self, user_id):
        return self.rows.get(user_id)

    def get_by_email(self, email):
        # = NULL never matches in SQL either.
        return next((u for u in self.rows.values() if email is not None and u.email == email), None)

    def get_by_google_sub(self, sub):
        return next((self.rows[i] for i, s in self.google.items() if s == sub), None)

    def link_google_sub(self, user_id, sub):
        if user_id not in self.rows or user_id in self.google:
            return False
        self.google[user_id] = sub
        return True


class MemoryGroups:
    def __init__(self, users: MemoryUsers):
        self.users = users
        self.rows: dict[int, Group] = {}
        self.members: dict[int, list[int]] = defaultdict(list)

    def create(self, name, created_by_user_id):
        group = Group(len(self.rows) + 1, name, created_by_user_id, None)
        self.rows[group.id] = group
        self.members[group.id].append(created_by_user_id)
        return group

    def get_by_id(self, group_id):
        return self.rows.get(group_id)

    def add_member(self, group_id, user_id):
        self.members[group_id].append(user_id)

    def list_members(self, group_id):
        return [self.users.rows[i] for i in self.members.get(group_id, [])]

    def list_groups_for_user(self, user_id):
        return [g for g in self.rows.values() if user_id in self.members[g.id]]


class MemoryExpenses:
    def __init__(self):
        self.rows: list[Expense] = []

    def create_expense(self, group_id, description, payments, splits, spent_on=None, merchant=None):
        # The database trigger's rule.
        assert sum(p.amount for p in payments) == sum(s.amount_owed for s in splits)
        expense = Expense(
            len(self.rows) + 1, group_id, description, None,
            spent_on or date(2026, 12, 22), merchant, list(payments), list(splits),
        )
        self.rows.append(expense)
        return expense

    def list_expenses_for_group(self, group_id):
        return [e for e in reversed(self.rows) if e.group_id == group_id]

    def get_group_balances(self, group_id):
        balances: dict[int, Decimal] = defaultdict(Decimal)
        for expense in self.list_expenses_for_group(group_id):
            for p in expense.payments:
                balances[p.user_id] += p.amount
            for s in expense.splits:
                balances[s.user_id] -= s.amount_owed
        return dict(balances)
