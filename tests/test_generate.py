"""Tests for POST /generate: rendering, uploads, concurrency and logging."""

import asyncio
import logging
import tempfile
import threading
import time
from datetime import date

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

import web.app as web_app
from conftest import assert_security_headers
from calendar_core import DayEvent, FontSet

FORM = {"year": "2026", "title": "", "font": "Helvetica",
        "bold_font": "Helvetica-Bold", "title_font": "Helvetica-Bold"}


@pytest.fixture
def client():
    with TestClient(web_app.app) as c:
        yield c


@pytest.fixture
def captured(monkeypatch):
    """Replace the renderer with a fake that records its arguments."""
    calls = []

    def fake_render(output, year, title, events, options):
        calls.append({"year": year, "title": title, "events": events, "options": options})
        output.write(b"%PDF-fake")

    monkeypatch.setattr(web_app, "create_calendar_pdf", fake_render)
    return calls


def upload(content: bytes, name: str = "events.txt"):
    return {"events_file": (name, content, "text/plain")}


def test_should_not_import_tempfile():
    assert "tempfile" not in vars(web_app)


def test_should_leave_no_temp_files_behind(client, monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    response = client.post("/generate", data=FORM,
                           files=upload(b"01jan  New Year\n14feb  Valentine\n"))
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert list(tmp_path.iterdir()) == []


def test_should_accept_txt_extension_in_any_case(client):
    response = client.post("/generate", data=FORM,
                           files=upload(b"01jan  New Year\n", name="EVENTS.TXT"))
    assert response.status_code == 200, response.text


def test_should_reject_non_txt_events_file(client):
    response = client.post("/generate", data=FORM,
                           files=upload(b"01jan  New Year\n", name="events.csv"))
    assert response.status_code == 400
    assert response.json()["detail"] == "Events file must be a .txt file"


def test_should_pass_parsed_events_and_render_options_to_renderer(client, captured):
    response = client.post("/generate", data={**FORM, "title": "Family"},
                           files=upload("01jan  New Year\n09may  Победа\n".encode()))
    assert response.status_code == 200
    assert response.content == b"%PDF-fake"
    (call,) = captured
    assert call["events"] == {(1, 1): [DayEvent("New Year")], (5, 9): [DayEvent("Победа")]}
    assert call["title"] == "Family"
    assert isinstance(call["options"].fonts, FontSet)


def test_should_reject_non_utf8_events_file(client, captured):
    response = client.post("/generate", data=FORM, files=upload(b"01jan \xff\xfe bad"))
    assert response.status_code == 400
    assert "UTF-8" in response.json()["detail"]
    assert captured == []


def test_should_reject_events_file_over_one_megabyte(client, captured):
    content = b"a" * (web_app.MAX_FILE_SIZE + 10)
    response = client.post("/generate", data=FORM, files=upload(content))
    assert response.status_code == 400
    assert "too large" in response.json()["detail"]
    assert captured == []


# --- events typed on the page ------------------------------------------------


def test_should_parse_events_typed_in_the_form_with_crlf_line_ends(client, captured):
    typed = "01jan  New Year\r\n10-12jul  Trip\r\n"
    response = client.post("/generate", data={**FORM, "events_text": typed})
    assert response.status_code == 200
    (call,) = captured
    assert call["events"][(1, 1)] == [DayEvent("New Year")]
    assert [e.pos for d in (10, 11, 12) for e in call["events"][(7, d)]] == [
        "start", "mid", "end"]


def test_should_merge_typed_events_before_file_events(client, captured):
    response = client.post("/generate", data={**FORM, "events_text": "01jan  Typed\n"},
                           files=upload(b"01jan  From file\n"))
    assert response.status_code == 200
    assert captured[0]["events"] == {(1, 1): [DayEvent("Typed"), DayEvent("From file")]}


def test_typed_and_file_events_share_one_per_day_cap(client, captured):
    typed = "".join(f"05may  t{i}\n" for i in range(6))
    in_file = "".join(f"05may  f{i}\n" for i in range(6)).encode()
    response = client.post("/generate", data={**FORM, "events_text": typed},
                           files=upload(in_file))
    assert response.status_code == 200
    texts = [e.text for e in captured[0]["events"][(5, 5)]]
    assert texts == [f"t{i}" for i in range(6)] + [f"f{i}" for i in range(4)]
    assert captured[0]["events"].dropped == {(5, 5): 2}


@pytest.mark.parametrize("multipart", [False, True])
def test_should_reject_typed_events_over_the_size_cap_in_utf8_bytes(
    client, captured, monkeypatch, multipart
):
    monkeypatch.setattr(web_app, "MAX_FILE_SIZE", 10)
    typed = "Привет"  # 6 characters, 12 bytes
    files = upload(b"") if multipart else None
    response = client.post("/generate", data={**FORM, "events_text": typed}, files=files)
    assert response.status_code == 400
    assert response.json()["detail"] == "Events text too large (max 0KB)"
    assert captured == []


def test_typed_events_just_over_a_megabyte_are_refused_before_rendering(client, captured):
    typed = "a" * (web_app.MAX_FILE_SIZE + 1)
    # Multipart, as browsers send it: Starlette's 1 MB part limit answers first.
    response = client.post("/generate", data={**FORM, "events_text": typed},
                           files=upload(b""))
    assert response.status_code == 400
    # URL-encoded: the handler's own check answers.
    response = client.post("/generate", data={**FORM, "events_text": typed})
    assert response.status_code == 400
    assert response.json()["detail"] == "Events text too large (max 1024KB)"
    assert captured == []


def test_parse_failure_answers_400_naming_events_not_just_the_file(
    client, captured, monkeypatch
):
    def broken_parser(text, year):
        raise RuntimeError("boom")

    monkeypatch.setattr(web_app, "parse_events_text", broken_parser)
    response = client.post("/generate", data={**FORM, "events_text": "01jan  x\n"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Failed to process events"
    assert captured == []


def test_should_not_log_typed_event_contents(client, caplog):
    caplog.set_level(logging.DEBUG)
    typed = "01jan  SECRET-TYPED-GRAULT\nbad SECRET-TYPED-GARPLY\n"
    response = client.post("/generate", data={**FORM, "events_text": typed})
    assert response.status_code == 200
    logged = caplog.text + "".join(r.getMessage() for r in caplog.records)
    assert "SECRET-TYPED" not in logged
    assert "events=1" in logged


def test_should_render_off_the_event_loop(client, monkeypatch):
    seen = {}

    def fake_render(output, year, title, events, options):
        try:
            asyncio.get_running_loop()
            seen["in_event_loop"] = True
        except RuntimeError:
            seen["in_event_loop"] = False
        seen["thread"] = threading.current_thread()
        output.write(b"%PDF-fake")

    monkeypatch.setattr(web_app, "create_calendar_pdf", fake_render)
    assert client.post("/generate", data=FORM).status_code == 200
    assert seen["in_event_loop"] is False
    assert seen["thread"] is not threading.main_thread()


def test_should_set_up_fonts_off_the_event_loop(client, monkeypatch, captured):
    seen = {}
    real_setup_style = web_app.setup_style

    def spy_setup_style(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            seen["in_event_loop"] = True
        except RuntimeError:
            seen["in_event_loop"] = False
        return real_setup_style(*args, **kwargs)

    monkeypatch.setattr(web_app, "setup_style", spy_setup_style)
    assert client.post("/generate", data=FORM).status_code == 200
    assert seen["in_event_loop"] is False


def test_should_cap_parallel_renders(monkeypatch):
    lock = threading.Lock()
    state = {"in_flight": 0, "max": 0}

    def slow_render(output, year, title, events, options):
        with lock:
            state["in_flight"] += 1
            state["max"] = max(state["max"], state["in_flight"])
        time.sleep(0.15)
        with lock:
            state["in_flight"] -= 1
        output.write(b"%PDF-fake")

    monkeypatch.setattr(web_app, "create_calendar_pdf", slow_render)

    async def burst():
        transport = httpx.ASGITransport(app=web_app.app)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://testserver") as ac:
            return await asyncio.gather(
                *(ac.post("/generate", data=FORM) for _ in range(6))
            )

    responses = asyncio.run(burst())
    assert [r.status_code for r in responses] == [200] * 6
    assert state["max"] == 2


def test_should_fall_back_to_default_when_setting_unset(monkeypatch):
    monkeypatch.delenv("MAX_CONCURRENT_RENDERS", raising=False)
    assert web_app.env_int("MAX_CONCURRENT_RENDERS", 2) == 2


def test_should_answer_503_when_render_queue_is_full(monkeypatch):
    monkeypatch.setattr(web_app, "RENDER_LIMITER", anyio.CapacityLimiter(1))
    monkeypatch.setattr(web_app, "MAX_CONCURRENT_RENDERS", 1)
    monkeypatch.setattr(web_app, "MAX_QUEUED_RENDERS", 2)
    monkeypatch.setattr(web_app, "renders_pending", 0)

    def slow_render(output, year, title, events, options):
        time.sleep(0.3)
        output.write(b"%PDF-fake")

    monkeypatch.setattr(web_app, "create_calendar_pdf", slow_render)

    async def burst():
        transport = httpx.ASGITransport(app=web_app.app)
        async with httpx.AsyncClient(transport=transport,
                                     base_url="http://testserver") as ac:
            return await asyncio.gather(
                *(ac.post("/generate", data=FORM) for _ in range(5))
            )

    responses = asyncio.run(burst())
    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200, 200, 200, 503, 503]  # 1 rendering + 2 queued
    busy = next(r for r in responses if r.status_code == 503)
    assert busy.headers["retry-after"] == "5"
    assert busy.json()["detail"] == "Server busy, please retry shortly"
    assert_security_headers(busy)
    assert web_app.renders_pending == 0  # counter released on every path


def test_should_release_render_slot_when_render_fails(client, monkeypatch):
    monkeypatch.setattr(web_app, "renders_pending", 0)

    def failing_render(output, year, title, events, options):
        raise RuntimeError("boom")

    monkeypatch.setattr(web_app, "create_calendar_pdf", failing_render)
    assert client.post("/generate", data=FORM).status_code == 500
    assert web_app.renders_pending == 0


def test_should_not_echo_submitted_font_name(client):
    response = client.post("/generate", data={**FORM, "font": "EVIL<b>FONT-ZZQ"})
    assert response.status_code == 400
    assert "ZZQ" not in response.text
    assert response.json()["detail"] == (
        "Unknown regular font; choose one of the listed fonts."
    )


def test_should_not_log_title_or_event_contents(client, caplog):
    caplog.set_level(logging.DEBUG)
    response = client.post(
        "/generate",
        data={**FORM, "title": "SECRET-TITLE-XYZZY"},
        files=upload(b"01jan  SECRET-EVENT-PLUGH\nbadline SECRET-LINE-QUUX\n"),
    )
    assert response.status_code == 200
    logged = caplog.text + "".join(r.getMessage() for r in caplog.records)
    for secret in ("XYZZY", "PLUGH", "QUUX"):
        assert secret not in logged
    assert "title_len=18" in logged
    assert "events=1" in logged


def test_should_answer_500_without_logging_exception_message(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    def failing_render(output, year, title, events, options):
        raise RuntimeError("SECRET-BOOM")

    monkeypatch.setattr(web_app, "create_calendar_pdf", failing_render)
    response = client.post("/generate", data=FORM)
    assert response.status_code == 500
    assert response.json() == {"detail": "Failed to generate calendar PDF"}
    assert_security_headers(response)
    assert "SECRET-BOOM" not in caplog.text
    assert "RuntimeError" in caplog.text


# --- credit line --------------------------------------------------------------


@pytest.fixture
def example_site(monkeypatch):
    monkeypatch.setattr(web_app, "BASE_URL", "https://example.org/x")
    monkeypatch.setattr(web_app, "today_utc", lambda: date(2031, 3, 4))


def test_site_credit_is_the_year_and_base_url_hostname(example_site):
    assert web_app.site_credit() == "© 2031 example.org"


@pytest.mark.parametrize("base_url", ["", "not a url", "/relative/path"])
def test_site_credit_is_omitted_without_a_hostname(monkeypatch, base_url):
    monkeypatch.setattr(web_app, "BASE_URL", base_url)
    assert web_app.site_credit() is None


def test_generate_draws_the_site_credit(client, captured, example_site):
    response = client.post("/generate", data=FORM)
    assert response.status_code == 200
    assert captured[0]["options"].credit == "© 2031 example.org"
