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

const alerts = [];
const classes = new Set();
let submitHandler;
const el = (extra) => Object.assign({ disabled: false }, extra);
const form = el({ addEventListener: (ev, fn) => { submitHandler = fn; } });
const anchor = el({ click() { anchor.clicked = true; } });
const sent = { formDataSource: null, formData: null, body: null };
const sandbox = {
  document: {
    getElementById: (id) => (id === 'calendarForm' ? form : el({})),
    querySelector: () => ({ classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c) } }),
    createElement: () => anchor,
    body: { appendChild() {}, removeChild() {} },
  },
  window: { URL: { createObjectURL: () => 'blob:x', revokeObjectURL() {} } },
  FormData: class {
    constructor(source) { sent.formDataSource = source; sent.formData = this; }
    get(key) { return { year: '2031', paper: 'A3' }[key]; }
  },
  alert: (m) => alerts.push(m),
  fetch: async (url, opts) => (sent.body = opts.body, {
    ok: scenario.status < 400,
    status: scenario.status,
    statusText: scenario.statusText || '',
    headers: { get: () => scenario.contentType || '' },
    json: async () => scenario.json,
    blob: async () => 'pdf',
  }),
};
vm.runInNewContext(fs.readFileSync(appJs, 'utf8'), sandbox);
submitHandler({ preventDefault() {} }).then(() => {
  console.log(JSON.stringify({ alerts, download: anchor.download || null,
                               clicked: !!anchor.clicked, loading: classes.has('loading'),
                               sentWholeForm: sent.formDataSource === form
                                 && sent.body === sent.formData }));
});
"""


def run_client(scenario: dict) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    out = subprocess.run(
        [node, "-e", HARNESS, str(APP_JS), json.dumps(scenario)],
        capture_output=True, text=True, check=True, timeout=20,
    )
    return json.loads(out.stdout)


def test_should_download_pdf_named_for_year_and_paper_on_success():
    result = run_client({"status": 200})
    assert result == {"alerts": [], "download": "calendar_2031_A3.pdf",
                      "clicked": True, "loading": False, "sentWholeForm": True}


def test_should_post_formdata_built_from_the_whole_form_so_typed_events_are_sent():
    # FormData(form) carries every named control, the events_text textarea too.
    assert run_client({"status": 200})["sentWholeForm"] is True


def test_should_show_server_detail_on_json_error():
    result = run_client({"status": 429, "contentType": "application/json",
                         "json": {"detail": "Too many requests. Please wait."}})
    assert result["alerts"] == ["Error generating calendar: Too many requests. Please wait."]
    assert result["loading"] is False


def test_should_fall_back_to_status_text_on_non_json_error():
    result = run_client({"status": 502, "statusText": "Bad Gateway",
                         "contentType": "text/html"})
    assert result["alerts"] == ["Error generating calendar: Bad Gateway"]
