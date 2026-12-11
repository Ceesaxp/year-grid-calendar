"""Live-uvicorn tests: behaviour only visible on the wire.

An oversized streamed body must end the connection.

Without "Connection: close" on the 413, uvicorn keeps the keep-alive connection
open and silently reads and discards the rest of the body for ever.
"""

import socket
import threading
import time

import pytest
import uvicorn

import web.app as web_app


@pytest.fixture
def live_server():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(web_app.app, log_level="warning", lifespan="off", ws="none",
                            access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]},
                              daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started:
        if time.monotonic() > deadline:
            pytest.fail("uvicorn did not start")
        time.sleep(0.02)
    yield port
    server.should_exit = True
    thread.join(timeout=5)
    sock.close()


def test_should_close_connection_after_streamed_413(live_server):
    conn = socket.create_connection(("127.0.0.1", live_server), timeout=5)
    conn.sendall(
        b"POST /generate HTTP/1.1\r\nHost: test\r\n"
        b"Content-Type: application/x-www-form-urlencoded\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
    )
    chunk = b"x" * 65536
    frame = b"%x\r\n" % len(chunk) + chunk + b"\r\n"
    conn.setblocking(False)

    response = b""
    closed_at = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            conn.send(frame)  # keep streaming like an abusive client
        except (BlockingIOError, InterruptedError):
            pass
        except (BrokenPipeError, ConnectionResetError):
            closed_at = time.monotonic()
            break
        try:
            data = conn.recv(65536)
        except (BlockingIOError, InterruptedError):
            time.sleep(0.005)
            continue
        except ConnectionResetError:
            closed_at = time.monotonic()
            break
        if not data:
            closed_at = time.monotonic()
            break
        if not response:
            first_byte_at = time.monotonic()
        response += data
    conn.close()

    assert response.startswith(b"HTTP/1.1 413"), response[:200]
    assert b"connection: close" in response.lower()
    assert closed_at is not None, "server kept the connection open after the 413"
    assert closed_at - first_byte_at < 2.0


def test_head_sends_headers_and_no_body_over_the_wire(live_server):
    conn = socket.create_connection(("127.0.0.1", live_server), timeout=5)
    conn.sendall(b"HEAD / HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n")
    response = b""
    while chunk := conn.recv(65536):
        response += chunk
    conn.close()
    head, _, body = response.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200"), head[:200]
    assert b"content-length: " in head.lower()
    assert body == b""
