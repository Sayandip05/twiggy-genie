"""Database persistence for user-scoped, display-only chat history records."""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.agent.models import ChatMessageRecord, ChatSessionRecord


def _utcnow() -> datetime:
    return datetime.now(UTC)


def save_display_turn(
    db: Session,
    *,
    session_id: str,
    user_id: str,
    title: str,
    user_text: str,
    assistant_text: str,
    read_only: bool = False,
    order_placed: bool = False,
) -> ChatSessionRecord | None:
    """Append plain user/assistant display text for a user-owned session."""
    now = _utcnow()
    record = db.get(ChatSessionRecord, session_id)
    if record is not None and record.user_id != user_id:
        return None
    if record is None:
        record = ChatSessionRecord(
            id=session_id,
            user_id=user_id,
            title=title[:120] or "New chat",
            order_placed=order_placed,
            read_only=read_only,
            created_at=now,
            updated_at=now,
        )
        db.add(record)
        db.flush()
    else:
        if not record.title or record.title == "New chat":
            record.title = title[:120] or "New chat"
        if read_only:
            record.read_only = True
        if order_placed:
            record.order_placed = True
        record.updated_at = now
        db.add(record)

    db.add(
        ChatMessageRecord(
            session_id=record.id,
            role="user",
            content=user_text,
            created_at=now,
        )
    )
    if assistant_text:
        db.add(
            ChatMessageRecord(
                session_id=record.id,
                role="assistant",
                content=assistant_text,
                created_at=now,
            )
        )
    db.commit()
    return record


def get_session_record(
    db: Session,
    *,
    session_id: str,
    user_id: str,
) -> ChatSessionRecord | None:
    stmt = (
        select(ChatSessionRecord)
        .options(selectinload(ChatSessionRecord.messages))
        .where(ChatSessionRecord.id == session_id, ChatSessionRecord.user_id == user_id)
    )
    return db.scalar(stmt)


def get_session_meta(
    db: Session,
    *,
    session_id: str,
    user_id: str,
) -> ChatSessionRecord | None:
    stmt = select(ChatSessionRecord).where(
        ChatSessionRecord.id == session_id,
        ChatSessionRecord.user_id == user_id,
    )
    return db.scalar(stmt)


def mark_db_session_read_only(
    db: Session,
    *,
    session_id: str,
    user_id: str,
) -> ChatSessionRecord | None:
    record = get_session_meta(db, session_id=session_id, user_id=user_id)
    if record is None:
        return None
    record.read_only = True
    record.updated_at = _utcnow()
    db.add(record)
    db.commit()
    return record


def list_history_sessions(
    db: Session,
    *,
    user_id: str,
    exclude_ids: set[str] | None = None,
    limit: int = 50,
) -> list[tuple[ChatSessionRecord, int]]:
    """Return user's saved chat sessions with message counts, newest first."""
    msg_count = func.count(ChatMessageRecord.id).label("msg_count")
    stmt = (
        select(ChatSessionRecord, msg_count)
        .join(ChatMessageRecord, ChatMessageRecord.session_id == ChatSessionRecord.id)
        .where(ChatSessionRecord.user_id == user_id)
    )
    if exclude_ids:
        stmt = stmt.where(ChatSessionRecord.id.notin_(sorted(exclude_ids)))
    stmt = (
        stmt.group_by(ChatSessionRecord.id)
        .order_by(ChatSessionRecord.updated_at.desc())
        .limit(limit)
    )
    return [(row[0], int(row[1])) for row in db.execute(stmt).all()]


def delete_db_session(db: Session, *, session_id: str, user_id: str) -> None:
    record = get_session_meta(db, session_id=session_id, user_id=user_id)
    if record is not None:
        db.delete(record)
        db.commit()
