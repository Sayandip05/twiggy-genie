"""Pydantic schemas for Sarvam AI speech-to-text and text-to-speech endpoints."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SupportedLanguage = Literal["en-IN", "hi-IN", "bn-IN", "ta-IN", "te-IN", "kn-IN", "mr-IN"]


class TranscribeResponse(BaseModel):
    text: str
    language_code: str


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=500)
    language_code: SupportedLanguage = "en-IN"


class SpeakResponse(BaseModel):
    audio_base64: str
    format: Literal["wav"] = "wav"
