"""Template overrides by refiners (FeatureManager._apply_template_overrides).

Regression tests for the refinement study (refine_study/):

  e5_templates, exp3_templates, exp2_overrides (b)
      The WHOLE templates/ folder of a refiner was put in front of the
      loader, so files it never declared (users.html) covered the base's,
      and which refiner won a shared path depended on the load order.
  v4_template_vs_product
      A stray base_template.html in a refiner covered the product's layout.
  vB_template_bp
      The folder was found through a blueprint named after the feature; a
      blueprint with another name dropped the override in silence.

Now only the declared paths are served, from the refiner's templates/ folder
found through its package, and the product's own templates still come first.
"""

import importlib
import sys
import uuid

import pytest
from flask import Blueprint, Flask, render_template

from splent_framework.managers.feature_loader import FeatureError
from splent_framework.managers.feature_manager import FeatureManager
from splent_framework.refinement import conflicts
from splent_framework.refinement.registry import RefinementEntry, RefinementRegistry


class Packages:
    """Importable feature packages with template files, under tmp_path."""

    def __init__(self, root):
        self.root = root
        self.org = f"tplorg_{uuid.uuid4().hex[:8]}"
        self.src = root / "src"
        (self.src / self.org).mkdir(parents=True)
        sys.path.insert(0, str(self.src))
        importlib.invalidate_caches()

    def feature(self, name, templates=None):
        pkg = self.src / self.org / name
        pkg.mkdir()
        (pkg / "__init__.py").write_text("")
        for path, body in (templates or {}).items():
            target = pkg / "templates" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        importlib.invalidate_caches()
        return f"{self.org}.{name}"

    def blueprint(self, name, bp_name=None):
        import_name = self.feature_import(name)
        importlib.import_module(import_name)
        return Blueprint(bp_name or name, import_name, template_folder="templates")

    def feature_import(self, name):
        return f"{self.org}.{name}"

    def cleanup(self):
        sys.path.remove(str(self.src))
        for mod in [m for m in sys.modules if m.split(".")[0] == self.org]:
            del sys.modules[mod]


@pytest.fixture
def packages(tmp_path):
    made = Packages(tmp_path)
    yield made
    made.cleanup()


def entry(packages, refiner, base, target, *, with_import=True):
    return RefinementEntry(
        refiner=refiner,
        base=base,
        category="template",
        target=target,
        refiner_import=packages.feature_import(refiner) if with_import else "",
        base_import=packages.feature_import(base),
    )


def apply(app, *entries):
    registry = RefinementRegistry()
    for item in entries:
        registry.register(item)
    manager = object.__new__(FeatureManager)
    manager._app = app
    manager._apply_template_overrides(registry)


def render(app, *names):
    with app.test_request_context():
        return [render_template(name) for name in names]


AUTH_TEMPLATES = {
    "auth/login_form.html": "BASE login",
    "auth/my_account.html": "BASE account",
    "auth/users.html": "BASE users",
}


@pytest.fixture
def auth_family(packages):
    packages.feature("auth", AUTH_TEMPLATES)
    packages.feature("auth_2fa", {"auth/login_form.html": "2FA login"})
    packages.feature(
        "auth_sso",
        {
            "auth/my_account.html": "SSO account",
            "auth/login_form.html": "SSO login (not declared)",
            "auth/users.html": "SSO users (not declared)",
        },
    )
    return packages


NAMES = ["auth/login_form.html", "auth/my_account.html", "auth/users.html"]


class TestDeclaredPathsOnly:
    @pytest.mark.parametrize(
        "load_order",
        [["auth", "auth_2fa", "auth_sso"], ["auth", "auth_sso", "auth_2fa"]],
    )
    def test_each_refiner_serves_only_what_it_declares(self, auth_family, load_order):
        app = Flask("tpl")
        for name in load_order:
            app.register_blueprint(auth_family.blueprint(name))
        apply(
            app,
            entry(auth_family, "auth_2fa", "auth", "auth/login_form.html"),
            entry(auth_family, "auth_sso", "auth", "auth/my_account.html"),
        )
        assert render(app, *NAMES) == ["2FA login", "SSO account", "BASE users"]

    def test_the_blueprint_name_does_not_matter(self, auth_family):
        """vB: a refiner blueprint named twofa used to drop the override."""
        app = Flask("tpl")
        app.register_blueprint(auth_family.blueprint("auth"))
        app.register_blueprint(auth_family.blueprint("auth_2fa", bp_name="twofa"))
        apply(app, entry(auth_family, "auth_2fa", "auth", "auth/login_form.html"))
        assert render(app, "auth/login_form.html") == ["2FA login"]

    def test_a_refiner_without_a_blueprint_still_overrides(self, auth_family):
        app = Flask("tpl")
        app.register_blueprint(auth_family.blueprint("auth"))
        apply(app, entry(auth_family, "auth_2fa", "auth", "auth/login_form.html"))
        assert render(app, "auth/login_form.html") == ["2FA login"]

    def test_the_package_is_found_without_a_recorded_import(self, auth_family):
        app = Flask("tpl")
        app.register_blueprint(auth_family.blueprint("auth"))
        importlib.import_module(auth_family.feature_import("auth_2fa"))
        apply(
            app,
            entry(
                auth_family,
                "auth_2fa",
                "auth",
                "auth/login_form.html",
                with_import=False,
            ),
        )
        assert render(app, "auth/login_form.html") == ["2FA login"]


