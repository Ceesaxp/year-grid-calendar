"""Smoke test proving the test harness can import both modules."""

import calendar_core


def test_should_import_calendar_core():
    assert hasattr(calendar_core, "create_calendar_pdf")


def test_should_import_web_app():
    from web.app import app

    assert app.title == "Year Grid Calendar Generator"
