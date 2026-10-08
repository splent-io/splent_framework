"""
Feature lists: SPLENT_ENV aliases, deduplication and precedence.

Covers P14-08, P14-15 and P14-20:

- features_for_env merges base + env list and deduplicates by the feature's
  identity (org with '-' and '.' normalised to '_', plus package name), not
  by the raw string, so two spellings of one feature load it once.
- The same package declared with two different versions is an error that
  names both entries, never a silent pick.
- [tool.splent].features wins over the legacy
  [project.optional-dependencies].features, and the legacy fallback applies
  only to the base list.
- SPLENT_ENV is read the same way ConfigManager reads it: stripped,
  case-insensitive, with the long aliases (production, development, testing).
"""

import pytest

from splent_framework.utils.pyproject_reader import (
    PyprojectReader,
    normalize_splent_env,
)


def reader_for(tmp_path, content: str) -> PyprojectReader:
    (tmp_path / "pyproject.toml").write_text(content)
    return PyprojectReader.for_product(str(tmp_path))


# ---------------------------------------------------------------------------
# SPLENT_ENV normaliser (P14-20)
# ---------------------------------------------------------------------------


class TestNormalizeSplentEnv:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("dev", "dev"),
            ("development", "dev"),
            (" Development ", "dev"),
            ("prod", "prod"),
            ("production", "prod"),
            ("PRODUCTION", "prod"),
            ("test", "test"),
            ("testing", "test"),
        ],
    )
    def test_aliases(self, raw, expected):
        assert normalize_splent_env(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "   "])
    def test_empty_is_none(self, raw):
        assert normalize_splent_env(raw) is None

    def test_unknown_value_is_kept_lowercase(self):
        assert normalize_splent_env(" Staging ") == "staging"

    def test_matches_config_manager_profiles(self):
        """Every value ConfigManager maps to a profile selects the same env."""
        from splent_framework.managers.config_manager import _PROFILE_BY_ENV

        by_profile = {"development": "dev", "production": "prod", "testing": "test"}
        for value, profile in _PROFILE_BY_ENV.items():
            assert normalize_splent_env(value) == by_profile[profile]


ENV_PYPROJECT = """\
[project]
name = "test_app"

[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent-io/feat_debug@v1.0.0"]
features_prod = ["splent-io/feat_monitor@v1.0.0"]
"""


class TestFeaturesForEnvAliases:
    def test_production_selects_features_prod(self, tmp_path):
        reader = reader_for(tmp_path, ENV_PYPROJECT)
        assert reader.features_for_env("production") == [
            "splent-io/feat_auth@v1.0.0",
            "splent-io/feat_monitor@v1.0.0",
        ]

    def test_development_selects_features_dev(self, tmp_path):
        reader = reader_for(tmp_path, ENV_PYPROJECT)
        assert reader.features_for_env(" Development ") == [
            "splent-io/feat_auth@v1.0.0",
            "splent-io/feat_debug@v1.0.0",
        ]

    def test_feature_utils_follows_the_alias(self, tmp_path, monkeypatch):
        from splent_framework.utils.feature_utils import get_features_from_pyproject

        product = tmp_path / "test_app"
        product.mkdir()
        (product / "pyproject.toml").write_text(ENV_PYPROJECT)
        monkeypatch.setenv("WORKING_DIR", str(tmp_path))
        monkeypatch.setenv("SPLENT_APP", "test_app")
        monkeypatch.setenv("SPLENT_ENV", "production")
        assert get_features_from_pyproject() == [
            "splent-io/feat_auth@v1.0.0",
            "splent-io/feat_monitor@v1.0.0",
        ]


# ---------------------------------------------------------------------------
# Deduplication (P14-08, P14-15)
# ---------------------------------------------------------------------------