class TestProductTemplates:
    def test_the_product_keeps_its_own_templates(self, packages, tmp_path):
        """v4: the refiner's stray base_template.html covered the product's."""
        product = tmp_path / "product"
        (product / "templates" / "auth").mkdir(parents=True)
        (product / "templates" / "base_template.html").write_text("PRODUCT layout")
        packages.feature("auth", {"auth/login_form.html": "BASE login"})
        packages.feature(
            "auth_2fa",
            {
                "auth/login_form.html": "2FA login",
                "base_template.html": "2FA layout (stray file)",
            },
        )
        app = Flask("p", root_path=str(product), template_folder="templates")
        app.register_blueprint(packages.blueprint("auth"))
        app.register_blueprint(packages.blueprint("auth_2fa"))
        apply(app, entry(packages, "auth_2fa", "auth", "auth/login_form.html"))

        assert render(app, "auth/login_form.html", "base_template.html") == [
            "2FA login",
            "PRODUCT layout",
        ]

    def test_a_product_override_wins_over_a_refiner(self, packages, tmp_path):
        product = tmp_path / "product"
        (product / "templates" / "auth").mkdir(parents=True)
        (product / "templates" / "auth" / "login_form.html").write_text("PRODUCT login")
        packages.feature("auth", {"auth/login_form.html": "BASE login"})
        packages.feature("auth_2fa", {"auth/login_form.html": "2FA login"})
        app = Flask("p", root_path=str(product), template_folder="templates")
        app.register_blueprint(packages.blueprint("auth"))
        apply(app, entry(packages, "auth_2fa", "auth", "auth/login_form.html"))
        assert render(app, "auth/login_form.html") == ["PRODUCT login"]


class TestBrokenDeclarations:
    def test_a_declared_file_that_is_missing_stops_the_start(self, packages):
        packages.feature("auth", {"auth/login_form.html": "BASE login"})
        packages.feature("auth_2fa", {"twofa/setup.html": "setup"})
        app = Flask("tpl")
        with pytest.raises(FeatureError) as raised:
            apply(app, entry(packages, "auth_2fa", "auth", "auth/login_form.html"))
        expected = conflicts.missing_template(
            "auth_2fa", "auth", "auth/login_form.html"
        )
        assert expected.message in str(raised.value)

    def test_two_refiners_declaring_one_path_stop_the_start(self, auth_family):
        app = Flask("tpl")
        with pytest.raises(FeatureError) as raised:
            apply(
                app,
                entry(auth_family, "auth_2fa", "auth", "auth/login_form.html"),
                entry(auth_family, "auth_sso", "auth", "auth/login_form.html"),
            )
        assert "both override the template auth/login_form.html" in str(raised.value)


class TestTemplateKeys:
    def test_a_path_out_of_the_folder_is_a_missing_template(self, packages):
        packages.feature("auth", {"auth/login_form.html": "BASE login"})
        packages.feature("auth_2fa", {"auth/login_form.html": "2FA login"})
        app = Flask("tpl")
        with pytest.raises(FeatureError, match="does not ship templates/../secret"):
            apply(app, entry(packages, "auth_2fa", "auth", "../secret.html"))

    def test_dot_segments_name_the_same_template(self, auth_family):
        app = Flask("tpl")
        app.register_blueprint(auth_family.blueprint("auth"))
        apply(app, entry(auth_family, "auth_2fa", "auth", "./auth//login_form.html"))
        assert render(app, "auth/login_form.html") == ["2FA login"]
