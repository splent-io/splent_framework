"""FeatureLinkResolver: where a product's feature entry is found on disk.

feature-loading.md phase 4 point 1 promises four things, pinned here:

* a pinned entry (<name>@<version>) never falls back to the bare <name>,
  which is the editable working copy;
* when the pinned version is absent, the first <name>@* in sorted order is
  used, with a warning because it is a different version;
* a dangling link with the very name the pin asked for is the normal layout
  of a built image (the cache it points to never ships), so it stays at
  DEBUG and does not make every production boot noisy;
* with nothing to match, 'Feature link not found' is raised.
"""

import logging
import os

import pytest

from splent_framework.managers.feature_loader import (
    FeatureEntryParser,
    FeatureError,
    FeatureLinkResolver,
)

LOGGER = "splent_framework.managers.feature_loader"


@pytest.fixture
def features_dir(tmp_path):
    path = tmp_path / "features"
    (path / "splent_io").mkdir(parents=True)
    return path


@pytest.fixture
def resolver():
    return FeatureLinkResolver()


def _ref(entry):
    return FeatureEntryParser().parse(entry)


def _messages(caplog, level):
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == LOGGER and r.levelno == level
    ]


def test_exact_pinned_directory_is_returned(features_dir, resolver):
    pinned = features_dir / "splent_io" / "splent_feature_x@v1.0.0"
    pinned.mkdir()

    path = resolver.resolve(str(features_dir), _ref("splent_feature_x@v1.0.0"))

    assert path == os.path.abspath(pinned)


def test_unversioned_entry_uses_bare_directory(features_dir, resolver):
    bare = features_dir / "splent_io" / "splent_feature_x"
    bare.mkdir()

    path = resolver.resolve(str(features_dir), _ref("splent_feature_x"))

    assert path == os.path.abspath(bare)


def test_pinned_entry_never_falls_back_to_bare_directory(features_dir, resolver):
    (features_dir / "splent_io" / "splent_feature_x").mkdir()

    with pytest.raises(FeatureError, match="Feature link not found"):
        resolver.resolve(str(features_dir), _ref("splent_feature_x@v1.0.0"))


def test_missing_version_uses_first_sorted_candidate_and_warns(
    features_dir, resolver, caplog
):
    for version in ("v2.0.0", "v1.0.0"):
        (features_dir / "splent_io" / f"splent_feature_x@{version}").mkdir()
    (features_dir / "splent_io" / "splent_feature_x").mkdir()

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        path = resolver.resolve(str(features_dir), _ref("splent_feature_x@v3.0.0"))

    assert os.path.basename(path) == "splent_feature_x@v1.0.0"
    warnings = _messages(caplog, logging.WARNING)
    assert warnings == [
        "Using available version for splent_feature_x: splent_feature_x@v1.0.0"
    ]


def test_same_basename_dangling_link_logs_debug_only(features_dir, resolver, caplog):
    link = features_dir / "splent_io" / "splent_feature_x@v1.0.0"
    os.symlink(features_dir / "nowhere" / "splent_feature_x@v1.0.0", link)

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        path = resolver.resolve(str(features_dir), _ref("splent_feature_x@v1.0.0"))

    assert path == os.path.abspath(link)
    assert _messages(caplog, logging.WARNING) == []
    assert any("splent_feature_x@v1.0.0" in m for m in _messages(caplog, logging.DEBUG))


def test_raises_when_nothing_matches(features_dir, resolver):
    with pytest.raises(FeatureError) as raised:
        resolver.resolve(str(features_dir), _ref("splent_feature_x@v1.0.0"))

    expected = os.path.join(str(features_dir), "splent_io", "splent_feature_x@v1.0.0")
    assert str(raised.value) == f"Feature link not found: {expected}"


def test_other_feature_with_common_prefix_is_not_a_candidate(features_dir, resolver):
    (features_dir / "splent_io" / "splent_feature_xy@v1.0.0").mkdir()

    with pytest.raises(FeatureError, match="Feature link not found"):
        resolver.resolve(str(features_dir), _ref("splent_feature_x@v1.0.0"))
