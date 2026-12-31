"""Each instance on its own: its data, its key, its cookies, and who answers."""

import threading
import time

import pytest
from flask import Flask, current_app, session
from sqlalchemy import create_engine, inspect

from splent_framework.instances import InstanceError, building, catalog
from splent_framework.instances import create as making
from splent_framework.instances.front import Front, init_front
from splent_framework.instances.settings import (
    EXTENSION,
    move_data,
    move_sessions,
    scoped,
)


@pytest.fixture
def make(tmp_path):
    """Builds an app as the pipeline does, of the instance being built."""

    def create(**config):
        app = Flask("product", instance_path=str(tmp_path / "instance"))
        app.config.update(
            SPLENT_INSTANCES="true",
            SECRET_KEY="k" * 40,
            SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/base",
            SPLENT_STORAGE_DIR=str(tmp_path / "storage"),
            SESSION_COOKIE_NAME="product_session",
            SESSION_KEY_PREFIX="product:",
        )
        app.config.update(config)
        move_data(app)
        move_sessions(app)

        @app.get("/")
        def home():
            session["here"] = current_app.config["SPLENT_INSTANCE"]
            return current_app.config["SPLENT_INSTANCE"] or "front"

        @app.get("/who")
        def who():
            return session.get("here", "nobody")

        @app.post("/write")
        def write():
            return "written"

        return app

    return create


@pytest.fixture
def site(make):
    app = make()
    known = catalog(app)
    for name in ("2025", "2026"):
        known.add(name, f"Course {name}")
        known.ready(name)
    known.make_current("2026")
    front = Front(app, None, create=make)
    app.extensions[EXTENSION]["front"] = front
    app.wsgi_app = front
    return app


def test_nothing_of_one_is_of_another(make, tmp_path):
    apps = {}
    for name in ("2025", "2026"):
        with building(name):
            apps[name] = make().config
    for key in (
        "SECRET_KEY",
        "SQLALCHEMY_DATABASE_URI",
        "SPLENT_STORAGE_DIR",
        "APPLICATION_ROOT",
        "SESSION_COOKIE_NAME",
        "SESSION_COOKIE_PATH",
        "SESSION_KEY_PREFIX",
        "REMEMBER_COOKIE_NAME",
        "REMEMBER_COOKIE_PATH",
    ):
        front = make().config
        assert len({c.get(key) for c in (*apps.values(), front)}) == 3, key
    assert apps["2025"]["SQLALCHEMY_DATABASE_URI"].endswith("/base_2025")
    assert apps["2025"]["SPLENT_STORAGE_DIR"].endswith("storage/instances/2025")


def test_without_the_switch_nothing_changes(make, monkeypatch):
    app = make(SPLENT_INSTANCES="")
    assert app.config["SECRET_KEY"] == "k" * 40
    assert EXTENSION not in app.extensions
    before = app.wsgi_app
    init_front(app)
    assert app.wsgi_app == before
    # Asking for one that cannot be would work on the wrong data.
    monkeypatch.setenv("SPLENT_INSTANCE", "2025")
    with pytest.raises(RuntimeError, match="SPLENT_INSTANCES is off"):
        make(SPLENT_INSTANCES="")


def test_the_variable_says_of_which_a_command_is(make, monkeypatch):
    monkeypatch.setenv("SPLENT_INSTANCE", "2025")
    assert make().config["SPLENT_INSTANCE"] == "2025"
    monkeypatch.setenv("SPLENT_INSTANCE", "../2025")
    with pytest.raises(InstanceError):
        make()


def test_each_address_is_answered_by_its_own(site):
    client = site.test_client()
    assert client.get("/2025/").text == "2025"
    assert client.get("/2025/who").text == "2025"
    # Signed in there is not signed in here.
    assert client.get("/2026/who").text == "nobody"
    assert client.get("/2026/").text == "2026"
    assert client.get("/2025/who").text == "2025"


def test_what_names_none_goes_to_the_current_one(site):
    client = site.test_client()
    answer = client.get("/a page/x?code=1&b=2")
    assert answer.status_code == 302
    assert answer.headers["Location"] == "/2026/a%20page/x?code=1&b=2"
    assert client.post("/write").status_code == 404
    # A name that is not in the list builds nothing.
    assert client.get("/2099/").headers["Location"] == "/2026/2099/"
    assert set(site.extensions[EXTENSION]["front"].apps) == set()


def test_a_closed_one_is_only_read(site):
    client, known = site.test_client(), catalog(site)
    with pytest.raises(InstanceError, match="current one"):
        known.close("2026")
    assert client.post("/2025/write").text == "written"
    known.close("2025")
    assert client.post("/2025/write").status_code == 403
    assert client.get("/2025/").text == "2025"
    assert client.post("/2026/write").text == "written"
    known.reopen("2025")
    assert client.post("/2025/write").text == "written"


