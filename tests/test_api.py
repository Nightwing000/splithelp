"""HTTP layer: sessions, status codes and JSON shapes. Rules are tested in
test_expense_service.py; Google is faked, so no network or client id."""
import pytest
from fastapi.testclient import TestClient

from api import Settings, create_app
from auth import GoogleIdentity, SignInError
from expense_service import ExpenseService
from tests.fakes import MemoryExpenses, MemoryGroups, MemoryUsers

SECRET = "test-secret-" + "x" * 32


def fake_verify(credential):
    # "good-<name>" is a valid token for <name>@example.com.
    if not credential.startswith("good-"):
        raise SignInError("Google sign-in failed. Please try again.")
    name = credential.removeprefix("good-")
    return GoogleIdentity(f"sub-{name}", f"{name}@example.com", True, name.title())


@pytest.fixture
def world():
    users = MemoryUsers()
    asked = []
    service = ExpenseService(
        groups=MemoryGroups(users),
        expenses=MemoryExpenses(),
        answer_question=lambda question, user_id: asked.append((question, user_id)) or "Alex owes ₹10.00.",
        users=users,
    )
    return users, service, asked


def make_client(world, dev_login=False):
    users, service, _ = world
    return TestClient(create_app(service, users, fake_verify, Settings(SECRET, "client-id", dev_login)))


@pytest.fixture
def client(world):
    return make_client(world)


def signed_in(world, name):
    client = make_client(world)
    assert client.post("/api/auth/google", json={"credential": f"good-{name}"}).status_code == 200
    return client


@pytest.fixture
def goa(world):
    """Ishan's group with Alex and Priya; returns (ishan client, group id, ids)."""
    ishan = signed_in(world, "ishan")
    group_id = ishan.post("/api/groups", json={"name": "Goa Trip"}).json()["id"]
    alex = ishan.post(f"/api/groups/{group_id}/members", json={"name": "Alex", "email": "alex@example.com"}).json()
    priya = ishan.post(f"/api/groups/{group_id}/members", json={"name": "Priya", "email": "priya@example.com"}).json()
    me = ishan.get("/api/me").json()
    return ishan, group_id, {"ishan": me["id"], "alex": alex["id"], "priya": priya["id"]}


# --- sign-in -------------------------------------------------------------------


def test_config_tells_the_browser_how_to_sign_in(client):
    assert client.get("/api/config").json() == {"google_client_id": "client-id", "dev_login": False}


def test_everything_needs_a_session(client):
    for method, path in [("get", "/api/me"), ("get", "/api/groups"), ("get", "/api/groups/1/balances")]:
        assert getattr(client, method)(path).status_code == 401


def test_google_sign_in_sets_an_http_only_session_cookie(client):
    response = client.post("/api/auth/google", json={"credential": "good-ishan"})

    assert response.json()["email"] == "ishan@example.com"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert client.get("/api/me").json()["name"] == "Ishan"


def test_bad_token_is_refused(client):
    response = client.post("/api/auth/google", json={"credential": "forged"})

    assert response.status_code == 401
    assert client.get("/api/me").status_code == 401


def test_logout_ends_the_session(world):
    client = signed_in(world, "ishan")

    client.post("/api/auth/logout")

    assert client.get("/api/me").status_code == 401


def test_tampered_cookie_is_rejected(world):
    client = signed_in(world, "ishan")
    value = client.cookies.get("splithelp_session")
    client.cookies.clear()
    client.cookies.set("splithelp_session", value[:-4] + "AAAA")

    assert client.get("/api/me").status_code == 401


def test_dev_login_is_off_by_default(world, client):
    world[0].create("Ishan", "ishan@example.com")

    assert client.post("/api/auth/dev", json={"email": "ishan@example.com"}).status_code == 404


def test_dev_login_signs_in_an_existing_user_when_enabled(world):
    world[0].create("Ishan", "ishan@example.com")
    client = make_client(world, dev_login=True)

    assert client.post("/api/auth/dev", json={"email": "nobody@example.com"}).status_code == 401
    assert client.post("/api/auth/dev", json={"email": " Ishan@example.com "}).status_code == 200
    assert client.get("/api/me").json()["name"] == "Ishan"


# --- groups ------------------------------------------------------------------------


def test_group_details_and_list(goa):
    ishan, group_id, _ = goa

    assert ishan.get("/api/groups").json() == [{"id": group_id, "name": "Goa Trip"}]
    names = [m["name"] for m in ishan.get(f"/api/groups/{group_id}").json()["members"]]
    assert names == ["Alex", "Ishan", "Priya"]


def test_strangers_get_404_not_403(world, goa):
    _, group_id, _ = goa
    stranger = signed_in(world, "sam")

    for path in ["", "/expenses", "/balances"]:
        assert stranger.get(f"/api/groups/{group_id}{path}").status_code == 404
    assert stranger.get("/api/groups/999").status_code == 404


def test_invalid_input_is_a_400_with_a_readable_message(goa):
    ishan, group_id, _ = goa

    response = ishan.post("/api/groups", json={"name": "   "})

    assert response.status_code == 400
    assert response.json()["detail"] == "group name must not be blank"


