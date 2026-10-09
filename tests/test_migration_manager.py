"""
Tests for MigrationManager — filesystem-based migration directory resolution
and UVL-ordered feature discovery.
"""

import os
import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def feature_workspace(tmp_path, monkeypatch):
    """
    Workspace with features that have migrations/ directories, linked
    via relative symlinks (like product:sync creates).
    """
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "test_app")

    product = tmp_path / "test_app"
    features_dir = product / "features" / "splent_io"
    features_dir.mkdir(parents=True)

    cache = tmp_path / ".splent_cache" / "features" / "splent_io"
    cache.mkdir(parents=True)

    pyproject = product / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test_app"\nversion = "1.0.0"\n'
        "[project.optional-dependencies]\n"
        "features = [\n"
        '    "splent-io/splent_feature_auth@v1.0.0",\n'
        '    "splent-io/splent_feature_profile@v1.0.0",\n'
        "]\n"
    )

    # Create cached features with migrations
    for feat in ("splent_feature_auth", "splent_feature_profile"):
        feat_dir = cache / f"{feat}@v1.0.0"
        mig_dir = feat_dir / "src" / "splent_io" / feat / "migrations" / "versions"
        mig_dir.mkdir(parents=True)
        # Write a dummy migration
        (mig_dir / "001_initial.py").write_text("revision = '001'\n")

    # Create relative symlinks (like product:sync does)
    for feat in ("splent_feature_auth", "splent_feature_profile"):
        target = os.path.relpath(cache / f"{feat}@v1.0.0", features_dir)
        (features_dir / f"{feat}@v1.0.0").symlink_to(target)

    return tmp_path


@pytest.fixture
def feature_workspace_no_migrations(tmp_path, monkeypatch):
    """Workspace with features that have NO migrations."""
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    monkeypatch.setenv("SPLENT_APP", "test_app")

    product = tmp_path / "test_app"
    features_dir = product / "features" / "splent_io"
    features_dir.mkdir(parents=True)

    cache = tmp_path / ".splent_cache" / "features" / "splent_io"
    cache.mkdir(parents=True)

    pyproject = product / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "test_app"\nversion = "1.0.0"\n'
        "[project.optional-dependencies]\n"
        'features = ["splent-io/splent_feature_nomigrations@v1.0.0"]\n'
    )

    feat_dir = (
        cache
        / "splent_feature_nomigrations@v1.0.0"
        / "src"
        / "splent_io"
        / "splent_feature_nomigrations"
    )
    feat_dir.mkdir(parents=True)
    # No migrations/ directory

    target = os.path.relpath(cache / "splent_feature_nomigrations@v1.0.0", features_dir)
    (features_dir / "splent_feature_nomigrations@v1.0.0").symlink_to(target)

    return tmp_path


# ---------------------------------------------------------------------------
# Tests: get_feature_migration_dir
# ---------------------------------------------------------------------------


def _product_migrations(workspace, feat):
    """Path of a feature's migrations/ through the product's features/ link."""
    return os.path.abspath(
        os.path.join(
            str(workspace),
            "test_app",
            "features",
            "splent_io",
            f"{feat}@v1.0.0",
            "src",
            "splent_io",
            feat,
            "migrations",
        )
    )


