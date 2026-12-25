"""FastAPI JSON backend for the SplitHelp web app.

Run (after `npm run build` in web/, this also serves the app itself):
    uvicorn api:create_production_app --factory --port 8000

Routes are thin: they read the session, call ExpenseService, and turn its
results into JSON. All rules live in the service, so they are tested
without HTTP. Money goes over JSON as strings ("372.00"), never numbers:
JavaScript numbers are floats.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Callable, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from auth import GoogleIdentity, SignInError, sign_in
from expense_service import ExpenseService, NotAMemberError
from repositories.user_repository import User
from response_formatting import format_value
from splitting import LineItem

PROJECT_ROOT = Path(__file__).resolve().parent
WEB_DIST = PROJECT_ROOT / "web" / "dist"
SESSION_DAYS = 14
SETTLEMENT_PREFIX = "Settlement:"


@dataclass
class Settings:
    session_secret: str
    google_client_id: str = ""
    # Lets you sign in by email without Google. Local development only:
    # anyone who can reach the server could sign in as anyone.
    dev_login: bool = False
    # Browsers only send a Secure cookie over HTTPS; off for localhost.
    https_only: bool = False


# --- request bodies -------------------------------------------------------------


class GoogleSignIn(BaseModel):
    credential: str


class DevSignIn(BaseModel):
    email: str


class NewGroup(BaseModel):
    name: str


class NewMember(BaseModel):
    # Both optional: no email means they can't sign in; neither means a
    # numbered member ("Member 4").
    name: str = ""
    email: Optional[str] = None


class NumberedMembers(BaseModel):
    count: int


class Item(BaseModel):
    # The name is only for the form; the database stores per-person shares.
    name: str = ""
    price: Decimal
    user_ids: list[int]


class Split(BaseModel):
    total: Decimal
    mode: Literal["equal", "items"]
    sharer_ids: list[int] = Field(default_factory=list)
    items: list[Item] = Field(default_factory=list)


class NewExpense(Split):
    description: str
    payer_id: int
    # Optional[...], not "X | None": pydantic evaluates these annotations,
    # and Python 3.9 can't.
    spent_on: Optional[date] = None
    merchant: Optional[str] = None


class NewSettlement(BaseModel):
    recipient_id: int
    amount: Decimal


class Question(BaseModel):
    question: str


# --- JSON shapes ----------------------------------------------------------------


def _money(amount: Decimal) -> str:
    return format_value(amount)


def _user_json(user: User) -> dict:
    return {"id": user.id, "name": user.name, "email": user.email}


def _shares_json(shares: dict[int, Decimal]) -> list[dict]:
    return [{"user_id": user_id, "amount": _money(amount)} for user_id, amount in shares.items()]


def _expense_json(expense) -> dict:
    return {
        "id": expense.id,
        "description": expense.description,
        "spent_on": expense.spent_on.isoformat() if expense.spent_on else None,
        "merchant": expense.merchant,
        "total": _money(sum((p.amount for p in expense.payments), Decimal("0"))),
        "paid": [{"user_id": p.user_id, "amount": _money(p.amount)} for p in expense.payments],
        "shares": [{"user_id": s.user_id, "amount": _money(s.amount_owed)} for s in expense.splits],
        "is_settlement": expense.description.startswith(SETTLEMENT_PREFIX),
    }


def _line_items(items: list[Item]) -> list[LineItem]:
    return [LineItem(item.price, item.user_ids) for item in items]


# --- the app --------------------------------------------------------------------


def create_app(
    service: ExpenseService,
    users,
    verify_google_token: Callable[[str], GoogleIdentity],
    settings: Settings,
    lifespan=None,
) -> FastAPI:
    app = FastAPI(title="SplitHelp", lifespan=lifespan)
    # Signed (not encrypted) cookie holding {"user_id": ...}: the browser can
    # read it but can't change it without the secret. httpOnly keeps page
    # scripts away from it; SameSite=Lax stops other sites' forms from
    # sending it with a POST.
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie="splithelp_session",
        max_age=SESSION_DAYS * 24 * 60 * 60,
        same_site="lax",
        https_only=settings.https_only,
    )

    @app.exception_handler(NotAMemberError)
    async def not_a_member(_request, _exc):
        # 404, not 403: a stranger shouldn't learn which group ids exist.
        return JSONResponse({"detail": "Group not found."}, status_code=404)

    @app.exception_handler(ValueError)
    async def bad_input(_request, exc):
        # Service and splitting messages are written to be shown to users.
        return JSONResponse({"detail": str(exc)}, status_code=400)

    def current_user(request: Request) -> User:
        user_id = request.session.get("user_id")
        user = users.get_by_id(user_id) if isinstance(user_id, int) else None
        if user is None or user.deleted_at is not None:
            request.session.clear()
            raise HTTPException(status_code=401, detail="Please sign in.")
        return user

    def start_session(request: Request, user: User) -> dict:
        # A fresh session on every sign-in, so nothing from before carries over.
        request.session.clear()
        request.session["user_id"] = user.id
        return _user_json(user)

    # --- sign-in ---------------------------------------------------------------

    @app.get("/api/config")
    def config():
        return {"google_client_id": settings.google_client_id, "dev_login": settings.dev_login}

    @app.post("/api/auth/google")
    def google_sign_in(body: GoogleSignIn, request: Request):
        try:
            user = sign_in(users, verify_google_token(body.credential))
        except SignInError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        return start_session(request, user)

    @app.post("/api/auth/dev")
    def dev_sign_in(body: DevSignIn, request: Request):
        if not settings.dev_login:
            raise HTTPException(status_code=404, detail="Not found.")
        user = users.get_by_email(body.email.strip().lower())
        if user is None or user.deleted_at is not None:
            raise HTTPException(status_code=401, detail="No user has that email.")
        return start_session(request, user)

    @app.post("/api/auth/logout")
    def logout(request: Request):
        request.session.clear()
        return {"ok": True}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)):
        return _user_json(user)

    # --- groups ----------------------------------------------------------------

    @app.get("/api/groups")
    def list_groups(user: User = Depends(current_user)):
        return [{"id": g.id, "name": g.name} for g in service.list_groups(user.id)]

    @app.post("/api/groups", status_code=201)
    def create_group(body: NewGroup, user: User = Depends(current_user)):
        group = service.create_group(user.id, body.name)
        return {"id": group.id, "name": group.name}

    @app.get("/api/groups/{group_id}")
    def group_details(group_id: int, user: User = Depends(current_user)):
        group, members = service.group_details(user.id, group_id)
        return {"id": group.id, "name": group.name, "members": [_user_json(m) for m in members]}

    @app.post("/api/groups/{group_id}/members", status_code=201)
    def add_member(group_id: int, body: NewMember, user: User = Depends(current_user)):
        return _user_json(service.add_member(user.id, group_id, body.name, body.email))

    @app.post("/api/groups/{group_id}/members/numbered", status_code=201)
    def add_numbered_members(group_id: int, body: NumberedMembers, user: User = Depends(current_user)):
        return [_user_json(m) for m in service.add_numbered_members(user.id, group_id, body.count)]

    # --- expenses ----------------------------------------------------------------

    @app.get("/api/groups/{group_id}/expenses")
    def list_expenses(group_id: int, user: User = Depends(current_user)):
        return [_expense_json(e) for e in service.list_expenses(user.id, group_id)]

    @app.post("/api/groups/{group_id}/expenses/preview")
    def preview(group_id: int, body: Split, user: User = Depends(current_user)):
        # The browser shows these instead of computing shares itself, so the
        # preview can never disagree with what is saved.
        if body.mode == "equal":
            shares = service.preview_equal_shares(user.id, group_id, body.total, body.sharer_ids)
        else:
            shares = service.preview_itemized_shares(
                user.id, group_id, body.total, _line_items(body.items)
            )
        return {"shares": _shares_json(shares)}

    @app.post("/api/groups/{group_id}/expenses", status_code=201)
    def add_expense(group_id: int, body: NewExpense, user: User = Depends(current_user)):
        common = dict(
            user_id=user.id,
            group_id=group_id,
            description=body.description,
            total=body.total,
            payer_id=body.payer_id,
            spent_on=body.spent_on,
            merchant=body.merchant,
        )
        if body.mode == "equal":
            expense = service.add_equal_expense(sharer_ids=body.sharer_ids, **common)
        else:
            expense = service.add_itemized_expense(items=_line_items(body.items), **common)
        return _expense_json(expense)

    @app.post("/api/groups/{group_id}/settlements", status_code=201)
    def settle(group_id: int, body: NewSettlement, user: User = Depends(current_user)):
        return _expense_json(service.settle(user.id, group_id, body.recipient_id, body.amount))

    @app.get("/api/groups/{group_id}/balances")
    def balances(group_id: int, user: User = Depends(current_user)):
        result = service.balances(user.id, group_id)
        return {
            "balances": [
                {"user_id": user_id, "amount": _money(amount)}
                for user_id, amount in result.balances.items()
            ],
            "suggested_payments": [
                {"from_id": t.payer_id, "to_id": t.payee_id, "amount": _money(t.amount)}
                for t in result.suggested_payments
            ],
        }

    @app.post("/api/groups/{group_id}/ask")
    def ask(group_id: int, body: Question, user: User = Depends(current_user)):
        return {"answer": service.ask(user.id, group_id, body.question)}

    # The built React app, if present, so one server runs everything.
    if WEB_DIST.is_dir():
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")

    return app


def create_production_app() -> FastAPI:
    """Wire real pools, repositories, Gemini and Google from .env."""
    from dotenv import load_dotenv
    from psycopg_pool import ConnectionPool

    from auth import verify_google_token
    from nl_to_sql import ENV_PATH, get_read_only_pool
    from repositories.expense_repository import ExpenseRepository
    from repositories.group_repository import GroupRepository
    from repositories.user_repository import UserRepository
    from response_formatting import answer

    load_dotenv(dotenv_path=ENV_PATH)
    secret = os.environ.get("SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError(
            "Set SESSION_SECRET in .env to a long random value, e.g. the output of "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    settings = Settings(
        session_secret=secret,
        google_client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
        dev_login=os.environ.get("SPLITHELP_DEV_LOGIN", "").lower() == "true",
        https_only=os.environ.get("SPLITHELP_HTTPS", "").lower() == "true",
    )

    write_pool = ConnectionPool(
        f"host={os.environ.get('POSTGRES_HOST', '127.0.0.1')} "
        f"port={os.environ.get('POSTGRES_PORT', '5432')} dbname=expense_splitter "
        f"user={os.environ.get('POSTGRES_ADMIN_USER', 'splitter_user')} "
        f"password={os.environ.get('POSTGRES_ADMIN_PASSWORD', 'devpassword')}",
        open=True,
    )
    # Questions only ever use the SELECT-only role, with row-level security.
    read_pool = get_read_only_pool()

    @asynccontextmanager
    async def lifespan(_app):
        yield
        write_pool.close()
        read_pool.close()

    users = UserRepository(write_pool)
    service = ExpenseService(
        groups=GroupRepository(write_pool),
        expenses=ExpenseRepository(write_pool),
        answer_question=lambda question, user_id: answer(read_pool, question, user_id),
        users=users,
    )

    def verify(credential: str) -> GoogleIdentity:
        if not settings.google_client_id:
            raise SignInError("Google sign-in isn't set up: GOOGLE_CLIENT_ID is missing.")
        return verify_google_token(credential, settings.google_client_id)

    return create_app(service, users, verify, settings, lifespan=lifespan)
