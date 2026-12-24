"""Integration tests for auth, eval token contract, rate limiting, and profile API."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import get_db
from app.core.models import ApiToken, Base, User
from app.core.security import hash_token
from app.main import create_app


@pytest.fixture
def client_and_session(tmp_path: Path):
    db_file = tmp_path / "test_auth.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    app = create_app()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    yield client, session_factory
    app.dependency_overrides.clear()
    engine.dispose()


def test_signup_login_me_logout_flow(client_and_session) -> None:
    client, session_factory = client_and_session

    # Signup normalizes email & allergens and stores hashed password + hashed token
    signup_res = client.post(
        "/api/auth/signup",
        json={
            "email": "Alice@Example.com",
            "password": "strong-password-123",
            "full_name": "Alice",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["Peanuts", "milk"],
            "default_budget": 450,
        },
    )
    assert signup_res.status_code == 201
    data = signup_res.json()
    token = data["token"]
    assert data["user"]["email"] == "alice@example.com"
    assert data["user"]["allergens"] == ["dairy", "peanut"]
    assert "password_hash" not in data["user"]
    assert data["user"]["lat"] is not None

    with session_factory() as db:
        db_token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
        assert db_token is not None
        assert db_token.token_hash != token
        db_user = db.scalar(select(User).where(User.email == "alice@example.com"))
        assert db_user is not None
        assert db_user.password_hash.startswith("$argon2")

    # Duplicate signup returns 409
    dup = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "another-password-123",
        },
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Valid login issues a fresh token
    login_res = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "strong-password-123"},
    )
    assert login_res.status_code == 200
    login_token = login_res.json()["token"]
    assert login_token != token

    # /me works with bearer token and rejects missing/invalid tokens
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer bogus"}).status_code == 401
    me_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "alice@example.com"

    # Logout revokes only the presented token
    out_res = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert out_res.status_code == 204
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    )
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {login_token}"}).status_code
        == 200
    )


def test_expired_token_rejected(client_and_session) -> None:
    client, session_factory = client_and_session
    res = client.post(
        "/api/auth/signup",
        json={"email": "exp@example.com", "password": "password-12345"},
    )
    token = res.json()["token"]

    with session_factory() as db:
        record = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
        record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()

    check = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert check.status_code == 401


def test_eval_token_always_creates_fresh_user(client_and_session) -> None:
    client, _session_factory = client_and_session
    payload = {
        "diet": "jain",
        "allergens": ["peanut"],
        "city": "Mumbai",
        "budget": 600,
    }
    r1 = client.post("/api/eval/token", json=payload)
    r2 = client.post("/api/eval/token", json=payload)
    assert r1.status_code == 201 and r2.status_code == 201
    t1, t2 = r1.json()["token"], r2.json()["token"]
    assert list(r1.json().keys()) == ["token"]
    assert t1 != t2

    u1 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {t1}"}).json()
    u2 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {t2}"}).json()
    assert u1["id"] != u2["id"]
    assert u1["is_eval_user"] is True
    assert u1["diet"] == "jain"
    assert u1["allergens"] == ["peanut"]
    assert u1["city"] == "Mumbai"
    assert u1["default_budget"] == 600


def test_profile_get_patch_and_forbids_user_id_injection(client_and_session) -> None:
    client, _session_factory = client_and_session
    res = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["soy"], "city": "Bengaluru", "budget": 500},
    )
    headers = {"Authorization": f"Bearer {res.json()['token']}"}

    get_res = client.get("/api/profile", headers=headers)
    assert get_res.status_code == 200
    assert get_res.json()["city"] == "Bengaluru"

    # Rejects unknown fields like user_id or is_eval_user
    bad_patch = client.patch(
        "/api/profile",
        headers=headers,
        json={"user_id": "someone-else", "diet": "nonveg"},
    )
    assert bad_patch.status_code == 422

    # Updates allowed fields cleanly and normalizes allergens
    ok_patch = client.patch(
        "/api/profile",
        headers=headers,
        json={
            "address": "12 MG Road",
            "city": "Pune",
            "allergens": ["Tree Nuts", "dairy"],
            "default_budget": 800,
        },
    )
    assert ok_patch.status_code == 200
    body = ok_patch.json()
    assert body["address"] == "12 MG Road"
    assert body["city"] == "Pune"
    assert body["allergens"] == ["dairy", "tree_nut"]
    assert body["default_budget"] == 800


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"city": None},
        {"diet": None},
        {"allergens": None},
        {"default_budget": None},
    ],
)
def test_profile_patch_rejects_null_for_non_nullable_fields(
    client_and_session, bad_payload: dict
) -> None:
    client, _session_factory = client_and_session
    res = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["soy"], "city": "Bengaluru", "budget": 500},
    )
    headers = {"Authorization": f"Bearer {res.json()['token']}"}

    patch_res = client.patch("/api/profile", headers=headers, json=bad_payload)
    assert patch_res.status_code == 422

    # Profile remains unchanged after rejected patch
    me = client.get("/api/profile", headers=headers).json()
    assert me["city"] == "Bengaluru"
    assert me["diet"] == "veg"
    assert me["allergens"] == ["soy"]
    assert me["default_budget"] == 500


def test_profile_patch_allows_null_for_optional_text_fields(client_and_session) -> None:
    client, _session_factory = client_and_session
    res = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["soy"], "city": "Bengaluru", "budget": 500},
    )
    headers = {"Authorization": f"Bearer {res.json()['token']}"}

    patch_res = client.patch(
        "/api/profile",
        headers=headers,
        json={"full_name": None, "address": None},
    )
    assert patch_res.status_code == 200
    body = patch_res.json()
    assert body["full_name"] is None
    assert body["address"] is None
    assert body["city"] == "Bengaluru"


def test_rate_limiting_on_eval_and_login(client_and_session, monkeypatch) -> None:
    client, _session_factory = client_and_session
    settings = get_settings()
    monkeypatch.setattr(settings, "eval_token_rate_limit_per_min", 2)
    monkeypatch.setattr(settings, "auth_login_rate_limit_per_min", 2)

    payload = {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 400}
    assert client.post("/api/eval/token", json=payload).status_code == 201
    assert client.post("/api/eval/token", json=payload).status_code == 201
    assert client.post("/api/eval/token", json=payload).status_code == 429

    login_payload = {"email": "nobody@example.com", "password": "wrong"}
    assert client.post("/api/auth/login", json=login_payload).status_code == 401
    assert client.post("/api/auth/login", json=login_payload).status_code == 401
    assert client.post("/api/auth/login", json=login_payload).status_code == 429
