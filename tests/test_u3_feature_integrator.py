"""The strict and lenient table of FeatureIntegrator.

feature-loading.md promises that strict=True turns every missing hook into a
FeatureError while strict=False skips it and, for a feature without
blueprints, logs a warning. None of it was exercised, and strict mode was in
fact unusable: a conventional routes.py re-imports the feature blueprint, the
integrator found the same object twice and called it a name collision.

Each test writes a small feature package to disk under a namespace unique to
the test, so sys.modules never leaks from one test to the next.
"""

import importlib
import logging
import sys
import textwrap
import uuid

import pytest
from flask import Flask

from splent_framework.managers.feature_loader import (
    FeatureError,
    FeatureImporter,
    FeatureIntegrator,
)


@pytest.fixture
def app():
    app = Flask("u3_integrator_app")
    app.config["TESTING"] = True
    return app


@pytest.fixture
def make_feature(tmp_path, monkeypatch):
    """Write a feature package to disk and return its import name."""
    org = f"u3i_{uuid.uuid4().hex[:10]}"
    src = tmp_path / "src"
    src.mkdir()
    monkeypatch.syspath_prepend(str(src))

    def make(name: str, files: dict[str, str]) -> str:
        pkg = src / org / name
        pkg.mkdir(parents=True)
        files = {"__init__.py": "", **files}
        for filename, body in files.items():
            (pkg / filename).write_text(textwrap.dedent(body))
        importlib.invalidate_caches()
        return f"{org}.{name}"

    def write(import_name: str, filename: str, body: str) -> None:
        path = src.joinpath(*import_name.split("."), filename)
        path.write_text(textwrap.dedent(body))
        importlib.invalidate_caches()

    make.write = write
    yield make

    for mod in list(sys.modules):
        if mod == org or mod.startswith(org + "."):
            del sys.modules[mod]


def _integrate(app, import_name, *, strict, registry=None):
    module = importlib.import_module(import_name)
    FeatureImporter().import_submodules(import_name)
    FeatureIntegrator(app, strict=strict, registry=registry).integrate(
        module, import_name
    )
    return module


CONVENTIONAL_INIT = """
    from flask import Blueprint

    {short}_bp = Blueprint("{short}", __name__)


    def init_feature(app):
        app.config["{upper}_INIT"] = True
"""

CONVENTIONAL_CONFIG = """
    def inject_config(app):
        app.config["{upper}_CONFIGURED"] = True
"""

CONVENTIONAL_ROUTES = """
    from {import_name} import {short}_bp


    @{short}_bp.route("/{short}")
    def index():
        return "{short} ok"
"""


def _conventional(make_feature, short, *, config=True, init=True, routes=True):
    """A feature laid out as blueprints.md describes, minus what is switched off."""
    name = f"splent_feature_{short}"
    upper = short.upper()
    files = {}
    init_body = CONVENTIONAL_INIT.format(short=short, upper=upper)
    if not init:
        init_body = init_body.split("def init_feature")[0]
    files["__init__.py"] = init_body
    if config:
        files["config.py"] = CONVENTIONAL_CONFIG.format(upper=upper)
    import_name = make_feature(name, files)
    if routes:
        routes_body = CONVENTIONAL_ROUTES.format(import_name=import_name, short=short)
        make_feature.write(import_name, "routes.py", routes_body)
    return import_name


# ---------------------------------------------------------------------------
# strict=True accepts a conventional feature (P14-09)
# ---------------------------------------------------------------------------


class TestStrictAcceptsAConventionalFeature:
    def test_routes_re_exporting_the_blueprint_is_not_a_collision(
        self, app, make_feature
    ):
        import_name = _conventional(make_feature, "alpha")

        _integrate(app, import_name, strict=True)

        assert "alpha" in app.blueprints
        assert app.config["ALPHA_CONFIGURED"] is True
        assert app.config["ALPHA_INIT"] is True
        assert app.test_client().get("/alpha").data == b"alpha ok"
        trace = app.extensions["splent_blueprint_trace"]
        assert trace == {"alpha": import_name}


# ---------------------------------------------------------------------------
# Missing hooks: strict raises, lenient skips (P14-03)
# ---------------------------------------------------------------------------


