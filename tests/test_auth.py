import pytest

from auth import GoogleIdentity, SignInError, sign_in
from tests.fakes import MemoryUsers


def identity(sub="sub-1", email="priya@example.com", verified=True, name="Priya"):
    return GoogleIdentity(sub=sub, email=email, email_verified=verified, name=name)


def test_first_sign_in_creates_and_links_a_user():
    users = MemoryUsers()

    user = sign_in(users, identity())

    assert (user.name, user.email) == ("Priya", "priya@example.com")
    assert users.get_by_google_sub("sub-1") == user


def test_later_sign_ins_find_the_user_by_google_sub_even_if_email_changed():
    users = MemoryUsers()
    first = sign_in(users, identity())

    assert sign_in(users, identity(email="priya.new@example.com")) == first


def test_person_added_by_email_is_linked_at_first_sign_in():
    users = MemoryUsers()
    added = users.create("Priya", "priya@example.com")

    assert sign_in(users, identity(email="Priya@Example.com")) == added
    assert users.get_by_google_sub("sub-1") == added


def test_recycled_email_cannot_take_over_a_linked_account():
    # The email now belongs to a different Google account (new sub).
    users = MemoryUsers()
    sign_in(users, identity(sub="old-owner"))

    with pytest.raises(SignInError, match="different Google account"):
        sign_in(users, identity(sub="new-owner"))


def test_unverified_email_is_never_used_to_find_an_account():
    users = MemoryUsers()
    users.create("Priya", "priya@example.com")

    with pytest.raises(SignInError, match="verified"):
        sign_in(users, identity(verified=False))
    assert users.google == {}


def test_deleted_account_cannot_sign_in():
    users = MemoryUsers()
    user = sign_in(users, identity())
    users.rows[user.id].deleted_at = "2026-12-01"

    with pytest.raises(SignInError, match="deleted"):
        sign_in(users, identity())


def test_google_account_without_an_email_is_refused():
    users = MemoryUsers()

    with pytest.raises(SignInError, match="email"):
        sign_in(users, identity(email="  "))
    assert users.rows == {}
