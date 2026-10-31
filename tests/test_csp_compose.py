"""The Content-Security-Policy composed per response from what it drew.

Covers:
- the base policy, with the request's nonce, on HTML pages: enforced in a
  product with a [tool.splent.csp] table, report-only in one without it,
  and as SPLENT_CSP says
- a feature's request goes in only on the pages that draw it, and only
  what the product approves of it
- sources never added, in an approval and in a request
- a view's own policy, an explicit SPLENT_CONTENT_SECURITY_POLICY, assets
  and SPLENT_CSP=off
- [tool.splent.csp] read at boot
- what a feature asks for from its code (csp.ask), fixed or read from the
  app, and the log line that names what the product does not approve
"""

import json
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, render_template_string

from splent_framework.assets import feature_assets
from splent_framework.blueprints.base_blueprint import BaseBlueprint
from splent_framework.hooks import template_hooks
from splent_framework.managers import csp
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.managers.security_headers_manager import SecurityHeadersManager

ENFORCED = "Content-Security-Policy"
REPORTED = "Content-Security-Policy-Report-Only"


@pytest.fixture(autouse=True)
def _clean():
    feature_assets._cache.clear()
    template_hooks.clear_hooks()
    csp.clear_asked()
    yield
    template_hooks.clear_hooks()
    csp.clear_asked()


def _feature(tmp_path, name, asked):
    root = tmp_path / name
    (root / "assets" / "dist").mkdir(parents=True)
    (root / "assets" / "dist" / f"{name}.bundle.js").write_text("//")
    (root / "assets" / "meta").mkdir()
    (root / "assets" / "meta" / "manifest.json").write_text(
        json.dumps(
            {
                "mode": "development",
                "entries": {name: {"type": "classic", "js": [f"{name}.bundle.js"]}},
                "files": {f"{name}.bundle.js": {"sha256": "ab" * 32}},
                "csp": asked,
            }
        )
    )
    module = MagicMock()
    module.__file__ = str(root / "__init__.py")
    with patch.dict("sys.modules", {f"csp_{name}": module}):
        return BaseBlueprint(name, f"csp_{name}")


@pytest.fixture
def app(tmp_path):
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.config[csp.APPROVED_CONFIG] = csp.parse_approvals(
        {
            "sandbox": [
                "script-src 'wasm-unsafe-eval'",
                "connect-src https://models.example.org",
            ],
            "maps": ["frame-src https://tiles.example.net"],
        }
    )
    JinjaManager(application)
    SecurityHeadersManager.init_app(application)
    sandbox = _feature(
        tmp_path,
        "sandbox",
        {
            "script-src": ["'wasm-unsafe-eval'"],
            "connect-src": ["https://models.example.org", "https://other.example.com"],
        },
    )

    @sandbox.route("/sandbox/run")
    def run():
        return "<html></html>"

    application.register_blueprint(sandbox)
    application.register_blueprint(
        _feature(tmp_path, "maps", {"frame-src": ["https://tiles.example.net"]})
    )

    @application.route("/plain")
    def plain():
        return "<html></html>"

    @application.route("/with-maps")
    def with_maps():
        return render_template_string("{{ feature_script('maps') }}")

    @application.route("/own")
    def own():
        return "<html></html>", 200, {"Content-Security-Policy": "sandbox"}

    @application.route("/data")
    def data():
        return {"ok": True}

    return application


def policy(app, path):
    response = app.test_client().get(path)
    header = response.headers.get(ENFORCED) or response.headers.get(REPORTED)
    if header is None:
        return None
    return dict(
        (part.split()[0], part.split()[1:]) for part in header.split("; ") if part
    )


def test_a_page_gets_the_base_with_its_nonce(app):
    # The product has its [tool.splent.csp] table: the policy is enforced.
    response = app.test_client().get("/plain")
    assert ENFORCED in response.headers
    assert REPORTED not in response.headers
    found = policy(app, "/plain")
    assert found["default-src"] == ["'self'"]
    assert found["object-src"] == ["'none'"]
    assert found["style-src-attr"] == ["'unsafe-inline'"]
    assert found["script-src"][0] == "'self'"
    assert found["script-src"][1].startswith("'nonce-")
    assert "'wasm-unsafe-eval'" not in found["script-src"]


