from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import sqlite

from app.services.message_service import is_room_message, list_messages


class FakeSession:
    def __init__(self, value):
        self.value = value

    async def scalar(self, _statement):
        return self.value


class PagingSession:
    def __init__(self, cursor, rows):
        self.cursor = cursor
        self.rows = rows
        self.cursor_statement = None
        self.page_statement = None

    async def scalar(self, statement):
        self.cursor_statement = statement
        return self.cursor

    async def scalars(self, statement):
        self.page_statement = statement
        return self

    def all(self):
        return self.rows


@pytest.mark.asyncio
async def test_receipt_scope_requires_message_in_requested_room():
    assert await is_room_message(FakeSession("message-1"), "message-1", "room-1")
    assert not await is_room_message(FakeSession(None), "message-1", "room-2")


@pytest.mark.asyncio
async def test_history_cursor_is_room_scoped_and_stable_for_timestamp_ties():
    timestamp = datetime(2026, 12, 15, tzinfo=timezone.utc)
    session = PagingSession(
        SimpleNamespace(id="cursor-id", created_at=timestamp),
        [SimpleNamespace(id="older-2"), SimpleNamespace(id="older-1")],
    )

    await list_messages(session, "room-1", limit=2, before="cursor-id")

    cursor_sql = str(
        session.cursor_statement.compile(
            dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    page_sql = str(
        session.page_statement.compile(
            dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "messages.room_id = 'room-1'" in cursor_sql
    assert "messages.created_at <" in page_sql
    assert "messages.created_at =" in page_sql
    assert "messages.id < 'cursor-id'" in page_sql
    assert "ORDER BY messages.created_at DESC, messages.id DESC" in page_sql


@pytest.mark.asyncio
async def test_history_ignores_cursor_from_another_room():
    session = PagingSession(
        None,
        [SimpleNamespace(id="first")],
    )

    messages, next_cursor = await list_messages(
        session, "room-1", limit=1, before="foreign-cursor"
    )

    assert [message.id for message in messages] == ["first"]
    assert next_cursor is None
    cursor_sql = str(
        session.cursor_statement.compile(
            dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "messages.room_id = 'room-1'" in cursor_sql


@pytest.mark.asyncio
async def test_history_cursor_points_to_oldest_returned_message():
    session = PagingSession(
        SimpleNamespace(
            id="cursor-id", created_at=datetime(2026, 12, 15, tzinfo=timezone.utc)
        ),
        [
            SimpleNamespace(id="newest"),
            SimpleNamespace(id="oldest-returned"),
            SimpleNamespace(id="lookahead"),
        ],
    )

    messages, next_cursor = await list_messages(
        session, "room-1", limit=2, before="cursor-id"
    )

    assert [message.id for message in messages] == ["oldest-returned", "newest"]
    assert next_cursor == "oldest-returned"