class TestMissingHooks:
    def test_strict_raises_when_config_module_missing(self, app, make_feature):
        import_name = _conventional(make_feature, "beta", config=False)

        with pytest.raises(FeatureError, match=r"beta\.config not found"):
            _integrate(app, import_name, strict=True)

    def test_lenient_skips_missing_config_module(self, app, make_feature):
        import_name = _conventional(make_feature, "beta", config=False)

        _integrate(app, import_name, strict=False)

        assert "beta" in app.blueprints
        assert app.config["BETA_INIT"] is True

    def test_strict_raises_when_inject_config_missing(self, app, make_feature):
        import_name = _conventional(make_feature, "gamma", config=False)
        make_feature.write(import_name, "config.py", "SOMETHING = 1\n")

        with pytest.raises(FeatureError, match="lacks inject_config"):
            _integrate(app, import_name, strict=True)

    def test_lenient_skips_config_without_inject_config(self, app, make_feature):
        import_name = _conventional(make_feature, "gamma", config=False)
        make_feature.write(import_name, "config.py", "SOMETHING = 1\n")

        _integrate(app, import_name, strict=False)

        assert "gamma" in app.blueprints

    def test_strict_raises_when_init_feature_missing(self, app, make_feature):
        import_name = _conventional(make_feature, "delta", init=False)

        with pytest.raises(FeatureError, match="lacks init_feature"):
            _integrate(app, import_name, strict=True)

    def test_lenient_skips_missing_init_feature(self, app, make_feature):
        import_name = _conventional(make_feature, "delta", init=False)

        _integrate(app, import_name, strict=False)

        assert "delta" in app.blueprints
        assert "DELTA_INIT" not in app.config


# ---------------------------------------------------------------------------
# Blueprints: none, collisions, submodules, foreign ones (P14-03, P14-24, P14-28)
# ---------------------------------------------------------------------------


NO_BLUEPRINT = {
    "__init__.py": "def init_feature(app):\n    pass\n",
    "config.py": "def inject_config(app):\n    pass\n",
}


class TestBlueprints:
    def test_strict_raises_when_feature_has_no_blueprint(self, app, make_feature):
        import_name = make_feature("splent_feature_empty", NO_BLUEPRINT)

        with pytest.raises(FeatureError, match="No blueprints found"):
            _integrate(app, import_name, strict=True)

    def test_lenient_warns_when_feature_has_no_blueprint(
        self, app, make_feature, caplog
    ):
        import_name = make_feature("splent_feature_empty", NO_BLUEPRINT)

        with caplog.at_level(logging.WARNING):
            _integrate(app, import_name, strict=False)

        assert any(
            r.levelno == logging.WARNING
            and "No blueprints registered" in r.getMessage()
            and import_name in r.getMessage()
            for r in caplog.records
        )

    def _two_features_same_blueprint_name(self, make_feature):
        body = {
            "__init__.py": (
                "from flask import Blueprint\n"
                "dup_bp = Blueprint('dup', __name__)\n"
                "def init_feature(app):\n    pass\n"
            ),
            "config.py": "def inject_config(app):\n    pass\n",
        }
        first = make_feature("splent_feature_first", body)
        second = make_feature("splent_feature_second", body)
        return first, second

    def test_strict_raises_on_a_distinct_blueprint_with_the_same_name(
        self, app, make_feature
    ):
        first, second = self._two_features_same_blueprint_name(make_feature)
        _integrate(app, first, strict=True)

        with pytest.raises(FeatureError, match="Blueprint name collision: dup"):
            _integrate(app, second, strict=True)

    def test_lenient_skips_a_distinct_blueprint_with_the_same_name(
        self, app, make_feature
    ):
        first, second = self._two_features_same_blueprint_name(make_feature)
        _integrate(app, first, strict=False)
        _integrate(app, second, strict=False)

        assert app.blueprints["dup"].import_name == first
        assert app.extensions["splent_blueprint_trace"]["dup"] == first

    def test_blueprint_defined_in_routes_submodule_is_registered(
        self, app, make_feature
    ):
        import_name = make_feature(
            "splent_feature_sub",
            {
                "__init__.py": "def init_feature(app):\n    pass\n",
                "config.py": "def inject_config(app):\n    pass\n",
                "routes.py": (
                    "from flask import Blueprint\n"
                    "sub_bp = Blueprint('sub', __name__)\n"
                    "@sub_bp.route('/sub')\n"
                    "def index():\n    return 'sub ok'\n"
                ),
            },
        )

        _integrate(app, import_name, strict=True)

        assert "sub" in app.blueprints
        assert app.extensions["splent_blueprint_trace"]["sub"] == import_name
        assert app.test_client().get("/sub").data == b"sub ok"

    def test_blueprint_imported_from_another_feature_is_not_registered_by_importer(
        self, app, make_feature
    ):
        owner = make_feature(
            "splent_feature_owner",
            {
                "__init__.py": (
                    "from flask import Blueprint\n"
                    "owner_bp = Blueprint('owner', __name__)\n"
                )
            },
        )
        make_feature.write(
            owner,
            "routes.py",
            f"from {owner} import owner_bp\n"
            "@owner_bp.route('/owner')\n"
            "def index():\n    return 'owner ok'\n",
        )
        importer = make_feature(
            "splent_feature_importer",
            {
                "__init__.py": (
                    "from flask import Blueprint\n"
                    f"from {owner} import owner_bp\n"
                    "importer_bp = Blueprint('importer', __name__)\n"
                )
            },
        )

        # The importer loads first (no UVL ordering, as in a prod image).
        _integrate(app, importer, strict=False)
        assert "owner" not in app.blueprints
        assert "owner" not in app.extensions["splent_blueprint_trace"]

        # The owner then decorates its blueprint and registers it itself.
        _integrate(app, owner, strict=False)
        assert app.extensions["splent_blueprint_trace"]["owner"] == owner
        assert app.test_client().get("/owner").data == b"owner ok"


