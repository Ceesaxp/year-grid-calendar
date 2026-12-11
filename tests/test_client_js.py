"""Behavioural tests for web/static/app.js, run in Node with a stub DOM.

Skipped when Node is not installed.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parent.parent / "web" / "static" / "app.js"

HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const [appJs, scenario] = [process.argv[1], JSON.parse(process.argv[2])];  // node -e: no script path in argv

const handlers = {};
const fields = Object.assign({ year: '2031', paper: 'A3' }, scenario.fields || {});
const form = { addEventListener: (ev, fn) => { handlers[ev] = fn; } };
const button = { disabled: false, textContent: 'Download A1 PDF' };
const errorBox = { textContent: '' };
const yearInput = { defaultValue: '2027' };
const anchor = { click() { anchor.clicked = true; } };
const seen = { busyLabel: null, busyDisabled: null, errorCleared: null, revoked: false };
const sent = { body: null, url: null };
const sandbox = {
  document: {
    getElementById: (id) => ({ calendarForm: form, download: button, 'form-error': errorBox,
                               year: yearInput })[id],
    createElement: () => anchor,
    body: { appendChild() {}, removeChild() {} },
  },
  window: { URL: { createObjectURL: () => 'blob:x', revokeObjectURL() { seen.revoked = true; } } },
  setTimeout: (fn) => fn(),
  FormData: class {
    constructor(source) { this.source = source; }
    get(key) { return key in fields ? fields[key] : null; }
  },
  alert: () => { throw new Error('alert() must not be used'); },
  fetch: async (url, opts) => {
    sent.url = url;
    sent.body = opts.body;
    seen.busyLabel = button.textContent;
    seen.busyDisabled = button.disabled;
    seen.errorCleared = errorBox.textContent === '';
    if (scenario.networkError) throw new TypeError('Failed to fetch');
    return {
      ok: scenario.status < 400,
      status: scenario.status,
      statusText: scenario.statusText || '',
      headers: { get: () => scenario.contentType || '' },
      json: async () => scenario.json,
      blob: async () => 'pdf',
    };
  },
};
vm.runInNewContext(fs.readFileSync(appJs, 'utf8'), sandbox);
errorBox.textContent = scenario.previousError || '';
if (scenario.changePaperTo) {
  fields.paper = scenario.changePaperTo;
  handlers.change();
}
const done = scenario.submit === false ? Promise.resolve()
  : handlers.submit({ preventDefault() {} });
done.then(() => {
  console.log(JSON.stringify({
    error: errorBox.textContent, download: anchor.download || null,
    clicked: !!anchor.clicked, revoked: seen.revoked,
    label: button.textContent, disabled: button.disabled,
    busyLabel: seen.busyLabel, busyDisabled: seen.busyDisabled,
    errorCleared: seen.errorCleared, url: sent.url,
    sentWholeForm: !!sent.body && sent.body.source === form,
  }));
});
"""


def run_client(scenario: dict) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    out = subprocess.run(
        [node, "-e", HARNESS, str(APP_JS), json.dumps(scenario)],
        capture_output=True, text=True, timeout=20,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_should_post_the_whole_form_and_download_pdf_named_for_year_and_paper():
    result = run_client({"status": 200})
    assert result["url"] == "/generate"
    assert result["sentWholeForm"] is True
    assert result["download"] == "calendar_2031_A3.pdf"
    assert result["clicked"] is True and result["revoked"] is True
    assert result["error"] == ""


def test_should_name_a_blank_year_for_the_default_year():
    result = run_client({"status": 200, "fields": {"year": ""}})
    assert result["download"] == "calendar_2027_A3.pdf"


def test_should_show_busy_label_and_disable_the_button_while_making_the_pdf():
    result = run_client({"status": 200, "previousError": "old error"})
    assert result["busyLabel"] == "Making your PDF…"
    assert result["busyDisabled"] is True
    assert result["errorCleared"] is True
    assert result["label"] == "Download A3 PDF"
    assert result["disabled"] is False


def test_button_label_follows_the_paper():
    result = run_client({"submit": False, "changePaperTo": "A2"})
    assert result["label"] == "Download A2 PDF"


def test_should_show_server_detail_inline_on_json_error():
    result = run_client({"status": 429, "contentType": "application/json",
                         "json": {"detail": "Too many requests. Please wait."}})
    assert result["error"] == "Too many requests. Please wait."
    assert result["download"] is None
    assert result["disabled"] is False and result["label"] == "Download A3 PDF"


def test_should_fall_back_to_status_text_on_non_json_error():
    result = run_client({"status": 502, "statusText": "Bad Gateway",
                         "contentType": "text/html"})
    assert result["error"] == "Bad Gateway"


def test_should_explain_a_network_failure_inline():
    result = run_client({"networkError": True})
    assert result["error"] == ("Could not reach the server. Check your connection "
                               "and try again.")
    assert result["disabled"] is False
