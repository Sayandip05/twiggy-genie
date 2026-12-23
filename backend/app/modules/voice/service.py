"""Sarvam AI STT (saaras:v4) and TTS (bulbul:v4-flash) service wrapper.

Keeps SARVAM_API_KEY strictly server-side, validates upload size & MIME type,
and maps upstream errors cleanly to AppError responses.
"""

import httpx

from app.core.config import get_settings
from app.core.errors import AppError

SARVAM_BASE_URL = "https://api.sarvam.ai"
MAX_AUDIO_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_AUDIO_TYPES: frozenset[str] = frozenset(
    {
        "audio/webm",
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/mpeg",
        "audio/mp3",
        "audio/ogg",
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
    }
)


def _require_sarvam_key() -> str:
    key = get_settings().sarvam_api_key.strip()
    if not key:
        raise AppError(
            "Voice service is not configured (missing SARVAM_API_KEY).",
            error_code="voice_unavailable",
            status_code=503,
        )
    return key


def _clean_mime(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


async def transcribe_audio(
    *,
    audio_bytes: bytes,
    filename: str,
    content_type: str | None,
    language_code: str = "en-IN",
) -> tuple[str, str]:
    """Validate uploaded audio and transcribe via Sarvam AI speech-to-text."""
    mime = _clean_mime(content_type)
    if mime not in ALLOWED_AUDIO_TYPES:
        raise AppError(
            f"Unsupported audio format '{mime or 'unknown'}'. Use webm, wav, mp3, ogg, or m4a.",
            error_code="invalid_audio_type",
            status_code=422,
        )
    if not audio_bytes:
        raise AppError("Audio file is empty.", error_code="empty_audio", status_code=422)
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise AppError(
            "Audio file exceeds the 5 MB limit.",
            error_code="audio_too_large",
            status_code=422,
        )

    settings = get_settings()
    key = _require_sarvam_key()

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            res = await client.post(
                f"{SARVAM_BASE_URL}/speech-to-text",
                headers={"api-subscription-key": key},
                files={"file": (filename or "recording.webm", audio_bytes, mime)},
                data={
                    "model": settings.sarvam_stt_model,
                    "language_code": language_code,
                },
            )
    except httpx.HTTPError as exc:
        raise AppError(
            "Could not reach voice transcription service.",
            error_code="voice_upstream_error",
            status_code=502,
        ) from exc

    if res.status_code != 200:
        raise AppError(
            "Voice transcription failed. Please try again.",
            error_code="voice_upstream_error",
            status_code=502,
        )

    payload = res.json()
    transcript = str(payload.get("transcript") or "").strip()
    detected = str(payload.get("language_code") or language_code)
    return transcript, detected


async def synthesize_speech(*, text: str, language_code: str = "en-IN") -> str:
    """Convert short assistant text into WAV audio (base64) via Sarvam AI TTS."""
    cleaned = text.strip()
    if not cleaned:
        raise AppError("Text cannot be empty.", error_code="empty_text", status_code=422)

    settings = get_settings()
    key = _require_sarvam_key()

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            res = await client.post(
                f"{SARVAM_BASE_URL}/text-to-speech",
                headers={
                    "api-subscription-key": key,
                    "Content-Type": "application/json",
                },
                json={
                    "text": cleaned,
                    "language_code": language_code,
                    "model": settings.sarvam_tts_model,
                    "speaker": settings.sarvam_tts_speaker,
                },
            )
    except httpx.HTTPError as exc:
        raise AppError(
            "Could not reach voice synthesis service.",
            error_code="voice_upstream_error",
            status_code=502,
        ) from exc

    if res.status_code != 200:
        raise AppError(
            "Voice synthesis failed. Please try again.",
            error_code="voice_upstream_error",
            status_code=502,
        )

    audios = res.json().get("audios") or []
    if not audios or not isinstance(audios[0], str):
        raise AppError(
            "Voice service returned no audio.",
            error_code="voice_upstream_error",
            status_code=502,
        )
    return audios[0]
