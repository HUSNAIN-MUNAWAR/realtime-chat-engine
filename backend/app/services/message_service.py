from sqlalchemy import Select, and_, desc, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import (
    Message,
    MessageDeliveryReceipt,
    MessageReadReceipt,
    MessageRiskScore,
    Room,
    RoomMembership,
    Workspace,
)


class MessageScopeError(ValueError):
    """Raised when a message reference crosses a room boundary."""


async def is_member(session: AsyncSession, room_id: str, user_id: str) -> bool:
    return bool(
        await session.scalar(
            select(RoomMembership.id).where(
                RoomMembership.room_id == room_id, RoomMembership.user_id == user_id
            )
        )
    )


async def is_workspace_member(
    session: AsyncSession, workspace_id: str, user_id: str
) -> bool:
    """Check workspace ownership or membership in one of its rooms."""
    return bool(
        await session.scalar(
            select(Workspace.id)
            .outerjoin(Room, Room.workspace_id == Workspace.id)
            .outerjoin(RoomMembership, RoomMembership.room_id == Room.id)
            .where(
                Workspace.id == workspace_id,
                or_(Workspace.owner_id == user_id, RoomMembership.user_id == user_id),
            )
            .limit(1)
        )
    )


async def get_message_by_client_id(
    session: AsyncSession, sender_id: str, room_id: str, client_message_id: str
) -> Message | None:
    """Find an idempotent message only inside the requested user/room scope."""
    return await session.scalar(
        select(Message).where(
            Message.sender_id == sender_id,
            Message.room_id == room_id,
            Message.client_message_id == client_message_id,
        )
    )


async def get_message_by_client_id_any_room(
    session: AsyncSession, sender_id: str, client_message_id: str
) -> Message | None:
    """Find a key collision in another room so it can be rejected explicitly."""
    return await session.scalar(
        select(Message).where(
            Message.sender_id == sender_id,
            Message.client_message_id == client_message_id,
        )
    )


async def get_message_in_room(
    session: AsyncSession, message_id: str, room_id: str
) -> Message | None:
    return await session.scalar(
        select(Message).where(Message.id == message_id, Message.room_id == room_id)
    )


async def is_room_message(session: AsyncSession, message_id: str, room_id: str) -> bool:
    """Check both message existence and room ownership before recording a receipt."""
    return bool(
        await session.scalar(
            select(Message.id).where(
                Message.id == message_id, Message.room_id == room_id
            )
        )
    )


async def create_message(
    session: AsyncSession,
    room_id: str,
    sender_id: str,
    client_message_id: str,
    content: str,
    parent_message_id: str | None,
    risk: dict,
) -> Message:
    if parent_message_id and not await is_room_message(
        session, parent_message_id, room_id
    ):
        raise MessageScopeError("Thread parent does not belong to the requested room")
    message = Message(
        room_id=room_id,
        sender_id=sender_id,
        client_message_id=client_message_id,
        content=content,
        parent_message_id=parent_message_id,
        risk_score=risk["score"],
        risk_label=risk["label"],
    )
    session.add(message)
    await session.flush()
    session.add(
        MessageRiskScore(
            message_id=message.id,
            score=risk["score"],
            label=risk["label"],
            model_version=risk["model_version"],
            latency_ms=risk["latency_ms"],
        )
    )
    await session.commit()
    await session.refresh(message)
    return message


async def add_delivery_receipt(
    session: AsyncSession, message_id: str, user_id: str
) -> None:
    await session.execute(
        pg_insert(MessageDeliveryReceipt)
        .values(message_id=message_id, user_id=user_id)
        .on_conflict_do_nothing(index_elements=["message_id", "user_id"])
    )
    await session.commit()


async def add_read_receipt(
    session: AsyncSession, message_id: str, user_id: str
) -> None:
    await session.execute(
        pg_insert(MessageReadReceipt)
        .values(message_id=message_id, user_id=user_id)
        .on_conflict_do_nothing(index_elements=["message_id", "user_id"])
    )
    await session.commit()


def message_to_event(message: Message, sender_username: str | None = None) -> dict:
    return {
        "id": message.id,
        "room_id": message.room_id,
        "sender_id": message.sender_id,
        "sender_username": sender_username,
        "client_message_id": message.client_message_id,
        "content": message.content,
        "parent_message_id": message.parent_message_id,
        "risk_score": message.risk_score,
        "risk_label": message.risk_label,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


async def list_messages(
    session: AsyncSession, room_id: str, limit: int = 50, before: str | None = None
) -> tuple[list[Message], str | None]:
    stmt: Select = select(Message).where(Message.room_id == room_id)
    if before:
        cursor = await session.scalar(
            select(Message).where(Message.id == before, Message.room_id == room_id)
        )
        if cursor:
            stmt = stmt.where(
                or_(
                    Message.created_at < cursor.created_at,
                    and_(
                        Message.created_at == cursor.created_at,
                        Message.id < cursor.id,
                    ),
                )
            )
    stmt = stmt.order_by(desc(Message.created_at), desc(Message.id)).limit(limit + 1)
    rows = list((await session.scalars(stmt)).all())
    next_cursor = rows[limit - 1].id if len(rows) > limit else None
    return list(reversed(rows[:limit])), next_cursor


async def message_counts(session: AsyncSession) -> dict:
    total = await session.scalar(select(func.count(Message.id))) or 0
    risky = (
        await session.scalar(
            select(func.count(Message.id)).where(Message.risk_score >= 0.7)
        )
        or 0
    )
    return {"total_messages": total, "risky_messages": risky}