# ---------------------------------------------------------------------------
# inject_context_vars and CLI commands (P14-28)
# ---------------------------------------------------------------------------


class TestContextVarsAndCommands:
    def test_inject_context_vars_is_collected_not_called_at_load(
        self, app, make_feature
    ):
        import_name = make_feature(
            "splent_feature_ctx",
            {
                "__init__.py": (
                    "from flask import Blueprint\n"
                    "ctx_bp = Blueprint('ctx', __name__)\n"
                    "CALLS = []\n"
                    "def inject_context_vars(app):\n"
                    "    CALLS.append(app)\n"
                    "    return {'ctx_enabled': True}\n"
                )
            },
        )

        module = _integrate(app, import_name, strict=False)

        assert module.CALLS == []
        assert module.inject_context_vars in app.context_processors

    def test_cli_commands_registered_under_short_name(self, app, make_feature):
        import_name = make_feature(
            "splent_feature_mailer",
            {
                "__init__.py": (
                    "from flask import Blueprint\n"
                    "mailer_bp = Blueprint('mailer', __name__)\n"
                ),
                "commands.py": (
                    "import click\n"
                    "@click.command('mailer:send')\n"
                    "def send():\n    pass\n"
                    "cli_commands = [send, 'not a command']\n"
                ),
            },
        )

        _integrate(app, import_name, strict=False)

        commands = app.extensions["splent_feature_commands"]
        assert list(commands) == ["mailer"]
        assert [c.name for c in commands["mailer"]] == ["mailer:send"]


# ---------------------------------------------------------------------------
# A missing dependency inside config.py or commands.py is not "absent" (P14-05)
# ---------------------------------------------------------------------------


class TestMissingDependencyInsideOptionalModules:
    @pytest.mark.parametrize("strict", [True, False])
    def test_inject_config_missing_dependency_raises(self, app, make_feature, strict):
        import_name = _conventional(make_feature, "cfgdep", config=False)
        make_feature.write(
            import_name,
            "config.py",
            "import u3_missing_dependency_xyz\ndef inject_config(app):\n    pass\n",
        )

        with pytest.raises(FeatureError) as raised:
            _integrate(app, import_name, strict=strict)

        message = str(raised.value)
        assert "u3_missing_dependency_xyz" in message
        assert f"{import_name}.config" in message
        assert "not found" not in message

    def test_commands_missing_dependency_warns_naming_it(
        self, app, make_feature, caplog
    ):
        import_name = make_feature(
            "splent_feature_cmddep",
            {
                "__init__.py": (
                    "from flask import Blueprint\n"
                    "cmddep_bp = Blueprint('cmddep', __name__)\n"
                ),
                "commands.py": (
                    "import u3_missing_cli_dependency_xyz\ncli_commands = []\n"
                ),
            },
        )

        with caplog.at_level(logging.WARNING):
            _integrate(app, import_name, strict=False)

        assert "cmddep" in app.blueprints
        assert "cmddep" not in app.extensions.get("splent_feature_commands", {})
        assert any(
            r.levelno == logging.WARNING
            and "u3_missing_cli_dependency_xyz" in r.getMessage()
            and f"{import_name}.commands" in r.getMessage()
            for r in caplog.records
        )

    def test_feature_without_commands_module_stays_quiet(
        self, app, make_feature, caplog
    ):
        import_name = _conventional(make_feature, "nocmd")

        with caplog.at_level(logging.WARNING):
            _integrate(app, import_name, strict=True)

        assert not [r for r in caplog.records if "commands" in r.getMessage()]
