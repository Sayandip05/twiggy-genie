"""Tests for preference memory, Sarvam AI voice endpoints, and Groq fallback."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.agent.graph import _is_rate_limit_error, build_system_prompt
from app.agent.guard import PendingPreviewState
from app.core.config import get_settings
from app.core.database import get_db
from app.core.models import Base, Dish, Restaurant, User
from app.main import create_app
from scripts.seed import seed_catalog


@pytest.fixture
def env(tmp_path: Path):
    db_file = tmp_path / "test_voice_mem.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        seed_catalog(db)

    app = create_app(enable_mcp=False)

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


def _eval_headers(client: TestClient, *, diet: str = "nonveg", allergens=None) -> dict[str, str]:
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": "Bengaluru", "budget": 500},
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _place_dish(client: TestClient, headers: dict[str, str], dish_id: str) -> str:
    add = client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": 1}, headers=headers)
    assert add.status_code == 200
    conf = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    placed = client.post("/api/orders", json={"confirmation_id": conf}, headers=headers)
    assert placed.status_code == 201
    return placed.json()["id"]


def test_favorites_memory_isolation_cancelled_and_safety(env) -> None:
    client, sf = env
    assert client.get("/api/profile/favorites").status_code == 401

    h_a = _eval_headers(client, diet="nonveg", allergens=[])
    h_b = _eval_headers(client, diet="veg", allergens=[])

    # D0001 = veg no peanut, D0002 = nonveg chicken (both at R001)
    with sf() as db:
        veg_dish = db.get(Dish, "D0001")
        nonveg_dish = db.get(Dish, "D0002")
        assert veg_dish is not None and nonveg_dish is not None
        assert db.get(Restaurant, "R001").is_open is True

    # User A orders D0002 twice, D0001 once, and cancels a second D0001 order
    _place_dish(client, h_a, "D0002")
    _place_dish(client, h_a, "D0002")
    _place_dish(client, h_a, "D0001")
    cancelled_id = _place_dish(client, h_a, "D0001")
    assert client.post(f"/api/orders/{cancelled_id}/cancel", headers=h_a).status_code == 200

    fav_a = client.get("/api/profile/favorites", headers=h_a).json()
    assert fav_a["top_restaurant_id"] == "R001"
    assert [d["dish_id"] for d in fav_a["dishes"]] == ["D0002", "D0001"]
    assert fav_a["dishes"][0]["order_count"] == 2
    assert fav_a["dishes"][1]["order_count"] == 1  # cancelled order excluded

    # User B must not see User A's order history.
    fav_b = client.get("/api/profile/favorites", headers=h_b).json()
    assert fav_b["dishes"] == []

    # Switching to veg filters out previously ordered non-veg dishes.
    client.patch("/api/profile", json={"diet": "veg"}, headers=h_a)
    fav_a_veg = client.get("/api/profile/favorites", headers=h_a).json()
    assert [d["dish_id"] for d in fav_a_veg["dishes"]] == ["D0001"]

    # System prompt helper includes safe favorites cleanly
    with sf() as db:
        user_a = db.scalar(select(User).where(User.diet == "veg"))
        prompt = build_system_prompt(
            user_a,
            PendingPreviewState(),
            favorites_summary="Mysore Masala Dosa at Chaat Hub 1 (1x)",
        )
        assert "Past safe favorites" in prompt
        assert "Mysore Masala Dosa" in prompt


def test_voice_endpoints_auth_validation_and_mocked_sarvam(env, monkeypatch) -> None:
    client, _sf = env
    settings = get_settings()
    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")
    monkeypatch.setattr(settings, "voice_rate_limit_per_min", 20)

    # Requires bearer token
    assert client.post("/api/voice/speak", json={"text": "hello"}).status_code == 401
    assert (
        client.post(
            "/api/voice/transcribe",
            files={"file": ("a.webm", b"abc", "audio/webm")},
        ).status_code
        == 401
    )

    headers = _eval_headers(client)

    # Rejects unsupported audio MIME type
    bad_mime = client.post(
        "/api/voice/transcribe",
        files={"file": ("evil.txt", b"hello", "text/plain")},
        headers=headers,
    )
    assert bad_mime.status_code == 422

    # Rejects oversized TTS text (>500 chars)
    assert (
        client.post("/api/voice/speak", json={"text": "a" * 501}, headers=headers).status_code
        == 422
    )

    # Mocked Sarvam STT & TTS round-trips
    mock_stt_resp = MagicMock(status_code=200)
    mock_stt_resp.json.return_value = {
        "transcript": "ek paneer dosa dena",
        "language_code": "en-IN",
    }
    mock_tts_resp = MagicMock(status_code=200)
    mock_tts_resp.json.return_value = {"audios": ["UklGRg=="]}

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.post.side_effect = [mock_stt_resp, mock_tts_resp]

    with patch("app.modules.voice.service.httpx.AsyncClient", return_value=mock_client):
        stt = client.post(
            "/api/voice/transcribe",
            files={"file": ("rec.webm", b"fake-audio", "audio/webm")},
            data={"language_code": "en-IN"},
            headers=headers,
        )
        assert stt.status_code == 200
        assert stt.json() == {"text": "ek paneer dosa dena", "language_code": "en-IN"}

        tts = client.post(
            "/api/voice/speak",
            json={"text": "Your dosa is ready!", "language_code": "en-IN"},
            headers=headers,
        )
        assert tts.status_code == 200
        assert tts.json() == {"audio_base64": "UklGRg==", "format": "wav"}

    # Missing key fails cleanly with 503
    monkeypatch.setattr(settings, "sarvam_api_key", "")
    assert client.post("/api/voice/speak", json={"text": "hi"}, headers=headers).status_code == 503


def test_voice_rate_limit_and_groq_fallback_detector(env, monkeypatch) -> None:
    client, _sf = env
    settings = get_settings()
    monkeypatch.setattr(settings, "voice_rate_limit_per_min", 1)
    monkeypatch.setattr(settings, "sarvam_api_key", "")
    headers = _eval_headers(client)

    assert client.post("/api/voice/speak", json={"text": "hi"}, headers=headers).status_code == 503
    assert client.post("/api/voice/speak", json={"text": "hi"}, headers=headers).status_code == 429

    assert _is_rate_limit_error(RuntimeError("Error code: 429 rate_limit_exceeded")) is True
    assert _is_rate_limit_error(RuntimeError("invalid json")) is False