class TestFeaturesForEnvDedupe:
    def test_entries_in_both_lists_appear_once(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0", "splent-io/feat_public@v1.0.0"]
features_dev = ["splent-io/feat_auth@v1.0.0", "splent-io/feat_debug@v1.0.0"]
""",
        )
        assert reader.features_for_env("dev") == [
            "splent-io/feat_auth@v1.0.0",
            "splent-io/feat_public@v1.0.0",
            "splent-io/feat_debug@v1.0.0",
        ]

    def test_namespace_spellings_are_the_same_feature(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent_io/feat_auth@v1.0.0", "splent.io/feat_auth@v1.0.0"]
""",
        )
        assert reader.features_for_env("dev") == ["splent-io/feat_auth@v1.0.0"]

    def test_entry_without_org_is_the_default_org(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["feat_auth@v1.0.0"]
features_dev = ["splent_io/feat_auth@v1.0.0"]
""",
        )
        assert reader.features_for_env("dev") == ["feat_auth@v1.0.0"]

    def test_duplicate_inside_one_list_is_dropped(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth", "splent_io/feat_auth"]
""",
        )
        assert reader.features_for_env(None) == ["splent-io/feat_auth"]

    def test_same_name_in_two_orgs_is_two_features(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0", "other-org/feat_auth@v1.0.0"]
""",
        )
        assert len(reader.features_for_env(None)) == 2

    def test_version_conflict_names_both_entries(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent_io/feat_auth@v1.1.0"]
""",
        )
        with pytest.raises(ValueError) as exc_info:
            reader.features_for_env("dev")
        msg = str(exc_info.value)
        assert "'splent-io/feat_auth@v1.0.0'" in msg
        assert "'splent_io/feat_auth@v1.1.0'" in msg

    def test_pinned_and_editable_conflict(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent-io/feat_auth"]
""",
        )
        with pytest.raises(ValueError, match="feat_auth"):
            reader.features_for_env("dev")

    def test_conflict_in_an_unselected_list_is_ignored(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent-io/feat_auth@v2.0.0"]
""",
        )
        assert reader.features_for_env("prod") == ["splent-io/feat_auth@v1.0.0"]

    def test_feature_manager_reports_conflict_as_feature_error(self, tmp_path):
        from splent_framework.managers.feature_manager import (
            FeatureError,
            FeatureManager,
        )

        reader_for(
            tmp_path,
            """\
[tool.splent]
features = ["splent-io/feat_auth@v1.0.0", "splent_io/feat_auth@v1.1.0"]
""",
        )
        with pytest.raises(FeatureError, match="feat_auth@v1.1.0"):
            FeatureManager(app=None)._read_features(str(tmp_path))


# ---------------------------------------------------------------------------
# Precedence of [tool.splent] over the legacy location (P14-15)
# ---------------------------------------------------------------------------


class TestLegacyPrecedence:
    def test_tool_splent_features_wins_over_legacy_optional_dependencies(
        self, tmp_path
    ):
        reader = reader_for(
            tmp_path,
            """\
[project.optional-dependencies]
features = ["splent-io/legacy_only@v1.0.0"]

[tool.splent]
features = ["splent-io/feat_auth@v1.0.0"]
""",
        )
        assert reader.features == ["splent-io/feat_auth@v1.0.0"]
        assert reader.features_for_env(None) == ["splent-io/feat_auth@v1.0.0"]

    def test_empty_tool_splent_features_still_wins(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[project.optional-dependencies]
features = ["splent-io/legacy_only@v1.0.0"]

[tool.splent]
features = []
""",
        )
        assert reader.features == []

    def test_legacy_fallback_does_not_apply_to_features_dev_or_prod(self, tmp_path):
        reader = reader_for(
            tmp_path,
            """\
[project.optional-dependencies]
features = ["splent-io/feat_auth@v1.0.0"]
features_dev = ["splent-io/legacy_dev@v1.0.0"]
features_prod = ["splent-io/legacy_prod@v1.0.0"]
""",
        )
        assert reader.features == ["splent-io/feat_auth@v1.0.0"]
        assert reader.features_dev == []
        assert reader.features_prod == []
        assert reader.features_for_env("dev") == ["splent-io/feat_auth@v1.0.0"]
        assert reader.features_for_env("prod") == ["splent-io/feat_auth@v1.0.0"]
