"""Live-uvicorn tests: behaviour only visible on the wire.

HEAD must send no body bytes (TestClient strips HEAD bodies itself, so only a
real server shows this), and Cache-Control must follow the path uvicorn
decodes. An oversized streamed body must end the connection.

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


# How much the client may still push after the 413 arrives before it sees the
# close. A server that closes stops reading, so this is capped by the loopback
# socket buffers; a server that drains instead would accept
# it all. Counting bytes rather than seconds keeps the check independent of
# CPU load.
MAX_BYTES_SENT_AFTER_413 = 64 * 1024 * 1024
STREAM_DEADLINE_SECONDS = 60  # only reached if the server never closes


def drain(conn: socket.socket) -> tuple[bytes, bool]:
    """Read what is left on a connection the peer has closed.

    Returns the bytes read and whether the read ended in EOF or a reset. The
    server closes with our unread body in its buffer, so its kernel answers
    with RST; data that arrived before the RST is still readable, then recv
    raises ECONNRESET.
    """
    conn.setblocking(True)
    conn.settimeout(5)
    data = b""
    try:
        while chunk := conn.recv(65536):
            data += chunk
    except ConnectionResetError:
        pass
    except TimeoutError:
        return data, False
    return data, True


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
    closed = False
    sent_after_response = 0
    deadline = time.monotonic() + STREAM_DEADLINE_SECONDS
    while time.monotonic() < deadline and sent_after_response <= MAX_BYTES_SENT_AFTER_413:
        try:
            sent = conn.send(frame)  # keep streaming like an abusive client
            if response:
                sent_after_response += sent
        except (BlockingIOError, InterruptedError):
            pass
        except (BrokenPipeError, ConnectionResetError):
            # The close can surface on send before we have read the 413 that
            # preceded it; that response is still in our receive buffer.
            rest, closed = drain(conn)
            response += rest
            break
        try:
            data = conn.recv(65536)
        except (BlockingIOError, InterruptedError):
            time.sleep(0.005)
            continue
        except ConnectionResetError:
            closed = True
            break
        if not data:
            closed = True
            break
        response += data
    conn.close()

    assert response.startswith(b"HTTP/1.1 413"), response[:200]
    assert b"connection: close" in response.lower()
    assert closed, (
        f"server kept the connection open after the 413 "
        f"({sent_after_response} body bytes accepted after it)"
    )


def raw_request(port: int, method: str, path: str) -> tuple[bytes, bytes]:
    """Send one HTTP/1.1 request with Connection: close; return the raw head
    and everything the server sent after it, exactly as it came off the wire."""
    conn = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn.sendall(f"{method} {path} HTTP/1.1\r\nHost: test\r\n"
                 "Connection: close\r\n\r\n".encode())
    response = b""
    while chunk := conn.recv(65536):
        response += chunk
    conn.close()
    head, _, body = response.partition(b"\r\n\r\n")
    return head, body


def header(head: bytes, name: bytes) -> bytes | None:
    for line in head.split(b"\r\n")[1:]:
        key, _, value = line.partition(b":")
        if key.strip().lower() == name:
            return value.strip()
    return None


@pytest.mark.parametrize("path", ["/", "/robots.txt", "/sitemap.xml", "/health"])
def test_head_sends_get_length_and_no_body_over_the_wire(live_server, path):
    get_head, get_body = raw_request(live_server, "GET", path)
    assert get_head.startswith(b"HTTP/1.1 200"), get_head[:200]
    assert get_body, "GET returned an empty body"

    head, body = raw_request(live_server, "HEAD", path)
    assert head.startswith(b"HTTP/1.1 200"), head[:200]
    assert body == b"", body[:200]
    assert header(head, b"content-length") == str(len(get_body)).encode(), head


@pytest.mark.parametrize("path", ["/static/fonts/../app.js", "/static/fonts/..%2fapp.js"])
def test_dot_dot_out_of_fonts_is_not_cached_as_immutable_over_the_wire(live_server, path):
    head, _ = raw_request(live_server, "GET", path)
    cache_control = header(head, b"cache-control")
    assert cache_control in (None, b"public, max-age=86400"), head
