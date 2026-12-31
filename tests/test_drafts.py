"""The draft a browser keeps: when the server says it was saved, and the
script itself, run by Node (skipped without it) on a form of three fields."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import Flask, redirect, request
from flask_login import LoginManager, UserMixin, login_user, logout_user

import splent_framework.ui as ui

SCRIPT = Path(ui.__file__).parent / "static" / "splent-ui.js"
NODE = shutil.which("node")


@pytest.fixture
def client():
    app = Flask(__name__)
    app.secret_key = "x"
    ui.init_app(app)

    class Person(UserMixin):
        id = "7"

    LoginManager(app).user_loader(lambda id: Person())
    app.add_url_rule("/in", "in", lambda: (login_user(Person()), "in")[1])
    app.add_url_rule("/out", "out", lambda: (logout_user(), redirect("/"))[1])
    app.add_url_rule("/save", "save", lambda: redirect("/"), methods=["POST"])
    app.add_url_rule("/bad", "bad", lambda: ("no", 400), methods=["POST"])
    return app.test_client()


def _done(client):
    cookie = client.get_cookie("splent_draft_done")
    client.delete_cookie("splent_draft_done")
    return cookie and cookie.decoded_value


def test_when_it_was_saved(client):
    sent = {"_draft": "/notes/new"}
    client.post("/save", data=sent)
    assert _done(client) is None, "a redirect to sign in is not saving"
    client.get("/in")
    client.post("/bad", data=sent)
    assert _done(client) is None
    client.post("/save", data={"_draft": "*"})
    assert _done(client) is None
    client.post("/save", data=sent)
    assert _done(client) == "%2Fnotes%2Fnew"
    client.get("/out")
    assert _done(client) == "%2A"


def test_a_product_without_accounts():
    app = Flask(__name__)
    ui.init_app(app)
    app.add_url_rule("/save", "save", lambda: redirect("/"), methods=["POST"])
    answer = app.test_client().post("/save", data={"_draft": "a"})
    assert answer.status_code == 302


def test_what_was_too_large_keeps_its_answer(client):
    app = client.application
    app.config["MAX_CONTENT_LENGTH"] = 10
    app.register_error_handler(413, lambda error: redirect("/"))
    app.add_url_rule("/up", "up", lambda: request.form["a"] and "ok", methods=["POST"])
    client.get("/in")
    answer = client.post("/up", data={"a": "x" * 50, "_draft": "a"})
    assert answer.status_code == 302 and _done(client) is None


PAGE = """
const fs = require('fs');
const [,, OWNER, COOKIE, KEPT, TITLE] = process.argv;
class Node_ {
    constructor(tag) { this.tagName = tag.toUpperCase(); this.dataset = {}; this.on = {}; this.children = []; }
    addEventListener(name, work) { (this.on[name] ||= []).push(work); }
    dispatchEvent(event) { (this.on[event.type] || []).forEach((w) => w(event)); }
    setAttribute() {}
    append(...nodes) { this.children.push(...nodes); }
    prepend(...nodes) { this.children.unshift(...nodes); }
    remove() { this.gone = true; }
}
const field = (name, type, value, more = {}) => Object.assign(new Node_('input'), { name, type, value }, more);
const form = new Node_('form');
form.elements = [
    field('title', 'text', TITLE), field('kind', 'radio', 'a', { checked: true }),
    field('kind', 'radio', 'b', { checked: false }), field('secret', 'password', 'x'),
    field('csrf_token', 'hidden', 't'),
];
form.querySelector = () => null;
form.dataset.draft = 'new';
const kept = new Map(Object.entries(JSON.parse(KEPT)));
const storage = new Proxy({
    getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => kept.set(k, v), removeItem: (k) => kept.delete(k),
}, { ownKeys: () => [...kept.keys()], getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }) });
const nothing = () => {};
global.document = {
    currentScript: { dataset: { owner: OWNER } }, cookie: COOKIE, documentElement: { lang: 'en' },
    createElement: (tag) => new Node_(tag), querySelector: () => null, addEventListener: nothing,
    querySelectorAll: (s) => (s === 'form[data-draft]' ? [form] : []),
};
global.window = { localStorage: storage, location: { pathname: '/x', href: 'https://a.test/', origin: 'https://a.test' }, addEventListener: nothing };
(0, eval)(fs.readFileSync(process.argv[1], 'utf8'));
const bar = form.children[0];
const offered = Boolean(bar);
if (bar) bar.children[1].on.click[0]();
const recovered = [form.elements[0].value, form.elements[2].checked];
form.elements[0].value = 'Typed';
form.dispatchEvent({ type: 'submit' });
const mark = form.children.find((n) => n.name === '_draft');
console.log(JSON.stringify({ offered, recovered, mark: mark?.value, kept: Object.fromEntries(kept) }));
"""


def _run(owner="7", cookie="", kept=None, title=""):
    done = subprocess.run(
        [NODE, "-e", PAGE, str(SCRIPT), owner, cookie, json.dumps(kept or {}), title],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _draft(title, days=0):
    values = {"title#1": title, "kind=a#1": False, "kind=b#1": True}
    import time

    return json.dumps({"at": (time.time() - days * 86400) * 1000, "values": values})


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_the_script():
    mine = "splent.draft:7:new"
    first = _run()
    assert not first["offered"] and first["mark"] == "new"
    saved = json.loads(first["kept"][mine])["values"]
    assert saved == {"title#1": "Typed", "kind=a#1": True, "kind=b#1": False}

    back = _run(kept={mine: _draft("Half"), "splent.draft:8:new": _draft("Theirs")})
    assert back["offered"] and back["recovered"] == ["Half", True]
    assert "splent.draft:8:new" not in back["kept"], "of somebody else"

    assert not _run(kept={mine: _draft("Old", days=8)})["offered"]
    assert not _run(kept={mine: _draft("Half")}, cookie="splent_draft_done=new")[
        "offered"
    ]
    other = _run(kept={mine: _draft("Half")}, cookie="splent_draft_done=other")
    assert other["offered"]
    assert not _run(kept={mine: _draft("Half")}, cookie="a=b; splent_draft_done=%2A")[
        "offered"
    ]

    nobody = _run(owner="", kept={mine: _draft("Half")})
    assert not nobody["offered"] and mine in nobody["kept"], "their session ended"