def test_the_nonce_is_the_one_the_page_carries(app):
    @app.route("/nonced")
    def nonced():
        return render_template_string('<script nonce="{{ csp_nonce() }}"></script>')

    response = app.test_client().get("/nonced")
    nonce = response.get_data(as_text=True).split('nonce="')[1].split('"')[0]
    assert f"'nonce-{nonce}'" in response.headers[ENFORCED]


def test_the_view_of_a_feature_gets_what_it_asked_and_the_product_approved(app):
    found = policy(app, "/sandbox/run")
    assert "'wasm-unsafe-eval'" in found["script-src"]
    assert found["connect-src"] == ["'self'", "https://models.example.org"]


def test_a_feature_drawn_in_another_page_brings_its_sources(app):
    found = policy(app, "/with-maps")
    # frame-src was not in the base: it starts from default-src.
    assert found["frame-src"] == ["'self'", "https://tiles.example.net"]
    assert "'wasm-unsafe-eval'" not in found["script-src"]


def test_a_hook_that_draws_brings_its_feature(app):
    def drawn():
        return "<div></div>"

    with patch.object(
        template_hooks, "_owner", lambda func, caller: "splent_feature_maps"
    ):
        template_hooks.register_template_hook("page.side", drawn)

    @app.route("/hooked")
    def hooked():
        return render_template_string("{{ render_template_hooks('page.side') }}")

    assert "https://tiles.example.net" in policy(app, "/hooked")["frame-src"]


def test_a_hook_that_draws_nothing_brings_nothing(app):
    with patch.object(
        template_hooks, "_owner", lambda func, caller: "splent_feature_maps"
    ):
        template_hooks.register_template_hook("page.side", lambda: "")

    @app.route("/quiet")
    def quiet():
        return render_template_string("{{ render_template_hooks('page.side') }}")

    assert "frame-src" not in policy(app, "/quiet")


def test_what_the_product_does_not_approve_is_not_added(app):
    app.config[csp.APPROVED_CONFIG] = {"sandbox": {}}
    found = policy(app, "/sandbox/run")
    assert found["connect-src"] == ["'self'"]
    assert "'wasm-unsafe-eval'" not in found["script-src"]


@pytest.mark.parametrize(
    "line",
    [
        "script-src 'unsafe-inline'",
        "script-src 'unsafe-eval'",
        "connect-src *",
        "img-src http:",
        "connect-src http://example.org",
        "script-src data:",
        "frame-ancestors https://example.org",
    ],
)
def test_an_approval_of_a_source_never_added_is_refused(line):
    with pytest.raises(ValueError):
        csp.parse_approvals({"sandbox": [line]})


def test_a_forbidden_request_is_never_granted():
    asked = {"script-src": ["'unsafe-eval'", "'wasm-unsafe-eval'"]}
    approved = {"script-src": ["'unsafe-eval'", "'wasm-unsafe-eval'"]}
    assert csp.granted(asked, approved) == {"script-src": ["'wasm-unsafe-eval'"]}


def test_a_malformed_approval_is_refused():
    with pytest.raises(ValueError, match="list of strings"):
        csp.parse_approvals({"sandbox": "connect-src https://x.org"})
    with pytest.raises(ValueError, match="no source"):
        csp.parse_approvals({"sandbox": ["connect-src"]})


def test_the_full_name_of_a_feature_approves_the_same():
    assert csp.parse_approvals({"splent_feature_maps": ["img-src https://x.org"]}) == {
        "maps": {"img-src": ["https://x.org"]}
    }


def test_a_view_with_its_own_policy_keeps_it(app):
    response = app.test_client().get("/own")
    assert response.headers["Content-Security-Policy"] == "sandbox"
    assert REPORTED not in response.headers


def test_json_gets_no_policy(app):
    assert policy(app, "/data") is None


def test_an_explicit_policy_is_sent_instead(app):
    app.config["SPLENT_CONTENT_SECURITY_POLICY"] = "default-src 'self'"
    response = app.test_client().get("/sandbox/run")
    assert response.headers["Content-Security-Policy"] == "default-src 'self'"
    assert REPORTED not in response.headers


