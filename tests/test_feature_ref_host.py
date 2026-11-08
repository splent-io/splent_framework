"""A feature reference may name the git host it comes from.

``github.com/acme/splent_feature_x@v1.0.0`` is the same feature, to the
application, as ``acme/splent_feature_x@v1.0.0``: the host only tells the CLI
where to fetch it from.
"""

import pytest

from splent_framework.managers.feature_loader import FeatureEntryParser
from splent_framework.utils.pyproject_reader import _feature_identity, strip_source


@pytest.mark.parametrize(
    "entry, local",
    [
        ("github.com/acme/splent_feature_x@v1.0.0", "acme/splent_feature_x@v1.0.0"),
        ("gitlab.com/acme/splent_feature_x", "acme/splent_feature_x"),
        ("git.lab.example:3000/lab/splent_feature_x", "lab/splent_feature_x"),
        ("localhost/lab/splent_feature_x", "lab/splent_feature_x"),
        ("splent-io/splent_feature_auth@v1", "splent-io/splent_feature_auth@v1"),
        ("splent_feature_auth", "splent_feature_auth"),
        ("notahost/a/b", "notahost/a/b"),
    ],
)
def test_strip_source(entry, local):
    assert strip_source(entry) == local


def test_the_loader_ignores_the_host():
    ref = FeatureEntryParser().parse("github.com/drorg/splent_feature_notes@v0.2.0")
    assert (ref.org, ref.org_safe, ref.name, ref.version) == (
        "drorg",
        "drorg",
        "splent_feature_notes",
        "v0.2.0",
    )


def test_the_identity_ignores_the_host():
    assert _feature_identity("github.com/drorg/splent_feature_notes@v0.2.0") == (
        ("drorg", "splent_feature_notes"),
        "v0.2.0",
    )
    assert _feature_identity("gitlab.com/my-org/x") == (("my_org", "x"), None)
