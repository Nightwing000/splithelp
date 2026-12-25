"""The read-only role is granted columns, not whole tables.

The validator checks column names, but SELECT * names none, so it would
return excluded columns. Column grants make PostgreSQL refuse it instead.
No database needed: a fake cursor records the statements.
"""
import re

from scripts.setup_read_only_role import _configure_privileges
from sql_validation import ALLOWED_COLUMNS

COLUMN_GRANT = re.compile(r'GRANT SELECT \(([^)]*)\) ON "public"\."(\w+)" TO "splitter_readonly"')


class RecordingCursor:
    def __init__(self):
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement.as_string(None))


def _statements():
    cur = RecordingCursor()
    _configure_privileges(cur)
    return cur.statements


def test_grants_exactly_the_allowed_columns():
    granted = {}
    for statement in _statements():
        match = COLUMN_GRANT.fullmatch(statement)
        if match:
            granted[match[2]] = set(re.findall(r'"(\w+)"', match[1]))

    assert granted == ALLOWED_COLUMNS


def test_never_grants_select_on_a_whole_table():
    assert not [s for s in _statements() if s.startswith("GRANT SELECT ON")]


def test_old_table_grants_are_revoked_before_granting_columns():
    # A leftover table-wide grant would override the narrower column grants.
    statements = _statements()
    revoke = next(i for i, s in enumerate(statements) if s.startswith("REVOKE ALL ON ALL TABLES"))
    grants = [i for i, s in enumerate(statements) if s.startswith("GRANT SELECT")]

    assert grants and revoke < min(grants)


def test_every_allowed_table_has_a_row_policy():
    # A table without a policy would show every group's rows.
    from scripts.setup_read_only_role import ROW_POLICIES, _configure_row_level_security

    cur = RecordingCursor()
    _configure_row_level_security(cur)

    assert set(ROW_POLICIES) == set(ALLOWED_COLUMNS)
    for table in ALLOWED_COLUMNS:
        assert f'ALTER TABLE "public"."{table}" ENABLE ROW LEVEL SECURITY' in cur.statements
        assert any(
            s.startswith(f'CREATE POLICY "readonly_own_groups" ON "public"."{table}" FOR SELECT TO "splitter_readonly"')
            for s in cur.statements
        )