class TestGetFeatureMigrationDir:
    def test_finds_migration_dir_via_filesystem(self, feature_workspace, monkeypatch):
        import splent_framework.managers.migration_manager as mm

        # Rule out the importlib fallback: the path must come from features/.
        monkeypatch.setattr(mm.importlib.util, "find_spec", lambda name: None)

        result = mm.MigrationManager.get_feature_migration_dir("splent_feature_auth")
        assert result == _product_migrations(feature_workspace, "splent_feature_auth")
        assert os.path.isdir(result)

    def test_returns_none_when_no_migrations(self, feature_workspace_no_migrations):
        from splent_framework.managers.migration_manager import MigrationManager

        result = MigrationManager.get_feature_migration_dir(
            "splent_feature_nomigrations"
        )
        assert result is None

    def test_returns_none_for_unknown_feature(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        result = MigrationManager.get_feature_migration_dir(
            "splent_feature_nonexistent"
        )
        assert result is None

    def test_strips_version_from_name(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        result = MigrationManager.get_feature_migration_dir(
            "splent_feature_auth@v1.0.0"
        )
        assert result is not None
        assert "migrations" in result

    def test_strips_org_from_name(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        result = MigrationManager.get_feature_migration_dir(
            "splent-io/splent_feature_auth"
        )
        assert result is not None

    def test_importlib_fallback_requires_the_directory_to_exist(
        self, feature_workspace_no_migrations, tmp_path, monkeypatch
    ):
        """An installed feature without models ships no migrations/ directory.

        Returning the path anyway made alembic fail with a raw "Path doesn't
        exist ... use the 'init' command" error instead of the caller's clean
        "no migrations directory" message.
        """
        from unittest.mock import MagicMock

        import splent_framework.managers.migration_manager as mm

        pkg_dir = tmp_path / "site-packages" / "splent_io" / "splent_feature_theme"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text("")

        spec = MagicMock()
        spec.origin = str(pkg_dir / "__init__.py")
        monkeypatch.setattr(mm.importlib.util, "find_spec", lambda name: spec)

        result = mm.MigrationManager.get_feature_migration_dir("splent_feature_theme")
        assert result is None

    def test_importlib_fallback_returns_existing_directory(
        self, feature_workspace_no_migrations, tmp_path, monkeypatch
    ):
        from unittest.mock import MagicMock

        import splent_framework.managers.migration_manager as mm

        pkg_dir = tmp_path / "site-packages" / "splent_io" / "splent_feature_auth"
        (pkg_dir / "migrations").mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text("")

        spec = MagicMock()
        spec.origin = str(pkg_dir / "__init__.py")
        monkeypatch.setattr(mm.importlib.util, "find_spec", lambda name: spec)

        result = mm.MigrationManager.get_feature_migration_dir("splent_feature_auth")
        assert result == str(pkg_dir / "migrations")


# ---------------------------------------------------------------------------
# Tests: get_all_feature_migration_dirs
# ---------------------------------------------------------------------------


class TestGetAllFeatureMigrationDirs:
    def test_finds_all_features_with_migrations(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert len(dirs) == 2
        assert "splent_feature_auth" in dirs
        assert "splent_feature_profile" in dirs

    def test_returns_empty_when_no_features(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "test_app")

        product = tmp_path / "test_app"
        product.mkdir()
        (product / "pyproject.toml").write_text(
            '[project]\nname = "test_app"\nversion = "1.0.0"\n'
            "[project.optional-dependencies]\nfeatures = []\n"
        )

        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert dirs == {}

    def test_returns_empty_when_no_splent_app(self, monkeypatch):
        monkeypatch.delenv("SPLENT_APP", raising=False)

        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert dirs == {}

    def test_skips_features_without_migrations(self, feature_workspace_no_migrations):
        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert len(dirs) == 0

    def test_paths_are_absolute(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        for path in dirs.values():
            assert os.path.isabs(path)

    def test_paths_exist_on_disk(self, feature_workspace):
        from splent_framework.managers.migration_manager import MigrationManager

        dirs = MigrationManager.get_all_feature_migration_dirs()
        for path in dirs.values():
            assert os.path.isdir(path)


# ---------------------------------------------------------------------------
# Tests: relative symlinks work correctly
# ---------------------------------------------------------------------------


class TestSymlinkResolution:
    def test_migration_dir_resolves_through_relative_link(
        self, feature_workspace, monkeypatch
    ):
        import splent_framework.managers.migration_manager as mm

        monkeypatch.setattr(mm.importlib.util, "find_spec", lambda name: None)
        link = (
            feature_workspace
            / "test_app"
            / "features"
            / "splent_io"
            / "splent_feature_profile@v1.0.0"
        )
        assert link.is_symlink()
        assert not os.path.isabs(os.readlink(str(link)))

        result = mm.MigrationManager.get_feature_migration_dir("splent_feature_profile")

        assert result == _product_migrations(
            feature_workspace, "splent_feature_profile"
        )
        cached = (
            feature_workspace
            / ".splent_cache"
            / "features"
            / "splent_io"
            / "splent_feature_profile@v1.0.0"
            / "src"
            / "splent_io"
            / "splent_feature_profile"
            / "migrations"
        )
        assert os.path.realpath(result) == os.path.realpath(str(cached))


# ---------------------------------------------------------------------------
# Tests: UVL order, SPLENT_ENV filtering and revision lookup
# ---------------------------------------------------------------------------

TWO_FEATURE_UVL = """\
features
\ttest_app
\t\toptional
\t\t\tprofile {org 'splent-io', package 'splent_feature_profile'}
\t\toptional
\t\t\tauth {org 'splent-io', package 'splent_feature_auth'}
constraints
\tprofile => auth
"""


def _write_product(workspace, features, features_dev=()):
    product = workspace / "test_app"
    (product / "uvl").mkdir(exist_ok=True)
    (product / "uvl" / "test_app.uvl").write_text(TWO_FEATURE_UVL)

    def toml_list(items):
        return "[" + ", ".join(f'"{i}"' for i in items) + "]"

    (product / "pyproject.toml").write_text(
        '[project]\nname = "test_app"\nversion = "1.0.0"\n'
        "[tool.splent]\n"
        f"features = {toml_list(features)}\n"
        f"features_dev = {toml_list(features_dev)}\n"
        "[tool.splent.uvl]\n"
        'file = "test_app.uvl"\n'
    )


def _add_cached_feature(workspace, feat):
    cache = workspace / ".splent_cache" / "features" / "splent_io"
    mig = cache / f"{feat}@v1.0.0" / "src" / "splent_io" / feat / "migrations"
    mig.mkdir(parents=True)
    features_dir = workspace / "test_app" / "features" / "splent_io"
    target = os.path.relpath(cache / f"{feat}@v1.0.0", features_dir)
    (features_dir / f"{feat}@v1.0.0").symlink_to(target)


class TestCompositionWithUvlAndEnv:
    def test_dirs_follow_uvl_order(self, feature_workspace, monkeypatch):
        from splent_framework.managers.migration_manager import MigrationManager

        monkeypatch.delenv("SPLENT_ENV", raising=False)
        # Listed profile first: the UVL constraint profile => auth must win.
        _write_product(
            feature_workspace,
            [
                "splent-io/splent_feature_profile@v1.0.0",
                "splent-io/splent_feature_auth@v1.0.0",
            ],
        )

        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert list(dirs) == ["splent_feature_auth", "splent_feature_profile"]

    def test_prod_env_excludes_features_dev(self, feature_workspace, monkeypatch):
        from splent_framework.managers.migration_manager import MigrationManager

        _add_cached_feature(feature_workspace, "splent_feature_devtools")
        _write_product(
            feature_workspace,
            [
                "splent-io/splent_feature_profile@v1.0.0",
                "splent-io/splent_feature_auth@v1.0.0",
            ],
            features_dev=["splent-io/splent_feature_devtools@v1.0.0"],
        )

        monkeypatch.setenv("SPLENT_ENV", "prod")
        dirs = MigrationManager.get_all_feature_migration_dirs()
        assert "splent_feature_devtools" not in dirs
        assert list(dirs) == ["splent_feature_auth", "splent_feature_profile"]

        monkeypatch.setenv("SPLENT_ENV", "dev")
        assert "splent_feature_devtools" in (
            MigrationManager.get_all_feature_migration_dirs()
        )


class TestGetCurrentFeatureRevision:
    def test_missing_table_returns_none(self):
        from sqlalchemy import create_engine

        from splent_framework.managers.migration_manager import MigrationManager

        engine = create_engine("sqlite://")
        assert (
            MigrationManager.get_current_feature_revision("splent_feature_auth", engine)
            is None
        )

    def test_returns_the_stored_revision(self):
        from sqlalchemy import create_engine, text

        from splent_framework.managers.migration_manager import MigrationManager

        engine = create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE alembic_splent_feature_auth "
                    "(version_num VARCHAR(32) NOT NULL)"
                )
            )
            conn.execute(
                text("INSERT INTO alembic_splent_feature_auth VALUES ('abc123')")
            )

        assert (
            MigrationManager.get_current_feature_revision("splent_feature_auth", engine)
            == "abc123"
        )

    def test_empty_table_returns_none(self):
        from sqlalchemy import create_engine, text

        from splent_framework.managers.migration_manager import MigrationManager

        engine = create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE alembic_splent_feature_auth "
                    "(version_num VARCHAR(32) NOT NULL)"
                )
            )

        assert (
            MigrationManager.get_current_feature_revision("splent_feature_auth", engine)
            is None
        )


# ---------------------------------------------------------------------------
# Tests: a malformed product pyproject is reported, not read as "no features"
# ---------------------------------------------------------------------------


class TestMalformedProductPyproject:
    """FeatureManager turns an unreadable feature list into FeatureError
    ("Failed to parse features: ..."). The migration lookup reports it the
    same way. Returning {} made db:upgrade print "No feature migrations
    found" and exit 0 on a product it never read, and a version conflict or
    a feature list that is not a list escaped as a raw ValueError."""

    def _product(self, tmp_path, monkeypatch, body):
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "test_app")
        monkeypatch.delenv("SPLENT_ENV", raising=False)
        product = tmp_path / "test_app"
        product.mkdir()
        (product / "pyproject.toml").write_text(
            '[project]\nname = "test_app"\nversion = "1.0.0"\n' + body
        )

    def test_version_conflict_raises_feature_error(self, tmp_path, monkeypatch):
        from splent_framework.managers.feature_loader import FeatureError
        from splent_framework.managers.migration_manager import MigrationManager

        self._product(
            tmp_path,
            monkeypatch,
            "[tool.splent]\nfeatures = ["
            '"splent-io/splent_feature_auth@v1.0.0", '
            '"splent-io/splent_feature_auth@v2.0.0"]\n',
        )

        with pytest.raises(FeatureError, match="Failed to parse features.*twice"):
            MigrationManager.get_all_feature_migration_dirs()

    def test_feature_list_that_is_not_a_list_raises_feature_error(
        self, tmp_path, monkeypatch
    ):
        from splent_framework.managers.feature_loader import FeatureError
        from splent_framework.managers.migration_manager import MigrationManager

        self._product(
            tmp_path,
            monkeypatch,
            '[tool.splent]\nfeatures = "splent-io/splent_feature_auth@v1.0.0"\n',
        )

        with pytest.raises(FeatureError, match="Failed to parse features.*list"):
            MigrationManager.get_all_feature_migration_dirs()

    def test_invalid_toml_raises_feature_error(self, tmp_path, monkeypatch):
        from splent_framework.managers.feature_loader import FeatureError
        from splent_framework.managers.migration_manager import MigrationManager

        self._product(tmp_path, monkeypatch, "[tool.splent\nfeatures = [\n")

        with pytest.raises(FeatureError, match="Failed to parse features.*TOML"):
            MigrationManager.get_all_feature_migration_dirs()

    def test_missing_product_pyproject_still_returns_empty(self, tmp_path, monkeypatch):
        from splent_framework.managers.migration_manager import MigrationManager

        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "test_app")
        (tmp_path / "test_app").mkdir()

        assert MigrationManager.get_all_feature_migration_dirs() == {}


