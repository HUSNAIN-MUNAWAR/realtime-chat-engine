from types import SimpleNamespace

import pytest

from app.ml.risk_model import ModelArtifactError, NaiveBayesRiskScorer
from app.realtime.manager import ConnectionManager
from app.realtime import ws
from app.realtime.protocol import ClientEvent
from app.services.message_service import MessageScopeError, create_message
from app.security.jwt import token_subject


class SessionContext:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def get(self, *_):
        return self.value

    async def scalar(self, *_):
        return self.value


class FakeWebSocket:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)


class FailingWebSocket:
    async def accept(self):
        return None

    async def send_json(self, _message):
        raise ws.WebSocketDisconnect()


def test_token_subject_rejects_missing_and_non_string_subjects():
    assert token_subject(None) is None
    assert token_subject({}) is None
    assert token_subject({"sub": 123}) is None
    assert token_subject({"sub": ""}) is None
    assert token_subject({"sub": "user-1"}) == "user-1"


@pytest.mark.asyncio
async def test_websocket_auth_rejects_invalid_and_inactive_users(monkeypatch):
    monkeypatch.setattr(ws, "decode_token", lambda _: {"sub": 123})
    assert await ws.authenticate_ws("token") is None

    inactive = SimpleNamespace(id="user-1", is_active=False)
    monkeypatch.setattr(ws, "decode_token", lambda _: {"sub": "user-1"})
    monkeypatch.setattr(ws, "AsyncSessionLocal", lambda: SessionContext(inactive))
    assert await ws.authenticate_ws("token") is None

    active = SimpleNamespace(id="user-1", is_active=True)
    monkeypatch.setattr(ws, "AsyncSessionLocal", lambda: SessionContext(active))
    assert await ws.authenticate_ws("token") is active


@pytest.mark.asyncio
async def test_websocket_initial_send_failure_cleans_up_connection(monkeypatch):
    local_manager = ConnectionManager()
    user = SimpleNamespace(id="user-1", username="alice", role="user")

    async def authenticate(_token):
        return user

    async def no_presence_update(*_args):
        return None

    async def no_publish(*_args):
        return None

    monkeypatch.setattr(ws, "manager", local_manager)
    monkeypatch.setattr(ws, "authenticate_ws", authenticate)
    monkeypatch.setattr(ws, "update_presence", no_presence_update)
    monkeypatch.setattr(ws, "publish_event", no_publish)

    await ws.websocket_endpoint(FailingWebSocket(), token="token")

    assert local_manager.connections == {}


@pytest.mark.asyncio
async def test_typing_requires_room_membership(monkeypatch):
    socket = FakeWebSocket()
    published = []
    monkeypatch.setattr(ws, "AsyncSessionLocal", lambda: SessionContext(None))

    async def publish(target, event):
        published.append((target, event))

    monkeypatch.setattr(
        ws,
        "publish_event",
        publish,
    )
    user = SimpleNamespace(id="user-1", username="alice")

    await ws.handle_event(
        ClientEvent(
            type="typing.start",
            request_id="req-1",
            payload={"room_id": "room-1"},
        ),
        user,
        "connection-1",
        socket,
        None,
    )

    assert socket.messages[0]["payload"]["detail"] == "You are not a room member"
    assert published == []


@pytest.mark.asyncio
async def test_cross_room_idempotency_key_is_rejected(monkeypatch):
    socket = FakeWebSocket()
    monkeypatch.setattr(ws, "AsyncSessionLocal", lambda: SessionContext("member"))

    async def no_existing(*args):
        return None

    async def existing_in_other_room(*args):
        return SimpleNamespace(id="message-in-other-room")

    monkeypatch.setattr(ws, "get_message_by_client_id", no_existing)
    monkeypatch.setattr(ws, "get_message_by_client_id_any_room", existing_in_other_room)
    user = SimpleNamespace(id="user-1", username="alice")

    await ws.handle_event(
        ClientEvent(
            type="message.send",
            request_id="req-1",
            payload={
                "room_id": "room-2",
                "content": "reused key",
                "client_message_id": "client-1",
            },
        ),
        user,
        "connection-1",
        socket,
        None,
    )

    assert socket.messages[0]["payload"]["detail"] == (
        "client_message_id already used in another room"
    )


@pytest.mark.asyncio
async def test_create_message_rejects_parent_from_another_room():
    with pytest.raises(
        MessageScopeError, match="Thread parent does not belong to the requested room"
    ):
        await create_message(
            SessionContext(None),
            "room-2",
            "user-1",
            "client-1",
            "reply",
            "parent-in-room-1",
            {
                "score": 0.01,
                "label": "clean",
                "model_version": "nb-risk-v1",
                "latency_ms": 1.0,
            },
        )


def test_missing_or_corrupt_model_is_explicit(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(ModelArtifactError, match="missing"):
        NaiveBayesRiskScorer(str(missing))

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("not-json", encoding="utf-8")
    with pytest.raises(ModelArtifactError, match="corrupt"):
        NaiveBayesRiskScorer(str(corrupt))