def test_added_member_can_sign_in_and_sees_the_group(world, goa):
    _, group_id, _ = goa
    alex = signed_in(world, "alex")

    assert alex.get("/api/groups").json() == [{"id": group_id, "name": "Goa Trip"}]


# --- expenses ------------------------------------------------------------------------


def test_equal_expense_round_trip_uses_money_strings(goa):
    ishan, group_id, ids = goa

    response = ishan.post(
        f"/api/groups/{group_id}/expenses",
        json={
            "description": "Taxi",
            "total": "100.00",
            "payer_id": ids["alex"],
            "mode": "equal",
            "sharer_ids": [ids["ishan"], ids["alex"], ids["priya"]],
            "spent_on": "2026-11-08",
            "merchant": "City Cabs",
        },
    )

    assert response.status_code == 201
    listed = ishan.get(f"/api/groups/{group_id}/expenses").json()
    assert listed == [
        {
            "id": 1,
            "description": "Taxi",
            "spent_on": "2026-11-08",
            "merchant": "City Cabs",
            "total": "100.00",
            "paid": [{"user_id": ids["alex"], "amount": "100.00"}],
            "shares": [
                {"user_id": ids["ishan"], "amount": "33.34"},
                {"user_id": ids["alex"], "amount": "33.33"},
                {"user_id": ids["priya"], "amount": "33.33"},
            ],
            "is_settlement": False,
        }
    ]


def test_itemized_preview_matches_what_is_saved(goa):
    ishan, group_id, ids = goa
    body = {
        "total": "31.00",
        "mode": "items",
        "items": [
            {"name": "Burger", "price": "10.00", "user_ids": [ids["ishan"]]},
            {"name": "Fries", "price": "20.00", "user_ids": [ids["alex"]]},
        ],
    }

    preview = ishan.post(f"/api/groups/{group_id}/expenses/preview", json=body).json()["shares"]
    saved = ishan.post(
        f"/api/groups/{group_id}/expenses",
        json={**body, "description": "Kried", "payer_id": ids["ishan"]},
    ).json()["shares"]

    assert preview == saved == [
        {"user_id": ids["ishan"], "amount": "10.33"},
        {"user_id": ids["alex"], "amount": "20.67"},
    ]


def test_sharing_with_a_non_member_is_a_400(world, goa):
    ishan, group_id, ids = goa
    world[0].create("Sam", "sam@example.com")  # exists, not in the group

    response = ishan.post(
        f"/api/groups/{group_id}/expenses",
        json={"description": "x", "total": "10", "payer_id": ids["ishan"], "mode": "equal", "sharer_ids": [4]},
    )

    assert response.status_code == 400


def test_malformed_body_is_a_422(goa):
    ishan, group_id, _ = goa

    response = ishan.post(f"/api/groups/{group_id}/expenses", json={"total": "lots"})

    assert response.status_code == 422


# --- balances, settling, questions ---------------------------------------------------


def test_balances_and_settling_up(world, goa):
    ishan, group_id, ids = goa
    ishan.post(
        f"/api/groups/{group_id}/expenses",
        json={"description": "Dinner", "total": "30", "payer_id": ids["ishan"], "mode": "equal",
              "sharer_ids": [ids["ishan"], ids["alex"], ids["priya"]]},
    )

    balances = ishan.get(f"/api/groups/{group_id}/balances").json()
    assert {b["user_id"]: b["amount"] for b in balances["balances"]} == {
        ids["ishan"]: "20.00", ids["alex"]: "-10.00", ids["priya"]: "-10.00"
    }
    assert {(p["from_id"], p["amount"]) for p in balances["suggested_payments"]} == {
        (ids["alex"], "10.00"), (ids["priya"], "10.00")
    }

    alex = signed_in(world, "alex")
    settled = alex.post(f"/api/groups/{group_id}/settlements", json={"recipient_id": ids["ishan"], "amount": "10"})
    assert settled.status_code == 201
    assert settled.json()["is_settlement"] is True
    after = {b["user_id"]: b["amount"] for b in alex.get(f"/api/groups/{group_id}/balances").json()["balances"]}
    assert after[ids["alex"]] == "0.00"


def test_question_is_answered_for_the_signed_in_user(world, goa):
    ishan, group_id, ids = goa
    _, _, asked = world

    response = ishan.post(f"/api/groups/{group_id}/ask", json={"question": "Who owes money?"})

    assert response.json() == {"answer": "Alex owes ₹10.00."}
    assert asked[0][1] == ids["ishan"]


def test_members_can_be_added_without_an_email(goa):
    ishan, group_id, _ = goa

    named = ishan.post(f"/api/groups/{group_id}/members", json={"name": "Arnav"})
    numbered = ishan.post(f"/api/groups/{group_id}/members/numbered", json={"count": 2})

    assert named.status_code == 201
    assert named.json()["email"] is None
    assert [m["name"] for m in numbered.json()] == ["Member 1", "Member 2"]
    names = [m["name"] for m in ishan.get(f"/api/groups/{group_id}").json()["members"]]
    assert names == ["Alex", "Arnav", "Ishan", "Member 1", "Member 2", "Priya"]


def test_numbered_member_count_is_checked(goa):
    ishan, group_id, _ = goa

    assert ishan.post(f"/api/groups/{group_id}/members/numbered", json={"count": 0}).status_code == 400