def test_off_sends_nothing(app):
    app.config["SPLENT_CSP"] = "off"
    assert policy(app, "/plain") is None


def test_a_product_without_the_table_gets_it_report_only(app):
    """Before it reviews what its features ask for, it reports what would
    break, in the browser's console, without breaking it."""
    app.config.pop(csp.APPROVED_CONFIG)
    response = app.test_client().get("/plain")
    assert REPORTED in response.headers
    assert ENFORCED not in response.headers
    app.config["SPLENT_CSP"] = "enforce"
    response = app.test_client().get("/plain")
    assert ENFORCED in response.headers


def test_report_only_is_asked_for_by_name(app):
    app.config["SPLENT_CSP"] = "report-only"
    response = app.test_client().get("/plain")
    assert REPORTED in response.headers
    assert ENFORCED not in response.headers


def test_an_unknown_mode_reports_only(app, caplog):
    app.config["SPLENT_CSP"] = "strict"
    response = app.test_client().get("/plain")
    assert REPORTED in response.headers
    assert "none of enforce, report-only or off" in caplog.text


def test_the_product_table_is_read_at_boot(tmp_path, monkeypatch):
    from splent_framework.managers.feature_manager import FeatureManager

    product = tmp_path / "shop_app"
    product.mkdir()
    (product / "pyproject.toml").write_text(
        '[tool.splent.csp]\nsandbox = ["connect-src https://models.example.org"]\n'
    )
    application = Flask(__name__)
    manager = FeatureManager(application)
    manager._apply_csp_approvals(str(product))
    assert application.config[csp.APPROVED_CONFIG] == {
        "sandbox": {"connect-src": ["https://models.example.org"]}
    }


def test_a_product_table_with_a_forbidden_source_stops_the_boot(tmp_path):
    from splent_framework.managers.feature_manager import FeatureError, FeatureManager

    product = tmp_path / "shop_app"
    product.mkdir()
    (product / "pyproject.toml").write_text(
        "[tool.splent.csp]\nsandbox = [\"script-src 'unsafe-eval'\"]\n"
    )
    with pytest.raises(FeatureError, match="undoes what the policy is for"):
        FeatureManager(Flask(__name__))._apply_csp_approvals(str(product))


def _drawn(app, feature, path):
    @app.route(path)
    def drawn():
        feature_assets.mark_painted(feature)
        return "<html></html>"


def test_a_feature_without_a_build_asks_from_its_code(app):
    csp.ask("splent_feature_captcha_x", {"frame-src": ["https://cx.example.com"]})
    app.config[csp.APPROVED_CONFIG]["captcha_x"] = {
        "frame-src": ["https://cx.example.com"]
    }
    _drawn(app, "captcha_x", "/form")
    assert policy(app, "/form")["frame-src"] == ["'self'", "https://cx.example.com"]
    # A page that does not draw it does not get it.
    assert "frame-src" not in policy(app, "/plain")


def test_a_request_read_from_the_app(app):
    csp.ask(
        "stats",
        lambda application: {"connect-src": [application.config["STATS_HOST"]]},
    )
    app.config["STATS_HOST"] = "https://stats.example.org"
    app.config[csp.APPROVED_CONFIG]["stats"] = {
        "connect-src": ["https://stats.example.org"]
    }
    _drawn(app, "stats", "/counted")
    assert "https://stats.example.org" in policy(app, "/counted")["connect-src"]


def test_what_the_product_does_not_approve_is_named_once_in_the_log(app, caplog):
    csp.ask("captcha_y", {"script-src": ["https://cy.example.com"]})
    _drawn(app, "captcha_y", "/form-y")
    client = app.test_client()
    assert client.get("/form-y").status_code == 200
    client.get("/form-y")
    found = policy(app, "/form-y")
    assert "https://cy.example.com" not in found["script-src"]
    lines = [
        r.getMessage() for r in caplog.records if "captcha_y asks" in r.getMessage()
    ]
    assert len(lines) == 1
    assert 'captcha_y = ["script-src https://cy.example.com"]' in lines[0]


def test_a_new_boot_forgets_what_was_asked(app):
    csp.ask("gone", {"img-src": ["https://img.example.com"]})
    csp.clear_asked()
    assert csp.asked_by("gone", app) == {}
