"""Per-user scoped in-memory session store with read-only archiving for completed chats.

Each new order starts in a fresh session with empty LangGraph history and a clean
PendingPreviewState. Archived/completed sessions are kept strictly as plain display
records (no tool transcripts, no confirmation IDs) and can never accept new messages.
"""

import time
import uuid
from dataclasses import dataclass, field

from langchain_core.messages import BaseMessage

from app.agent.guard import PendingPreviewState

SESSION_TTL_SECONDS = 60 * 60 * 2  # 2 hours


@dataclass
class DisplayMessage:
    role: str
    content: str
    timestamp: float = field(default_factory=time.time)


@dataclass
class GenieSession:
    session_id: str
    user_id: str
    messages: list[BaseMessage] = field(default_factory=list)
    display_messages: list[DisplayMessage] = field(default_factory=list)
    preview: PendingPreviewState = field(default_factory=PendingPreviewState)
    title: str = "New chat"
    read_only: bool = False
    order_placed: bool = False
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


_sessions: dict[str, GenieSession] = {}


def _prune_expired() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    expired = [sid for sid, s in _sessions.items() if s.updated_at < cutoff]
    for sid in expired:
        _sessions.pop(sid, None)


def get_session(user_id: str, session_id: str) -> GenieSession | None:
    """Return a session strictly if owned by user_id."""
    _prune_expired()
    existing = _sessions.get(session_id)
    if existing is not None and existing.user_id == user_id:
        return existing
    return None


def get_or_create_session(user_id: str, session_id: str | None) -> GenieSession:
    """Return existing active session owned by user_id; otherwise create a fresh one."""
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


def record_display_turn(session: GenieSession, user_text: str, assistant_text: str) -> None:
    """Save plain user/assistant display text for read-only history viewing."""
    if not session.display_messages and user_text.strip():
        snippet = user_text.strip()
        session.title = snippet if len(snippet) <= 48 else snippet[:45].rstrip() + "…"
    session.display_messages.append(DisplayMessage(role="user", content=user_text))
    if assistant_text:
        session.display_messages.append(DisplayMessage(role="assistant", content=assistant_text))
    session.updated_at = time.time()


def mark_session_read_only(session: GenieSession, *, order_placed: bool = False) -> None:
    """Seal a session as read-only and wipe LLM transcript & confirmation gate state."""
    session.read_only = True
    if order_placed:
        session.order_placed = True
    # Drop raw LangGraph/tool transcript and any confirmation state immediately.
    session.messages = []
    session.preview.clear()
    session.updated_at = time.time()


def archive_session(user_id: str, session_id: str) -> GenieSession | None:
    """Archive a user-owned session as read-only (keeping display text only)."""
    session = get_session(user_id, session_id)
    if session is None:
        return None
    if not session.display_messages:
        _sessions.pop(session_id, None)
        return None
    mark_session_read_only(session)
    return session


def list_read_only_sessions(user_id: str) -> list[GenieSession]:
    """Return read-only past sessions belonging to user_id, newest first."""
    _prune_expired()
    rows = [
        s
        for s in _sessions.values()
        if s.user_id == user_id and s.read_only and s.display_messages
    ]
    rows.sort(key=lambda s: s.updated_at, reverse=True)
    return rows


def active_session_ids(user_id: str) -> set[str]:
    """Return IDs of currently live, writable in-memory sessions for user_id."""
    _prune_expired()
    return {
        s.session_id
        for s in _sessions.values()
        if s.user_id == user_id and not s.read_only
    }


def delete_session(user_id: str, session_id: str) -> None:
    existing = _sessions.get(session_id)
    if existing is not None and existing.user_id == user_id:
        _sessions.pop(session_id, None)
