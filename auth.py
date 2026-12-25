"""Google sign-in: verify the ID token, then find or create the app user.

The browser gets an ID token from Google Identity Services and posts it to
the API. Only a token signed by Google for our client id is accepted.
"""
from __future__ import annotations

from dataclasses import dataclass

from repositories.user_repository import User


class SignInError(Exception):
    """Sign-in refused; the message is safe to show to the user."""


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str  # Google's permanent account id
    email: str
    email_verified: bool
    name: str


def verify_google_token(credential: str, client_id: str) -> GoogleIdentity:
    """Check the token's signature, expiry, issuer and audience with Google's keys.

    The audience check matters: without it, a token Google issued to some
    other website could be replayed here to sign in as that person.
    """
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(credential, google_requests.Request(), client_id)
    except ValueError as exc:  # bad signature, expired, wrong audience or issuer
        raise SignInError("Google sign-in failed. Please try again.") from exc
    return GoogleIdentity(
        sub=claims["sub"],
        email=claims.get("email", ""),
        email_verified=bool(claims.get("email_verified")),
        name=claims.get("name") or claims.get("email", "").partition("@")[0],
    )


def sign_in(users, identity: GoogleIdentity) -> User:
    """Return the app user for a verified Google identity.

    1. Known Google account (google_sub): that user.
    2. Otherwise, a user with this email who has no Google account yet, for
       example someone a friend added to a group by email: link it.
    3. Otherwise, a brand-new user.

    Matching on email happens once; after that only google_sub is used, so
    a recycled email address can't take over an existing account.
    """
    user = users.get_by_google_sub(identity.sub)
    if user is None:
        # An unverified email could belong to someone else, so it must never
        # be used to find (and take over) an existing account.
        if not identity.email_verified:
            raise SignInError("Your Google account's email address isn't verified.")
        email = identity.email.strip().lower()
        # Members without an email store NULL. An empty string would be a
        # real value, so a second one would break the UNIQUE constraint.
        if not email:
            raise SignInError("Your Google account didn't share an email address.")
        user = users.get_by_email(email)
        if user is None:
            user = users.create(identity.name.strip()[:100] or email, email)
        linked = users.link_google_sub(user.id, identity.sub)
        # False can also mean a second tab signing in at the same moment
        # linked this same Google account first; that one is fine.
        if not linked and users.get_by_google_sub(identity.sub) != user:
            raise SignInError(
                "This email is already linked to a different Google account."
            )
    if user.deleted_at is not None:
        raise SignInError("This account has been deleted.")
    return user
