"""Load order follows ``refines`` (FeatureLoadOrderResolver, item 4).

Regression tests for the refinement study (refine_study/e8_load_order and
verify_tooling/vC_order): the order came only from ``A => B`` lines in the
UVL. A refiner listed before its base in the product's pyproject.toml, with
no constraint written (or no UVL at all), loaded first, and then
refine_service raised KeyError and the mixin found no model.

Now every refiner gets an edge to its base from its refinement metadata, in
addition to the UVL constraints.
"""

import pytest

from splent_framework.managers.feature_loader import FeatureError
from splent_framework.managers.feature_order import FeatureLoadOrderResolver

F = "splent_feature_"
RESOLVER = FeatureLoadOrderResolver()

HEAD = """features
    App
        mandatory
            auth {package 'splent_feature_auth'}
        optional
            auth_2fa {package 'splent_feature_auth_2fa'}
            auth_sso {package 'splent_feature_auth_sso'}
            auth_2fa_plus {package 'splent_feature_auth_2fa_plus'}
            notes {package 'splent_feature_notes'}
"""


def uvl(tmp_path, *constraints):
    path = tmp_path / "model.uvl"
    text = HEAD
    if constraints:
        text += "constraints\n" + "".join(f"    {c}\n" for c in constraints)
    path.write_text(text)
    return str(path)


def entries(*names):
    return [f"splent_io/{F}{name}" for name in names]


def short(ordered):
    return [entry.split("/")[-1][len(F) :] for entry in ordered]


REFINES = {F + "auth_2fa": F + "auth", F + "auth_sso": F + "auth"}


class TestRefinesEdges:
    def test_refiners_listed_first_load_after_their_base(self, tmp_path):
        """e8 'no constraints at all': sso, 2fa, auth loaded in that order."""
        ordered = RESOLVER.resolve(
            entries("auth_sso", "auth_2fa", "auth"), uvl(tmp_path), refines=REFINES
        )
        assert short(ordered) == ["auth", "auth_sso", "auth_2fa"]

    def test_without_any_uvl_file(self):
        """vC 'no UVL file': the pyproject order was kept as it was."""
        ordered = RESOLVER.resolve(
            entries("auth_2fa", "notes", "auth"), None, refines=REFINES
        )
        assert short(ordered) == ["notes", "auth", "auth_2fa"]

    def test_siblings_keep_their_pyproject_order(self, tmp_path):
        first = RESOLVER.resolve(
            entries("auth_2fa", "auth_sso", "auth"), uvl(tmp_path), refines=REFINES
        )
        second = RESOLVER.resolve(
            entries("auth_sso", "auth_2fa", "auth"), uvl(tmp_path), refines=REFINES
        )
        assert short(first) == ["auth", "auth_2fa", "auth_sso"]
        assert short(second) == ["auth", "auth_sso", "auth_2fa"]

    def test_a_chain_listed_in_reverse(self, tmp_path):
        ordered = RESOLVER.resolve(
            entries("auth_2fa_plus", "auth_2fa", "auth"),
            uvl(tmp_path),
            refines={F + "auth_2fa_plus": F + "auth_2fa", F + "auth_2fa": F + "auth"},
        )
        assert short(ordered) == ["auth", "auth_2fa", "auth_2fa_plus"]

    def test_uvl_constraints_still_count(self, tmp_path):
        ordered = RESOLVER.resolve(
            entries("notes", "auth_2fa", "auth"),
            uvl(tmp_path, "notes => auth_2fa"),
            refines=REFINES,
        )
        assert short(ordered) == ["auth", "auth_2fa", "notes"]

    def test_a_base_outside_the_product_adds_no_edge(self, tmp_path):
        ordered = RESOLVER.resolve(
            entries("auth_2fa", "notes"), uvl(tmp_path), refines=REFINES
        )
        assert short(ordered) == ["auth_2fa", "notes"]

    def test_entries_keep_their_spelling(self):
        raw = ["splent-io/splent_feature_auth_2fa@v1.0.0", "splent_feature_auth"]
        assert RESOLVER.resolve(raw, None, refines=REFINES) == [
            "splent_feature_auth",
            "splent-io/splent_feature_auth_2fa@v1.0.0",
        ]

    def test_without_refines_nothing_changes(self, tmp_path):
        """The CLI calls resolve(features, uvl) positionally (db:seed, product:up)."""
        raw = entries("auth_2fa", "auth")
        assert RESOLVER.resolve(raw, uvl(tmp_path)) == raw
        assert RESOLVER.resolve(raw, None) == raw


class TestCycles:
    def test_two_features_refining_each_other(self, tmp_path):
        with pytest.raises(FeatureError) as raised:
            RESOLVER.resolve(
                entries("auth_2fa", "auth_sso"),
                uvl(tmp_path),
                refines={
                    F + "auth_2fa": F + "auth_sso",
                    F + "auth_sso": F + "auth_2fa",
                },
            )
        message = str(raised.value)
        assert (
            "Circular dependency detected among features: ['auth_2fa', 'auth_sso']."
            in message
        )
        assert "Review the 'constraints' section in your .uvl file." in message
        assert (
            "splent_feature_auth_2fa refines splent_feature_auth_sso, "
            "splent_feature_auth_sso refines splent_feature_auth_2fa" in message
        )

    def test_a_constraint_against_a_refinement(self, tmp_path):
        with pytest.raises(FeatureError, match="Circular dependency"):
            RESOLVER.resolve(
                entries("auth", "auth_2fa"),
                uvl(tmp_path, "auth => auth_2fa"),
                refines=REFINES,
            )

    def test_cycle_message_without_refinements_is_unchanged(self, tmp_path):
        with pytest.raises(FeatureError) as raised:
            RESOLVER.resolve(
                entries("auth", "notes"),
                uvl(tmp_path, "auth => notes", "notes => auth"),
                refines=REFINES,
            )
        assert str(raised.value) == (
            "Circular dependency detected among features: ['auth', 'notes']. "
            "Review the 'constraints' section in your .uvl file."
        )
