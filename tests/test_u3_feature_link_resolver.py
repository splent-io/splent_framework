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


# ---------------------------------------------------------------------------
# One warning per feature per app
# ---------------------------------------------------------------------------
#
# Boot resolves every declared feature more than once: NamespaceManager puts
# its src/ on sys.path up front, FeatureManager reads its contract, and the
# loader loads it. Each pass used to warn about the same fallback version.

FALLBACK_WARNING = (
    "Using available version for splent_feature_x: splent_feature_x@v1.0.0"
)


def _fallback_layout(features_dir):
    (features_dir / "splent_io" / "splent_feature_x@v1.0.0").mkdir()
    return _ref("splent_feature_x@v3.0.0")


def test_resolvers_sharing_a_report_set_warn_once(features_dir, caplog):
    ref = _fallback_layout(features_dir)
    reported = set()

    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        for _ in range(3):
            FeatureLinkResolver(reported=reported).resolve(str(features_dir), ref)

    assert _messages(caplog, logging.WARNING) == [FALLBACK_WARNING]
    # Still visible at DEBUG for whoever is tracing the passes.
    assert _messages(caplog, logging.DEBUG).count(FALLBACK_WARNING) == 2


def test_resolver_without_report_set_warns_every_time(features_dir, resolver, caplog):
    ref = _fallback_layout(features_dir)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        resolver.resolve(str(features_dir), ref)
        resolver.resolve(str(features_dir), ref)

    assert _messages(caplog, logging.WARNING) == [FALLBACK_WARNING] * 2


def test_for_app_shares_the_report_set_per_app(features_dir, caplog):
    from flask import Flask

    ref = _fallback_layout(features_dir)
    first, second = Flask("first"), Flask("second")

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        FeatureLinkResolver.for_app(first).resolve(str(features_dir), ref)
        FeatureLinkResolver.for_app(first).resolve(str(features_dir), ref)
        FeatureLinkResolver.for_app(second).resolve(str(features_dir), ref)

    # Once for each app: a second app in the same process is told again.
    assert _messages(caplog, logging.WARNING) == [FALLBACK_WARNING] * 2


def test_boot_warns_once_for_a_missing_pinned_version(tmp_path, monkeypatch, caplog):
    """NamespaceManager, the contract read and the loader all resolve the
    feature; the operator is told about the fallback once."""
    import sys
    import uuid

    from flask import Flask

    from splent_framework.managers.feature_manager import FeatureManager
    from splent_framework.managers.namespace_manager import NamespaceManager

    tag = uuid.uuid4().hex[:8]
    org_safe = f"u4dup_{tag}"
    name = "splent_feature_dup"
    ws = tmp_path / "ws"
    product = ws / "dup_app"
    pkg = product / "features" / org_safe / f"{name}@v1.0.0" / "src" / org_safe / name
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (product / "pyproject.toml").write_text(
        '[project]\nname = "dup_app"\nversion = "0.0.1"\n'
        f'[tool.splent]\nfeatures = ["{org_safe}/{name}@v3.0.0"]\n'
    )
    monkeypatch.setenv("WORKING_DIR", str(ws))
    monkeypatch.setenv("SPLENT_APP", "dup_app")
    monkeypatch.delenv("SPLENT_ENV", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))

    app = Flask("dup_app")
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            NamespaceManager.init_app(app)
            FeatureManager(app, strict=False).register_features()
    finally:
        for mod in list(sys.modules):
            if mod == org_safe or mod.startswith(org_safe + "."):
                del sys.modules[mod]

    expected = f"Using available version for {name}: {name}@v1.0.0"
    assert _messages(caplog, logging.WARNING).count(expected) == 1
