"""Routes refiners add to their base's blueprint (extends.routes).

Regression tests for the refinement study (refine_study/e6_routes):

  - two refiners adding the same URL: the first to load won, the other
    route could never be reached, and nothing was said;
  - a refiner re-declaring a URL of the base lost to the base in silence;
  - two refiners using the same view name broke the base blueprint's
    registration: 'No blueprints found' in strict mode, and in the default
    lenient mode a half registered blueprint serving the wrong view.

Now a URL rule added through extends.routes that repeats a rule of the base
blueprint or of another refiner (same rule, an HTTP method in common) is a
FeatureError, and so is a base blueprint that fails to register once
refiners have added routes to it, in strict and lenient mode alike.
"""

import importlib
import sys
import uuid

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import FeatureError, FeatureIntegrator
from splent_framework.refinement import conflicts
from splent_framework.refinement.registry import RefinementEntry, RefinementRegistry

BASE = "splent_feature_auth"


@pytest.fixture
def org(tmp_path):
    name = f"rtorg_{uuid.uuid4().hex[:8]}"
    src = tmp_path / "src"
    (src / name).mkdir(parents=True)
    sys.path.insert(0, str(src))
    yield name, src
    sys.path.remove(str(src))
    for mod in [m for m in sys.modules if m.split(".")[0] == name]:
        del sys.modules[mod]


def route(url, view, text, methods=None):
    extra = f", methods={methods!r}" if methods else ""
    return f"@auth_bp.route({url!r}{extra})\ndef {view}():\n    return {text!r}\n"


def scenario(org, refiners, *, strict=True):
    """The base auth serving /login, plus one refiner per routes source."""
    name, src = org
    base_import = f"{name}.{BASE}"
    base_pkg = src / name / BASE
    base_pkg.mkdir()
    (base_pkg / "__init__.py").write_text(
        "from flask import Blueprint\n\nauth_bp = Blueprint('auth', __name__)\n"
    )
    (base_pkg / "routes.py").write_text(
        f"from {base_import} import auth_bp\n\n"
        + route("/login", "login", "base login")
    )
    registry = RefinementRegistry()
    for short, source in refiners.items():
        refiner = f"{BASE}_{short}"
        pkg = src / name / refiner
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        (pkg / "routes_ext.py").write_text(
            f"from {base_import} import auth_bp\n\n" + source
        )
        registry.register(
            RefinementEntry(
                refiner=refiner,
                base=BASE,
                category="route",
                target="auth",
                replacement="routes_ext",
                action="add",
                refiner_import=f"{name}.{refiner}",
                base_import=base_import,
            )
        )
    importlib.invalidate_caches()
    base = importlib.import_module(base_import)
    importlib.import_module(f"{base_import}.routes")

    app = Flask("routes")
    FeatureIntegrator(app, strict=strict, registry=registry)._register_blueprints(
        base, base_import
    )
    return app


def get(app, url, method="get"):
    return getattr(app.test_client(), method)(url).data.decode()


class TestDistinctRoutes:
    def test_different_urls_compose(self, org):
        app = scenario(
            org, {"r1": route("/x", "x", "r1 x"), "r2": route("/y", "y", "r2 y")}
        )
        assert (get(app, "/login"), get(app, "/x"), get(app, "/y")) == (
            "base login",
            "r1 x",
            "r2 y",
        )

    def test_the_same_url_with_another_method_composes(self, org):
        app = scenario(
            org,
            {
                "r1": route("/x", "x_get", "r1 get"),
                "r2": route("/x", "x_post", "r2 post", methods=["POST"]),
            },
        )
        assert (get(app, "/x"), get(app, "/x", "post")) == ("r1 get", "r2 post")


class TestRepeatedRoutes:
    @pytest.mark.parametrize("strict", [True, False])
    def test_two_refiners_adding_one_url(self, org, strict):
        with pytest.raises(FeatureError) as raised:
            scenario(
                org,
                {"r1": route("/x", "x1", "r1 x"), "r2": route("/x", "x2", "r2 x")},
                strict=strict,
            )
        expected = conflicts.duplicate_route(
            "auth", BASE, "/x", ["GET"], f"{BASE}_r1", f"{BASE}_r2"
        )
        assert expected.message in str(raised.value)
        assert expected.message == (
            "splent_feature_auth_r1 and splent_feature_auth_r2 both add the route "
            "GET /x to the blueprint auth of splent_feature_auth. Give one of them "
            "another URL, or declare them incompatible in the UVL with "
            "!(auth_r1 & auth_r2)."
        )

    def test_a_refiner_repeating_a_base_url(self, org):
        with pytest.raises(FeatureError) as raised:
            scenario(org, {"r1": route("/login", "login2", "r1 login")})
        assert (
            "splent_feature_auth_r1 adds the route GET /login to the blueprint "
            "auth, but splent_feature_auth already serves it."
        ) in str(raised.value)

    @pytest.mark.parametrize("strict", [True, False])
    def test_two_refiners_with_one_view_name(self, org, strict):
        """e6 'export': the base blueprint ended up half registered."""
        with pytest.raises(FeatureError) as raised:
            scenario(
                org,
                {"r1": route("/x", "export", "r1"), "r2": route("/y", "export", "r2")},
                strict=strict,
            )
        message = str(raised.value)
        assert message.startswith(
            "The blueprint auth of splent_feature_auth could not be registered "
            "once splent_feature_auth_r1 and splent_feature_auth_r2 added routes "
            "to it."
        )
        assert "auth.export" in message