class TestRefinersMigrateAfterTheirBase:
    """A refiner's first migration alters its base's table, so the base must
    migrate first. Regression for the refine study (e8): the boot ordered by
    ``refines`` while the migrations still followed the listed order."""

    REFINER = "splent_feature_auth_extra"

    def _add_refiner(self, workspace):
        _add_cached_feature(workspace, self.REFINER)
        root = (
            workspace
            / ".splent_cache"
            / "features"
            / "splent_io"
            / f"{self.REFINER}@v1.0.0"
        )
        (root / "pyproject.toml").write_text(
            f'[project]\nname = "{self.REFINER}"\nversion = "1.0.0"\n\n'
            "[tool.splent.refinement]\n"
            'refines = "splent_feature_auth"\n'
        )

    def _write_without_uvl(self, workspace, features):
        def toml_list(items):
            return "[" + ", ".join(f'"{i}"' for i in items) + "]"

        (workspace / "test_app" / "pyproject.toml").write_text(
            '[project]\nname = "test_app"\nversion = "1.0.0"\n'
            f"[tool.splent]\nfeatures = {toml_list(features)}\n"
        )

    def _boot_order(self, workspace, features):
        from splent_framework.managers.feature_loader import FeatureEntryParser
        from splent_framework.managers.feature_manager import FeatureManager
        from splent_framework.managers.feature_order import FeatureLoadOrderResolver
        from splent_framework.utils.uvl_resolver import resolve_product_uvl

        product_dir = str(workspace / "test_app")
        uvl = resolve_product_uvl(product_dir, str(workspace))
        ordered = FeatureLoadOrderResolver(FeatureEntryParser()).resolve(
            features, uvl, refines=FeatureManager.read_refines(product_dir, features)
        )
        return [e.split("@")[0].split("/")[-1] for e in ordered]

    FEATURES = [
        "splent-io/splent_feature_auth_extra@v1.0.0",
        "splent-io/splent_feature_auth@v1.0.0",
        "splent-io/splent_feature_profile@v1.0.0",
    ]

    def test_without_a_uvl(self, feature_workspace, monkeypatch):
        from splent_framework.managers.migration_manager import MigrationManager

        monkeypatch.delenv("SPLENT_ENV", raising=False)
        self._add_refiner(feature_workspace)
        self._write_without_uvl(feature_workspace, self.FEATURES)

        dirs = list(MigrationManager.get_all_feature_migration_dirs())
        assert dirs.index("splent_feature_auth") < dirs.index(self.REFINER)
        assert dirs == self._boot_order(feature_workspace, self.FEATURES)

    def test_with_a_uvl_that_does_not_relate_them(self, feature_workspace, monkeypatch):
        from splent_framework.managers.migration_manager import MigrationManager

        monkeypatch.delenv("SPLENT_ENV", raising=False)
        self._add_refiner(feature_workspace)
        _write_product(feature_workspace, self.FEATURES)

        dirs = list(MigrationManager.get_all_feature_migration_dirs())
        assert dirs.index("splent_feature_auth") < dirs.index(self.REFINER)
        assert dirs == self._boot_order(feature_workspace, self.FEATURES)
