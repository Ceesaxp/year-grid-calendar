"""Tests for MaxBodySizeMiddleware (pure ASGI request-size cap)."""

import anyio
import pytest
from fastapi.testclient import TestClient

import web.app as web_app
from conftest import assert_security_headers


class Recorder:
    """Downstream ASGI app that drains the body and records what it saw."""

    def __init__(self):
        self.called = False
        self.received = b""

    async def __call__(self, scope, receive, send):
        self.called = True
        while True:
            message = await receive()
            self.received += message.get("body", b"")
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


def run(middleware, chunks, headers=()):
    sent = []
    queue = list(chunks)

    async def receive():
        body = queue.pop(0)
        return {"type": "http.request", "body": body, "more_body": bool(queue)}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/generate",
             "headers": [(k.encode(), v.encode()) for k, v in headers]}
    anyio.run(middleware, scope, receive, send)
    return sent


def status_of(sent):
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def headers_of(sent):
    start = next(m for m in sent if m["type"] == "http.response.start")
    return {k.decode(): v.decode() for k, v in start["headers"]}


def test_should_reject_declared_content_length_over_cap_without_calling_app():
    downstream = Recorder()
    sent = run(web_app.MaxBodySizeMiddleware(downstream, max_bytes=10), [b"x"],
               headers=[("content-length", "11")])
    assert status_of(sent) == 413
    assert downstream.called is False
    assert headers_of(sent).get("connection") == "close"


def test_should_pass_body_within_cap():
    downstream = Recorder()
    sent = run(web_app.MaxBodySizeMiddleware(downstream, max_bytes=10),
               [b"abc", b"defg"])
    assert status_of(sent) == 200
    assert downstream.received == b"abcdefg"


def test_should_reject_streamed_body_once_cap_exceeded():
    downstream = Recorder()
    sent = run(web_app.MaxBodySizeMiddleware(downstream, max_bytes=10),
               [b"aaaa", b"bbbb", b"cccc", b"dddd"])
    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert [m["status"] for m in starts] == [413]
    assert headers_of(sent).get("connection") == "close"
    assert downstream.received == b"aaaabbbb"  # never handed bytes past the cap


def test_should_reject_malformed_content_length():
    sent = run(web_app.MaxBodySizeMiddleware(Recorder(), max_bytes=10), [b""],
               headers=[("content-length", "abc")])
    assert status_of(sent) == 400


def test_should_default_cap_to_file_limit_plus_multipart_overhead():
    assert web_app.MAX_REQUEST_BYTES == web_app.MAX_FILE_SIZE + 64 * 1024


# --- through the real app -----------------------------------------------------


@pytest.fixture
def render_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(web_app, "create_calendar_pdf",
                        lambda *a, **k: calls.append(a))
    return calls


def test_should_answer_413_with_security_headers_for_large_content_length(
    render_calls,
):
    with TestClient(web_app.app) as client:
        response = client.post(
            "/generate",
            content=b"year=2026",
            headers={"content-type": "application/x-www-form-urlencoded",
                     "content-length": str(web_app.MAX_REQUEST_BYTES + 1)},
        )
    assert response.status_code == 413
    assert_security_headers(response)
    assert render_calls == []


def test_should_answer_413_for_oversized_chunked_form_body(render_calls):
    def body():
        yield b"year=2026&title="
        for _ in range(20):
            yield b"x" * (64 * 1024)

    with TestClient(web_app.app) as client:
        response = client.post(
            "/generate",
            content=body(),
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
    assert "content-length" not in response.request.headers  # streamed path
    assert response.status_code == 413
    assert_security_headers(response)
    assert render_calls == []
