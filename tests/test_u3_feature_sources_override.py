"""SPLENT_FEATURE_SOURCES: the copy of a feature a test run imports.

splent feature:test runs a feature's tests from the copy it found them in,
usually the editable working copy at the workspace root. When the product
pins another version of that feature, the app under test resolved the
product's link and imported the pinned snapshot, so the new tests ran
against the old code. feature:test now names the copy it tests in this
variable, and every lookup of that feature resolves to it.
"""

import os

import pytest

from splent_framework.managers.feature_loader import (
    FEATURE_SOURCES_ENV,
    FeatureEntryParser,
    FeatureError,
    FeatureLinkResolver,
    feature_source_overrides,
)


@pytest.fixture
def layout(tmp_path):
    features = tmp_path / "product" / "features" / "splent_io"
    features.mkdir(parents=True)
    pinned = features / "splent_feature_x@v1.0.0"
    pinned.mkdir()
    working_copy = tmp_path / "splent_feature_x"
    (working_copy / "src").mkdir(parents=True)
    return tmp_path / "product" / "features", pinned, working_copy


def _ref(entry):
    return FeatureEntryParser().parse(entry)


def test_the_named_copy_wins_over_the_products_link(layout, monkeypatch):
    features_dir, _pinned, working_copy = layout
    monkeypatch.setenv(FEATURE_SOURCES_ENV, f"splent_feature_x={working_copy}")

    path = FeatureLinkResolver().resolve(
        str(features_dir), _ref("splent_feature_x@v1.0.0")
    )

    assert path == os.path.abspath(working_copy)


def test_other_features_keep_the_products_link(layout, monkeypatch):
    features_dir, _pinned, working_copy = layout
    other = features_dir / "splent_io" / "splent_feature_y@v2.0.0"
    other.mkdir()
    monkeypatch.setenv(FEATURE_SOURCES_ENV, f"splent_feature_x={working_copy}")

    path = FeatureLinkResolver().resolve(
        str(features_dir), _ref("splent_feature_y@v2.0.0")
    )

    assert path == os.path.abspath(other)


def test_without_the_variable_the_link_is_used(layout, monkeypatch):
    features_dir, pinned, _working_copy = layout
    monkeypatch.delenv(FEATURE_SOURCES_ENV, raising=False)

    path = FeatureLinkResolver().resolve(
        str(features_dir), _ref("splent_feature_x@v1.0.0")
    )

    assert path == os.path.abspath(pinned)


def test_a_copy_that_is_not_there_is_an_error(layout, monkeypatch, tmp_path):
    features_dir, _pinned, _working_copy = layout
    missing = tmp_path / "nowhere"
    monkeypatch.setenv(FEATURE_SOURCES_ENV, f"splent_feature_x={missing}")

    with pytest.raises(FeatureError, match="SPLENT_FEATURE_SOURCES"):
        FeatureLinkResolver().resolve(
            str(features_dir), _ref("splent_feature_x@v1.0.0")
        )


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("", {}),
        ("splent_feature_x=/a", {"splent_feature_x": "/a"}),
        (
            " splent_feature_x = /a , splent_feature_y=/b ",
            {"splent_feature_x": "/a", "splent_feature_y": "/b"},
        ),
        ("garbage,=/a,splent_feature_x=", {}),
    ],
)
def test_the_variable_is_read_leniently(monkeypatch, raw, expected):
    monkeypatch.setenv(FEATURE_SOURCES_ENV, raw)

    assert feature_source_overrides() == expected
