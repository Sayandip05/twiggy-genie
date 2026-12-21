"""Per-user scoped in-memory conversation store for Genie multi-turn state."""

import time
import uuid
from dataclasses import dataclass, field

from langchain_core.messages import BaseMessage

from app.agent.guard import PendingPreviewState

SESSION_TTL_SECONDS = 60 * 60 * 2  # 2 hours


@dataclass
class GenieSession:
    session_id: str
    user_id: str
    messages: list[BaseMessage] = field(default_factory=list)
    preview: PendingPreviewState = field(default_factory=PendingPreviewState)
    updated_at: float = field(default_factory=time.time)


_sessions: dict[str, GenieSession] = {}


def _prune_expired() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    expired = [sid for sid, s in _sessions.items() if s.updated_at < cutoff]
    for sid in expired:
        _sessions.pop(sid, None)


def get_or_create_session(user_id: str, session_id: str | None) -> GenieSession:
    """Return existing session ONLY if owned by user_id; otherwise create a fresh one."""
    _prune_expired()
    if session_id:
        existing = _sessions.get(session_id)
        if existing is not None and existing.user_id == user_id:
            existing.updated_at = time.time()
            return existing
    new_id = str(uuid.uuid4())
    session = GenieSession(session_id=new_id, user_id=user_id)
    _sessions[new_id] = session
    return session


def delete_session(user_id: str, session_id: str) -> None:
    existing = _sessions.get(session_id)
    if existing is not None and existing.user_id == user_id:
        _sessions.pop(session_id, None)