def test_the_list(make):
    known = catalog(make())
    with pytest.raises(InstanceError):
        known.add("2025/..", "No")
    with pytest.raises(InstanceError):
        known.add("2025", " ")
    known.add("2025", "A  course")
    with pytest.raises(InstanceError, match="already"):
        known.add("2025", "Another")
    assert known.get("2025").title == "A course"
    with pytest.raises(InstanceError, match="not open"):
        known.make_current("2025")
    known.failed("2025", "no room")
    assert known.get("2025").problem == "no room"
    known.forget("2025")
    assert known.all() == []


def test_one_being_prepared_is_not_served(site):
    known = catalog(site)
    known.add("2027", "Next")
    site.extensions[EXTENSION]["front"]._list = (0.0, [])
    assert site.test_client().get("/2027/").status_code == 503


def test_what_is_remembered_in_the_process_is_of_each(make):
    with building("2025"):
        app = make()
    with app.app_context():
        assert scoped("key") == "2025/key"
    with make().app_context():
        assert scoped("key") == "key"


def test_nobody_is_answered_while_one_is_built(site, make):
    front, seen = site.extensions[EXTENSION]["front"], []
    site.test_client().get("/2025/")

    def slowly():
        seen.append("building")
        time.sleep(0.3)
        seen.append("built")
        return make()

    front.create = slowly
    first = threading.Thread(target=lambda: site.test_client().get("/2026/"))
    first.start()
    time.sleep(0.1)
    assert site.test_client().get("/2025/").text == "2025"
    seen.append("answered")
    first.join()
    assert seen == ["building", "built", "answered"]


def test_a_new_one_is_prepared_with_what_it_was_given(make, monkeypatch):
    app, told = make(), []
    known = catalog(app)
    known.add("2027", "Next")

    class Product:
        create_app = staticmethod(make)

    monkeypatch.setattr(making.importlib, "import_module", lambda name: Product)
    monkeypatch.setattr(making, "upgrade", lambda name: told.append(name))
    monkeypatch.setattr(making, "_setups", {})
    making.on_instance_created(
        "x",
        lambda one, given: told.append(
            (one.title, given["by"], current_app.config["SPLENT_INSTANCE"])
        ),
    )
    making.prepare(app, "2027", {"by": "ana"})
    assert told == ["2027", ("Next", "ana", "2027")]
    # The first one there is, is the current one.
    assert known.current().name == "2027"

    known.add("2028", "After")
    monkeypatch.setattr(making, "upgrade", lambda name: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        making.prepare(app, "2028", {})
    assert known.get("2028").state == "failed"
    assert known.current().name == "2027"


def test_the_list_is_in_the_database_of_the_product(make, tmp_path):
    catalog(make()).all()
    assert inspect(create_engine(f"sqlite:///{tmp_path}/base")).has_table(
        "splent_instance"
    )


def test_the_menu_stays_in_the_instance(make):
    from splent_framework.nav.nav_registry import (
        clear_nav_items,
        get_nav_items,
        register_nav_item,
    )

    register_nav_item("events", "Events", "/events")
    register_nav_item("out", "Out", "https://example.org/")
    try:
        with make().test_request_context("/", environ_overrides={"SCRIPT_NAME": "/a"}):
            hrefs = {item["key"]: item["href"] for item in get_nav_items()}
        assert hrefs == {"events": "/a/events", "out": "https://example.org/"}
    finally:
        clear_nav_items()


def test_a_page_says_where_it_is(site, make):
    from splent_framework.instances import instance_here

    with building("2025"):
        app = make()
    with app.app_context():
        assert instance_here().title == "Course 2025"
    with make().app_context():
        assert instance_here() is None


def test_what_the_list_says_counts_at_once(site):
    client, known = site.test_client(), catalog(site)
    known.add("2027", "Course 2027")
    assert client.get("/2027/").status_code == 503
    known.ready("2027")
    assert client.get("/2027/").text == "2027"
    assert client.get("/").location == "/2026/"
    known.make_current("2027")
    assert client.get("/").location == "/2027/"


def test_a_command_goes_to_each_one_that_is_used(site, make, monkeypatch):
    from types import SimpleNamespace

    told, known = [], catalog(site)
    known.close("2025")
    known.add("2027", "Course 2027")

    def command_in(name, *command):
        told.append((name, *command))
        return SimpleNamespace(returncode=name == "2025", stdout="no")

    monkeypatch.setattr(making, "command_in", command_in)
    assert making.in_each(site, "db:upgrade") == {"2025": "no"}
    # One that is closed is still read; one being prepared makes its own.
    assert sorted(told) == [("2025", "db:upgrade"), ("2026", "db:upgrade")]
    told.clear()
    with building("2026"):
        assert making.in_each(make(), "db:upgrade") == {}
    assert making.in_each(make(SPLENT_INSTANCES="false"), "db:upgrade") == {}
    assert told == []


def test_the_protected_files_are_of_each_one(make, monkeypatch):
    monkeypatch.setenv("PROTECTED_UPLOADS_DIR", "/kept")
    with building("2026"):
        assert make().config["PROTECTED_UPLOADS_DIR"].endswith("2026")
    assert "PROTECTED_UPLOADS_DIR" not in make().config
