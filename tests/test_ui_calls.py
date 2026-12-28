"""SPLENT.json, run by Node (skipped without it) on a page of three lines."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import splent_framework.ui as ui

SCRIPT = Path(ui.__file__).parent / "static" / "splent-ui.js"
NODE = shutil.which("node")

PAGE = """
const fs = require('fs');
const nothing = () => {};
global.document = {
    currentScript: null,
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: nothing,
};
global.window = {
    location: { href: 'https://site.test/', origin: 'https://site.test' },
    addEventListener: nothing,
    fetch: async () => new Response(process.argv[3] || null, { status: Number(process.argv[2]) }),
};
(0, eval)(fs.readFileSync(process.argv[1], 'utf8'));
window.SPLENT.json('/notes', { method: 'POST', body: { a: 1 } }).then(
    (body) => console.log(JSON.stringify({ body })),
    (error) => console.log(JSON.stringify({ error: error.message, status: error.status })),
);
"""


def _call(status, text=""):
    done = subprocess.run(
        [NODE, "-e", PAGE, str(SCRIPT), str(status), text],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


GENERAL = "Something went wrong. Try again."


@pytest.mark.skipif(NODE is None, reason="needs Node")
@pytest.mark.parametrize(
    "status, text, expected",
    [
        (200, '{"id": 3}', {"body": {"id": 3}}),
        (200, "", {"body": None}),
        (204, "", {"body": None}),
        # The login page, once the session ended.
        (
            200,
            "<!doctype html><title>Log in</title>",
            {"error": GENERAL, "status": 200},
        ),
        (409, '{"detail": "Taken."}', {"error": "Taken.", "status": 409}),
        (502, "<h1>Bad gateway</h1>", {"error": GENERAL, "status": 502}),
    ],
)
def test_a_call_answers_its_json_or_throws(status, text, expected):
    assert _call(status, text) == expected
