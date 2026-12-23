"""HTTP routes for authenticated, rate-limited Sarvam AI voice STT & TTS."""

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.modules.auth import service as auth_service
from app.modules.auth.dependencies import get_client_ip, get_current_user
from app.modules.auth.models import User
from app.modules.voice import service
from app.modules.voice.schemas import SpeakRequest, SpeakResponse, TranscribeResponse

router = APIRouter(prefix="/api/voice", tags=["voice"])


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe(
    request: Request,
    file: UploadFile = File(...),
    language_code: str = Form(default="en-IN"),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TranscribeResponse:
    settings = get_settings()
    auth_service.enforce_rate_limit(
        db,
        scope="voice_stt",
        client_ip=get_client_ip(request),
        limit_per_min=settings.voice_rate_limit_per_min,
    )
    db.commit()

    # Read one byte past the limit to reject oversized uploads without buffering the full body.
    audio_bytes = await file.read(service.MAX_AUDIO_BYTES + 1)
    text, detected = await service.transcribe_audio(
        audio_bytes=audio_bytes,
        filename=file.filename or "recording.webm",
        content_type=file.content_type,
        language_code=language_code,
    )
    return TranscribeResponse(text=text, language_code=detected)


@router.post("/speak", response_model=SpeakResponse)
async def speak(
    payload: SpeakRequest,
    request: Request,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SpeakResponse:
    settings = get_settings()
    auth_service.enforce_rate_limit(
        db,
        scope="voice_tts",
        client_ip=get_client_ip(request),
        limit_per_min=settings.voice_rate_limit_per_min,
    )
    db.commit()

    audio_b64 = await service.synthesize_speech(
        text=payload.text,
        language_code=payload.language_code,
    )
    return SpeakResponse(audio_base64=audio_b64)
