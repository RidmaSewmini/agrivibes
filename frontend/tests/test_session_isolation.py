"""Targeted regression tests for anonymous session identity isolation in the frontend."""

import json

import httpx

from api.client import AgriVibeClient
from api.models import ChatReply
from handlers import chat as chat_handlers
from handlers import conversations


def _mock_reply(thread_id: str = "t-1") -> dict:
    return {
        "thread_id": thread_id,
        "message": "Hi",
        "answer": "Which field do you mean?",
        "tools_called": [],
        "requirements": None,
        "findings": {},
    }


def test_lesson2_client_sends_per_session_user_id_instead_of_hardcoded_default():
    seen_users: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_users.append(body["user_id"])
        return httpx.Response(200, json=_mock_reply(thread_id=body["thread_id"] or "new-thread"))

    client = AgriVibeClient("http://test", transport=httpx.MockTransport(handler), lesson2_user_id="farmer-001")
    client.chat("Hello", None, user_id="anon-session-aaa")
    client.chat("Hello", None, user_id="anon-session-bbb")
    assert seen_users == ["anon-session-aaa", "anon-session-bbb"]


def test_chat_handler_forwards_session_id_and_fresh_clears_thread_id(monkeypatch):
    captured: list[tuple[str, str | None, str | None]] = []

    class FakeClient:
        def chat(self, message: str, thread_id: str | None = None, user_id: str | None = None) -> ChatReply:
            captured.append((message, thread_id, user_id))
            return ChatReply.model_validate(_mock_reply(thread_id=thread_id or f"thread-{len(captured)}"))

        def list_threads(self):
            return []

    monkeypatch.setattr("api.client.agrivibe", FakeClient())

    _, tid1, _, _, _ = chat_handlers.answer("Q1", None, [], session_id="anon-111")
    _, tid2, _, _, _ = chat_handlers.answer("Q2", tid1, [], session_id="anon-111")
    _, fresh_tid, fresh_turns, _, _ = conversations.fresh()
    _, tid3, _, _, _ = chat_handlers.answer("Q3", fresh_tid, fresh_turns, session_id="anon-222")

    assert tid1 == tid2
    assert fresh_tid is None
    assert tid3 != tid1
    assert captured == [
        ("Q1", None, "anon-111"),
        ("Q2", tid1, "anon-111"),
        ("Q3", None, "anon-222"),
    ]


def test_app_new_session_id_generates_unique_unpredictable_ids():
    import app

    ids = {app.new_session_id() for _ in range(20)}
    assert len(ids) == 20
    assert all(sid.startswith("anon-") and len(sid) == 37 for sid in ids)
