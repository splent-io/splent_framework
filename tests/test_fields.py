"""The fields a product adds to a form."""

import json

import pytest
from flask import Flask, session

from splent_framework.fields import (
    check_fields,
    field_inputs,
    field_rows,
    field_values,
    written_fields,
)
from splent_framework.managers.locale_manager import LocaleManager
from splent_framework.params.schema import ParamError, env_text, parse_schema

KIND = {
    "name": "kind",
    "type": "enum",
    "label": {"es": "Tipo", "en": "Kind"},
    "choices": {"talk": {"es": "Charla", "en": "Talk"}, "stand": "Stand"},
    "required": True,
}


@pytest.fixture
def app():
    app = Flask(__name__)
    app.secret_key = "x"
    app.config.update(BABEL_DEFAULT_LOCALE="en", BABEL_SUPPORTED_LOCALES=["en", "es"])
    LocaleManager(app)
    with app.test_request_context():
        yield app


def _field(type, **more):
    return {"name": "x", "type": type, "label": "X", **more}


def _param():
    declared = parse_schema(
        "splent_feature_x", {"X_FIELDS": {"type": "fields"}}, {"X_FIELDS": []}
    )
    assert not declared.errors
    return declared.params["X_FIELDS"]


def test_the_environment_carries_them():
    param = _param()
    assert param.default == [] and param.convert("") == []
    assert param.convert(env_text(param, [KIND])) == [KIND]
    json.dumps(param.as_dict())


@pytest.mark.parametrize(
    "value, said",
    [
        ("x", "JSON"),
        ({}, "list of tables"),
        (["x"], "field 1 is not a table"),
        ([{**KIND, "name": "My kind"}], "small letters"),
        ([KIND, KIND], "field 2 (kind): there is another"),
        ([_field("money")], "must be one of"),
        ([_field("int", minimum=1)], "unknown minimum"),
        ([{"name": "x", "type": "int"}], "needs a label"),
        ([_field("int", label={"spanish": "x"})], "not a language"),
        ([_field("int", label={"es": " "})], "is empty"),
        ([_field("int", required="yes")], "true or false"),
        ([_field("int", min=5, max=1)], "greater"),
        ([_field("int", min=1.5)], "must be a number"),
        ([_field("date", min=5)], "applies to a number"),
        ([_field("enum")], "needs its choices"),
        ([_field("enum", choices=["a", "a"])], "repeated"),
        ([_field("text", choices=["a"])], "applies to an enum"),
    ],
)
def test_a_wrong_declaration_says_which_and_why(value, said):
    with pytest.raises(ParamError) as wrong:
        _param().convert(value)
    assert said in str(wrong.value)


def test_no_panel_writes_them():
    declared = parse_schema("f", {"X": {"type": "fields", "bind": "runtime"}})
    assert "runtime" in declared.errors[0]


@pytest.mark.parametrize(
    "field, written, kept",
    [
        (_field("text"), "  a \n b ", "a b"),
        (_field("long_text"), " a\r\nb ", "a\nb"),
        (_field("int", min=0), "0", 0),
        (_field("float"), "2,5", 2.5),
        (_field("bool"), "1", True),
        (_field("bool"), "", False),
        (_field("date"), "2026-12-30", "2026-12-30"),
        (_field("enum", choices=["a"]), "a", "a"),
        (_field("url"), "https://us.es/x?y=1", "https://us.es/x?y=1"),
    ],
)
def test_what_is_kept(app, field, written, kept):
    values, problems = check_fields([field], {"x": written}, complete=True)
    assert (values, problems) == ({"x": kept}, [])
    # What was kept is checked again when it is sent.
    assert check_fields([field], json.loads(json.dumps(values))) == (values, [])
    assert field_rows([field], values)


@pytest.mark.parametrize(
    "field, written",
    [
        (_field("text", max=3), "abcd"),
        (_field("text", min=3), "ab"),
        (_field("text"), "a" * 256),
        (_field("int"), "1.5"),
        (_field("int"), "9" * 5000),
        (_field("int"), "1_000"),
        (_field("int", max=5), "6"),
        (_field("float", min=0.5), "0.1"),
        (_field("float"), "nan"),
        (_field("float"), "inf"),
        (_field("date"), "30/12/2026"),
        (_field("date"), "2026-02-30"),
        (_field("enum", choices=["a"]), "b"),
        (_field("url"), "javascript:alert(1)"),
        (_field("url"), "https://a b"),
    ],
)
def test_what_is_refused(app, field, written):
    values, problems = check_fields([field], {"x": written})
    assert values == {} and len(problems) == 1 and problems[0].startswith("X: ")


def test_a_draft_may_lack_a_required_one(app):
    terms = _field("bool", required=True)
    declared = [KIND, terms]
    assert check_fields(declared, {})[1] == []
    assert check_fields(declared, {}, complete=True)[1] == [
        "Kind is missing.",
        "X has to be ticked.",
    ]


def test_the_form_and_the_page(app):
    declared = [KIND, _field("long_text", help="How it <went>")]
    form = {"field_kind": "talk", "field_x": "\n<b>", "kind": "no"}
    written = written_fields(declared, form)
    assert written == {"kind": "talk", "x": "\n<b>"}
    html = field_inputs(declared, written)
    assert '<option value="talk" selected>Talk</option>' in html
    assert ">\n\n&lt;b&gt;</textarea>" in html and "How it &lt;went&gt;" in html
    assert 'name="field_kind"' in html
    page = field_values(declared, {"kind": "talk", "x": "<i>", "gone": "still"})
    assert "Talk" in page and "&lt;i&gt;" in page
    assert page.index("gone") > page.index("&lt;i&gt;") and "still" in page
    assert field_values(declared, {}) == "" and field_values(declared, None) == ""


def test_in_the_language_of_the_reader(app):
    session["locale"] = "es"
    html = field_inputs([KIND])
    assert "Tipo" in html and "Charla" in html and "Elige" in html
    assert check_fields([KIND], {}, complete=True)[1] == ["Falta Tipo."]
    assert dict(field_rows([_field("float"), KIND], {"x": 1234.5, "kind": "old"})) == {
        "X": "1.234,5",
        "Tipo": "old",
    }
