"""ErrorHandlerManager answering real requests.

The other tests only checked that the codes were registered. The product
handlers are called as handle_<code>(app, e); the fallbacks render
templates that the product supplies, not the framework, so a missing
template turned an abort(401) or a 404 into a 500.
"""

import sys
import textwrap
import uuid

import pytest
from flask import Flask, abort

from splent_framework.managers.error_handler_manager import ErrorHandlerManager


@pytest.fixture
def make_product(tmp_path, monkeypatch):
    created = []

    def _make(errors_source):
        name = f"u1_errprod_{uuid.uuid4().hex[:8]}"
        pkg = tmp_path / name
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "errors.py").write_text(textwrap.dedent(errors_source))
        monkeypatch.syspath_prepend(str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", name)
        created.append(name)
        return name

    yield _make
    for name in created:
        for mod in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
            sys.modules.pop(mod, None)


def _app(template_folder=None):
    app = Flask(f"u1_err_{uuid.uuid4().hex[:8]}", template_folder=template_folder)

    @app.route("/abort/<int:code>")
    def aborting(code):
        abort(code)

    @app.route("/crash")
    def crash():
        raise ValueError("boom")

    ErrorHandlerManager(app).register_error_handlers()
    return app


def test_a_product_handler_answers_the_request(make_product):
    make_product(
        """
        def handle_404(app, e):
            return f"product 404 from {app.import_name}: {e.code}", 404
        """
    )
    app = _app()

    response = app.test_client().get("/abort/404")

    assert response.status_code == 404
    assert response.get_data(as_text=True) == f"product 404 from {app.import_name}: 404"


def test_a_product_errors_module_that_fails_to_import_is_reported(make_product):
    make_product("import missing_errors_dep_u1_xyz  # noqa: F401\n")

    with pytest.raises(RuntimeError, match="missing_errors_dep_u1_xyz"):
        ErrorHandlerManager(Flask(__name__))


@pytest.mark.parametrize("code", [400, 401, 404])
def test_default_handler_without_template_still_answers_with_the_status(
    monkeypatch, code
):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    app = _app()

    response = app.test_client().get(f"/abort/{code}")

    assert response.status_code == code


def test_default_500_without_template_stays_a_500(monkeypatch):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    app = _app()

    response = app.test_client().get("/crash")

    assert response.status_code == 500
    assert "Internal Server Error" in response.get_data(as_text=True)


def test_default_handler_renders_the_product_template_when_present(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SPLENT_APP", "nonexistent_product_xyz")
    (tmp_path / "404.html").write_text("the product's own 404 page")
    app = _app(template_folder=str(tmp_path))

    response = app.test_client().get("/abort/404")

    assert response.status_code == 404
    assert response.get_data(as_text=True) == "the product's own 404 page"
