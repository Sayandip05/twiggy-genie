"""Foundation tests: config, security helpers, health endpoint, migrations, and seeding."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.models import Base, Dish, Restaurant, User
from app.core.security import (
    generate_api_token,
    hash_password,
    hash_token,
    verify_password,
    verify_token_hash,
)
from app.main import app
from scripts.seed import seed_catalog

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_health_endpoint() -> None:
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_database_url_normalization() -> None:
    s1 = Settings(database_url="postgres://u:p@host:5432/db")
    s2 = Settings(database_url="postgresql://u:p@host:5432/db")
    s3 = Settings(database_url="postgresql+psycopg://u:p@host:5432/db")
    assert s1.normalized_database_url == "postgresql+psycopg://u:p@host:5432/db"
    assert s2.normalized_database_url == "postgresql+psycopg://u:p@host:5432/db"
    assert s3.normalized_database_url == "postgresql+psycopg://u:p@host:5432/db"


def test_cors_origin_list_strips_spaces_and_trailing_slashes() -> None:
    s = Settings(
        _env_file=None,
        cors_origins=" https://app.example.com/ , http://localhost:5173/// , , / , https://x.io ",
    )
    assert s.cors_origin_list == [
        "https://app.example.com",
        "http://localhost:5173",
        "https://x.io",
    ]


def test_argon2_password_and_token_hashing() -> None:
    pw_hash = hash_password("s3cret-pass")
    assert pw_hash.startswith("$argon2")
    assert verify_password("s3cret-pass", pw_hash) is True
    assert verify_password("wrong-pass", pw_hash) is False

    token = generate_api_token()
    digest = hash_token(token)
    assert token != digest
    assert len(digest) == 64
    assert verify_token_hash(token, digest) is True
    assert verify_token_hash("tampered", digest) is False


def test_alembic_upgrade_downgrade_and_seed_idempotent(tmp_path: Path) -> None:
    db_file = tmp_path / "test_migration.db"
    db_url = f"sqlite:///{db_file}"

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    session_factory = sessionmaker(bind=engine)

    with session_factory() as session:
        r_count, d_count = seed_catalog(session)
        assert r_count == 120
        assert d_count == 3000

        # Re-run to verify idempotency
        r_count_2, d_count_2 = seed_catalog(session)
        assert r_count_2 == 120
        assert d_count_2 == 3000

        assert session.scalar(select(func.count(Restaurant.id))) == 120
        assert session.scalar(select(func.count(Dish.id))) == 3000

        # Fixed seed IDs referenced by contract tests.
        r1 = session.get(Restaurant, "R001")
        d1 = session.get(Dish, "D0001")
        assert r1 is not None and r1.city == "Bengaluru"
        assert d1 is not None and d1.restaurant_id == "R001"

        # Closed restaurants exist in dataset
        closed_count = session.scalar(
            select(func.count(Restaurant.id)).where(Restaurant.is_open.is_(False))
        )
        assert closed_count == 9

    command.downgrade(cfg, "base")
    engine.dispose()


def test_user_diet_check_constraint() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    with session_factory() as session:
        session.add(
            User(
                email="bad@example.com",
                password_hash=hash_password("pass12345"),
                diet="keto",  # invalid
                city="Bengaluru",
                allergens=[],
                default_budget=500,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
