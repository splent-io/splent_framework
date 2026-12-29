"""The admin screens every content feature shares (splent_framework.admin.Panel)."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from flask import Flask
from flask_babel import Babel
from jinja2 import DictLoader

from splent_framework.admin import Panel
from splent_framework.blueprints.base_blueprint import RouteGroup
from splent_framework.db import db as _db

LIST = (
    "{% for group, things in (groups or {}).items() %}"
    "{{ group }}:{% for t in things %}{{ t.title }},{% endfor %};{% endfor %}"
    "|{{ known_groups | join(',') }}|{{ extra }}"
)
FORM = (
    "{% set values = submitted or gadget %}"
    "{% for m in get_flashed_messages() %}[{{ m }}]{% endfor %}"
    "{{ 'edit' if gadget else 'new' }}|{{ values.title }}|{{ values.price }}"
    "|{{ values.code }}|{{ values.due }}|{{ extra }}"
)


class Gadget(_db.Model):
    __tablename__ = "panel_gadget"
    id = _db.Column(_db.Integer, primary_key=True)
    title = _db.Column(_db.String(20), nullable=False)
    slug = _db.Column(_db.String(40), unique=True)
    status = _db.Column(_db.String(20), default="active")
    price = _db.Column(_db.Numeric(10, 2))
    weight = _db.Column(_db.Float)
    due = _db.Column(_db.Date)
    opens_at = _db.Column(_db.DateTime)
    order = _db.Column(_db.Integer, default=0)
    published = _db.Column(_db.Boolean, default=True)
    code = _db.Column(_db.String(20), default="")
    sealed = _db.Column(_db.Boolean, default=True)


class Note(_db.Model):
    """No slug, no group, and named by another column."""

    __tablename__ = "panel_note"
    id = _db.Column(_db.Integer, primary_key=True)
    name = _db.Column(_db.String(20), nullable=False)


def _refuse_bad(values):
    return ["No bad code."] if values.get("code") == "bad" else []


def _serve(app, name, panel):
    from flask import Blueprint

    bp = Blueprint(name, __name__)
    panel.blueprint = bp
    admin = RouteGroup(bp, f"/admin/{name}", ())
    form = {"methods": ["GET", "POST"]}
    admin.get("", endpoint="admin_index")(lambda: panel.index(extra="more"))
    admin.route("/new", endpoint="admin_new", **form)(lambda: panel.new(extra="more"))
    admin.route("/<int:id>/edit", endpoint="admin_edit", **form)(
        lambda id: panel.edit(id, extra="more")
    )
    admin.post("/<int:id>/move", endpoint="admin_move")(lambda id: panel.move(id))
    admin.post("/<int:id>/delete", endpoint="admin_delete")(lambda id: panel.delete(id))
    app.register_blueprint(bp)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="t")
    app.jinja_loader = DictLoader(
        {
            "gadgets/admin/list.html": LIST,
            "gadgets/admin/form.html": FORM,
            "notes/admin/list.html": "{% for n in notes %}{{ n.name }},{% endfor %}",
            "notes/admin/form.html": "{{ note }}",
        }
    )
    _db.init_app(app)
    Babel(app)
    _serve(
        app,
        "gadgets",
        Panel(
            None,
            Gadget,
            group="status",
            groups=["active", "past"],
            check=_refuse_bad,
            readonly=("sealed",),
        ),
    )
    _serve(app, "notes", Panel(None, Note, title="name", order=("name",)))
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def _add(**fields):
    fields = {"title": "Lamp", "slug": "lamp", **fields}
    gadget = Gadget(**fields)
    _db.session.add(gadget)
    _db.session.commit()
    return gadget.id


def _flashed(client):
    with client.session_transaction() as session:
        return [message for _category, message in session.pop("_flashes", [])]


def test_adding_stores_every_column_as_its_type(client):
    response = client.post(
        "/admin/gadgets/new",
        data={
            "title": "  Lamp ",
            "price": "9.50",
            "weight": "1.5",
            "due": "2027-01-31",
            "opens_at": "2027-01-31T10:00",
            "order": "3",
            "published": "on",
        },
    )
    assert response.status_code == 302
    assert response.location == "/admin/gadgets"
    gadget = Gadget.query.one()
    assert (gadget.title, gadget.slug, gadget.status) == ("Lamp", "lamp", "active")
    assert (gadget.price, gadget.weight) == (Decimal("9.50"), 1.5)
    assert (gadget.due, gadget.opens_at) == (
        date(2027, 1, 31),
        datetime(2027, 1, 31, 10),
    )
    assert (gadget.order, gadget.published) == (3, True)
    assert _flashed(client) == ["Added Lamp."]


def test_an_empty_field_takes_the_columns_default(client):
    client.post(
        "/admin/gadgets/new",
        data={"title": "Lamp", "order": "", "due": "", "status": ""},
    )
    gadget = Gadget.query.one()
    assert (gadget.order, gadget.due, gadget.status) == (0, None, "active")
    assert gadget.published is False


@pytest.mark.parametrize("path", ["new", "{id}/edit"])
@pytest.mark.parametrize(
    "sent, reason",
    [
        ({"title": " "}, "Title is required."),
        ({}, "Title is required."),
        ({"title": "x" * 21}, "Title is too long, 20 characters at most."),
        ({"title": "Desk", "order": "2a"}, "Order is not valid."),
        ({"title": "Desk", "price": "NaN"}, "Price is not valid."),
        ({"title": "Desk", "weight": "inf"}, "Weight is not valid."),
        ({"title": "Desk", "due": "soon"}, "Due is not valid."),
        ({"title": "Desk", "opens_at": "soon"}, "Opens at is not valid."),
        ({"title": "Desk", "code": "bad"}, "No bad code."),
    ],
)
def test_a_refused_save_changes_nothing_and_keeps_what_was_typed(
    client, path, sent, reason
):
    gadget_id = _add(price=7)
    data = {"code": "typed", **sent}
    response = client.post(f"/admin/gadgets/{path.format(id=gadget_id)}", data=data)
    html = response.get_data(as_text=True)
    assert response.status_code == 400
    assert f"[{reason}]" in html
    assert f"|{data['code']}|" in html
    assert html.endswith("|more")
    gadget = Gadget.query.one()
    assert (gadget.title, gadget.slug, gadget.code) == ("Lamp", "lamp", "")


def test_a_refused_edit_shows_the_stored_value_of_a_field_not_sent(client):
    gadget_id = _add(price=7)
    response = client.post(f"/admin/gadgets/{gadget_id}/edit", data={"title": ""})
    assert "edit||7.00|" in response.get_data(as_text=True)


def test_editing_leaves_alone_what_the_form_does_not_send(client):
    gadget_id = _add(price=7, status="past", sealed=True)
    client.post(f"/admin/gadgets/{gadget_id}/edit", data={"title": "Lamp"})
    gadget = Gadget.query.one()
    assert (gadget.price, gadget.status, gadget.sealed) == (7, "past", True)
    assert _flashed(client) == ["Updated Lamp."]


def test_the_form_cannot_set_the_id_the_slug_or_a_readonly_column(client):
    gadget_id = _add(sealed=False)
    client.post(
        f"/admin/gadgets/{gadget_id}/edit",
        data={"title": "Lamp", "id": "99", "slug": "stolen", "sealed": "on"},
    )
    gadget = Gadget.query.one()
    assert (gadget.id, gadget.slug, gadget.sealed) == (gadget_id, "lamp", False)


def test_a_new_title_makes_a_new_slug_nobody_has(client):
    _add(title="Desk", slug="desk")
    gadget_id = _add()
    client.post(f"/admin/gadgets/{gadget_id}/edit", data={"title": "Desk"})
    assert _db.session.get(Gadget, gadget_id).slug == "desk-2"


def test_the_list_goes_by_group_the_known_ones_first(client):
    _add(title="B", slug="b", status="zeta")
    _add(title="C", slug="c", status="past", order=2)
    _add(title="D", slug="d", status="past", order=1)
    ungrouped = _add(title="E", slug="e")
    _db.session.execute(
        _db.update(Gadget).where(Gadget.id == ungrouped).values(status=None)
    )
    _db.session.commit()
    html = client.get("/admin/gadgets").get_data(as_text=True)
    assert html == "active:E,;past:D,C,;zeta:B,;|active,past,zeta|more"


def test_moving_changes_the_group_only_when_it_is_another(client):
    gadget_id = _add()
    for group in ("", "active"):
        client.post(f"/admin/gadgets/{gadget_id}/move", data={"group": group})
    assert _flashed(client) == []
    client.post(f"/admin/gadgets/{gadget_id}/move", data={"group": "past"})
    assert Gadget.query.one().status == "past"
    assert _flashed(client) == ["Moved Lamp to past."]


def test_deleting_removes_the_item(client):
    gadget_id = _add()
    assert client.post(f"/admin/gadgets/{gadget_id}/delete").status_code == 302
    assert Gadget.query.count() == 0
    assert _flashed(client) == ["Removed Lamp."]


@pytest.mark.parametrize("screen", ["edit", "move", "delete"])
def test_an_item_that_does_not_exist_is_a_404(client, screen):
    assert client.post(f"/admin/gadgets/9/{screen}").status_code == 404


def test_a_model_without_slug_or_group(client):
    assert client.post("/admin/notes/new", data={"name": "Two"}).status_code == 302
    assert client.post("/admin/notes/new", data={"name": "One"}).status_code == 302
    assert client.get("/admin/notes").data == b"One,Two,"
    assert client.post("/admin/notes/new", data={"name": ""}).status_code == 400


def test_a_title_that_is_not_required(app):
    panel = Panel(None, Note, title="name", required=False)
    with app.test_request_context(method="POST"):
        assert panel.read({"name": ""}) == ({"name": ""}, [])
        assert panel._name(Note(name="")) == "note"


def test_a_feature_reads_its_moments_its_own_way(app):
    panel = Panel(None, Gadget, moment=datetime.fromisoformat)
    app.config["BABEL_DEFAULT_TIMEZONE"] = app.config["TIMEZONE"] = "Europe/Madrid"
    sent = {"title": "Lamp", "opens_at": "2027-01-31T10:00"}
    with app.test_request_context():
        assert panel.read(sent)[0]["opens_at"] == datetime(2027, 1, 31, 10)
        by_default = Panel(None, Gadget).read(sent)[0]["opens_at"]
        assert by_default == datetime(2027, 1, 31, 9)


def test_a_list_from_the_last_to_the_first(app):
    for title in "BCA":
        _add(title=title, slug=title)
    panel = Panel(None, Gadget, order=("-title",))
    assert [gadget.title for gadget in panel.items()] == ["C", "B", "A"]


def test_a_feature_says_where_a_save_goes(app):
    class Preview(Panel):
        def saved(self, item):
            return f"/preview/{item.id}"

    with app.test_request_context(method="POST", data={"title": "Lamp"}):
        assert Preview(None, Gadget).new() == f"/preview/{Gadget.query.one().id}"


def test_the_notices_speak_spanish(app):
    from splent_framework.managers.locale_manager import FRAMEWORK_TRANSLATIONS

    app.extensions["babel"].translation_directories = [FRAMEWORK_TRANSLATIONS]
    app.extensions["babel"].default_locale = "es"
    client = app.test_client()
    client.post("/admin/gadgets/new", data={"title": "Lámpara"})
    assert _flashed(client) == ["Se ha añadido Lámpara."]
    client.post("/admin/gadgets/new", data={"title": ""})
    assert _flashed(client) == []
    html = client.post("/admin/gadgets/new", data={"title": ""}).get_data(as_text=True)
    assert "El campo «Título» es obligatorio." in html
