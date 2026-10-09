"""The shared conflict rules between refiners (refinement/conflicts.py).

The module is pure: the boot fills its facts from the imported features and
the CLI fills the same facts from pyproject.toml and an AST reading of the
sources. These tests feed it plain facts, the way the CLI will.

The cases come from the refinement study (refine_study/): several refiners of
one base used to collide in silence. Each rule below turns one of those
collisions into a Conflict with a stable code and an actionable message.
"""

import pytest

from splent_framework.refinement import conflicts as c
from splent_framework.refinement.conflicts import (
    BaseFacts,
    Conflict,
    MixinAttribute,
    RefinerFacts,
    find_conflicts,
    format_conflicts,
    refiner_facts_from_declaration,
    template_files,
)

AUTH = "splent_feature_auth"
TWOFA = "splent_feature_auth_2fa"
SSO = "splent_feature_auth_sso"
AUDIT = "splent_feature_auth_audit"


def refiner(name, base=AUTH, **kw):
    return RefinerFacts(name=name, base=base, **kw)


def codes(found):
    return [conflict.code for conflict in found]


def assert_plain_sentence(message):
    """English sentences without em dashes or stylistic colons."""
    assert "\u2014" not in message
    assert ":" not in message
    assert message.endswith(".")


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


class TestFacts:
    def test_kinds_and_codes_are_stable_strings(self):
        assert c.ATTRIBUTE_KINDS == (
            "column",
            "relationship",
            "method",
            "property",
            "classmethod",
            "staticmethod",
            "other",
        )
        assert (
            c.CHAIN,
            c.DUPLICATE_OVERRIDE,
            c.ATTRIBUTE_TWICE,
            c.SHADOWS_BASE,
            c.UNDECLARED_TEMPLATE,
            c.MISSING_TEMPLATE,
        ) == (
            "chain",
            "duplicate-override",
            "attribute-twice",
            "shadows-base",
            "undeclared-template",
            "missing-template",
        )

    def test_unknown_kind_is_rejected(self):
        with pytest.raises(ValueError, match="column"):
            MixinAttribute("field")

    def test_attributes_may_be_given_as_plain_kinds(self):
        facts = refiner(TWOFA, model_attributes={"User": {"otp": "column"}})
        assert facts.attributes_of("User") == {"otp": MixinAttribute("column")}

    def test_unknown_override_category_is_rejected(self):
        with pytest.raises(ValueError, match="templates, services, hooks"):
            refiner(TWOFA, overrides={"models": ["User"]})

    def test_conflict_is_a_value(self):
        one = Conflict("chain", ("a", "b"), "b", "m.")
        assert one == Conflict("chain", ("a", "b"), "b", "m.")
        assert one.features == ("a", "b")

    def test_only_marked_methods_may_shadow(self):
        assert MixinAttribute("method", marked_override=True).may_shadow
        assert MixinAttribute("property", marked_override=True).may_shadow
        assert MixinAttribute("classmethod", marked_override=True).may_shadow
        assert MixinAttribute("staticmethod", marked_override=True).may_shadow
        assert not MixinAttribute("method").may_shadow
        assert not MixinAttribute("column", marked_override=True).may_shadow
        assert not MixinAttribute("relationship", marked_override=True).may_shadow
        assert not MixinAttribute("other", marked_override=True).may_shadow


class TestFactsFromDeclaration:
    def test_reads_the_refinement_table(self):
        facts = refiner_facts_from_declaration(
            TWOFA,
            {
                "refines": AUTH,
                "overrides": {
                    "templates": [{"target": "auth/login_form.html"}],
                    "services": [{"target": "AuthenticationService"}],
                    "hooks": [{"target": "layout.footer"}],
                },
                "extends": {"models": [{"target": "User", "mixin": "TwoFAMixin"}]},
            },
        )
        assert facts.name == TWOFA
        assert facts.base == AUTH
        assert facts.override_targets("templates") == {"auth/login_form.html"}
        assert facts.override_targets("services") == {"AuthenticationService"}
        assert facts.override_targets("hooks") == {"layout.footer"}
        assert facts.model_extensions == {"User": "TwoFAMixin"}
        # What the mixin adds and what the feature ships come from the code.
        assert facts.model_attributes == {}
        assert facts.templates is None

    def test_a_feature_that_refines_nothing_has_no_facts(self):
        assert refiner_facts_from_declaration("x", {}) is None

    def test_a_malformed_table_raises_value_error(self):
        with pytest.raises(ValueError, match="refines"):
            refiner_facts_from_declaration("x", {"refines": ["a", "b"]})


class TestTemplateFiles:
    def test_relative_posix_paths_without_hidden_files(self, tmp_path):
        (tmp_path / "events" / "admin").mkdir(parents=True)
        (tmp_path / "events" / "list.html").write_text("x")
        (tmp_path / "events" / "admin" / "form.html").write_text("x")
        (tmp_path / "events" / ".DS_Store").write_text("x")
        (tmp_path / ".hidden").mkdir()
        (tmp_path / ".hidden" / "a.html").write_text("x")
        (tmp_path / "events" / "list.html~").write_text("x")

        assert template_files(str(tmp_path)) == {
            "events/list.html",
            "events/admin/form.html",
        }

    def test_a_missing_folder_ships_nothing(self, tmp_path):
        assert template_files(str(tmp_path / "templates")) == frozenset()


# ---------------------------------------------------------------------------
# R1 chain
# ---------------------------------------------------------------------------


class TestChain:
    def test_a_refiner_of_a_refiner_is_a_chain(self):
        found = find_conflicts(
            [refiner(TWOFA), refiner("splent_feature_auth_2fa_sms", base=TWOFA)],
            {},
        )
        assert codes(found) == ["chain"]
        conflict = found[0]
        assert conflict.features == ("splent_feature_auth_2fa_sms", TWOFA)
        assert conflict.target == TWOFA
        assert conflict.message == (
            "splent_feature_auth_2fa_sms refines splent_feature_auth_2fa, which "
            "itself refines splent_feature_auth. Chains of refiners are not "
            "supported. Make splent_feature_auth_2fa_sms refine "
            "splent_feature_auth directly."
        )
        assert_plain_sentence(conflict.message)

    def test_base_facts_can_say_the_base_is_a_refiner(self):
        found = find_conflicts(
            [refiner("x", base="splent_feature_editions")],
            {
                "splent_feature_editions": BaseFacts(
                    "splent_feature_editions",
                    is_refiner=True,
                    refines="splent_feature_events",
                )
            },
        )
        assert codes(found) == ["chain"]
        assert "refine splent_feature_events directly" in found[0].message

    def test_original_base_unknown(self):
        found = find_conflicts(
            [refiner("x", base="y")], {"y": BaseFacts("y", is_refiner=True)}
        )
        assert found[0].message == (
            "x refines y, which is itself a refiner. Chains of refiners are not "
            "supported. Make x refine the original base feature directly."
        )

    def test_a_cycle_reports_both(self):
        found = find_conflicts([refiner("r1", base="r2"), refiner("r2", base="r1")], {})
        assert codes(found) == ["chain", "chain"]

    def test_siblings_are_not_a_chain(self):
        assert find_conflicts([refiner(TWOFA), refiner(SSO)], {}) == []


# ---------------------------------------------------------------------------
# R2 duplicate-override
# ---------------------------------------------------------------------------


class TestDuplicateOverride:
    @pytest.mark.parametrize(
        "category, target, word",
        [
            ("templates", "auth/login_form.html", "template"),
            ("services", "AuthenticationService", "service"),
            ("hooks", "layout.navbar.authenticated", "hook"),
        ],
    )
    def test_two_refiners_of_one_base_claim_the_same_target(
        self, category, target, word
    ):
        found = find_conflicts(
            [
                refiner(TWOFA, overrides={category: [target]}),
                refiner(SSO, overrides={category: [target]}),
            ],
            {},
        )
        assert codes(found) == ["duplicate-override"]
        conflict = found[0]
        assert conflict.features == (TWOFA, SSO)
        assert conflict.target == target
        assert conflict.message == (
            f"splent_feature_auth_2fa and splent_feature_auth_sso both override "
            f"the {word} {target} of splent_feature_auth. Only one refiner may "
            "override it. Keep the override in one of them, or declare them "
            "incompatible in the UVL with !(auth_2fa & auth_sso)."
        )

    def test_different_targets_compose(self):
        found = find_conflicts(
            [
                refiner(TWOFA, overrides={"templates": ["auth/login_form.html"]}),
                refiner(SSO, overrides={"templates": ["auth/my_account.html"]}),
            ],
            {},
        )
        assert found == []

    def test_a_hook_name_through_different_bases_composes(self):
        """A replacement only removes its own base's callbacks, so two
        refiners of different bases may replace the same global slot."""
        found = find_conflicts(
            [
                refiner(TWOFA, overrides={"hooks": ["layout.authenticated_sidebar"]}),
                refiner(
                    "x",
                    base="splent_feature_editions",
                    overrides={"hooks": ["layout.authenticated_sidebar"]},
                ),
            ],
            {},
        )
        assert found == []

    def test_a_template_path_through_different_bases_collides(self):
        """Template names are global: only one file can answer a path."""
        found = find_conflicts(
            [
                refiner(TWOFA, overrides={"templates": ["auth/login_form.html"]}),
                refiner(
                    "x",
                    base="splent_feature_events",
                    overrides={"templates": ["auth/login_form.html"]},
                ),
            ],
            {},
        )
        assert codes(found) == ["duplicate-override"]
        assert found[0].message.startswith(
            "splent_feature_auth_2fa and x both override the template "
            "auth/login_form.html (of splent_feature_auth and "
            "splent_feature_events)."
        )

    def test_three_refiners_report_each_extra_claimant(self):
        found = find_conflicts(
            [refiner(n, overrides={"services": ["S"]}) for n in (TWOFA, SSO, AUDIT)],
            {},
        )
        assert [f.features for f in found] == [(TWOFA, SSO), (TWOFA, AUDIT)]

    def test_listing_a_target_twice_in_one_refiner_is_not_a_conflict(self):
        found = find_conflicts(
            [refiner(TWOFA, overrides={"templates": ["a.html", "a.html"]})], {}
        )
        assert found == []

    def test_uvl_names_are_used_in_the_constraint(self):
        found = find_conflicts(
            [
                refiner(TWOFA, overrides={"services": ["S"]}),
                refiner(SSO, overrides={"services": ["S"]}),
            ],
            {},
            uvl_names={TWOFA: "twofa", SSO: "single_sign_on"},
        )
        assert "!(twofa & single_sign_on)" in found[0].message


# ---------------------------------------------------------------------------
# R3 attribute-twice
# ---------------------------------------------------------------------------


class TestAttributeTwice:
    def test_same_column_name_from_two_refiners(self):
        """e3: TwoFA.status (String) and Audit.status (Integer) on User."""
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"User": {"status": "column"}}),
                refiner(AUDIT, model_attributes={"User": {"status": "column"}}),
            ],
            {},
        )
        assert codes(found) == ["attribute-twice"]
        conflict = found[0]
        assert conflict.features == (TWOFA, AUDIT)
        assert conflict.target == "User.status"
        assert conflict.message == (
            "splent_feature_auth_2fa and splent_feature_auth_audit both add "
            "status to the model User of splent_feature_auth. Rename it in one "
            "of the mixins, or declare them incompatible in the UVL with "
            "!(auth_2fa & auth_audit)."
        )
        assert_plain_sentence(conflict.message.replace("!(", "(").replace("&", "and"))

    def test_whatever_the_kind(self):
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"User": {"badge": "method"}}),
                refiner(AUDIT, model_attributes={"User": {"badge": "column"}}),
            ],
            {},
        )
        assert codes(found) == ["attribute-twice"]

    def test_two_refiners_overriding_the_same_base_method(self):
        marked = MixinAttribute("method", marked_override=True)
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"User": {"display_name": marked}}),
                refiner(SSO, model_attributes={"User": {"display_name": marked}}),
            ],
            {AUTH: BaseFacts(AUTH, model_attributes={"User": {"display_name"}})},
        )
        assert codes(found) == ["attribute-twice"]

    def test_distinct_attributes_are_additive(self):
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"User": {"otp": "column"}}),
                refiner(SSO, model_attributes={"User": {"sso_id": "column"}}),
                refiner(AUDIT, model_attributes={"User": {"last_ip": "column"}}),
            ],
            {},
        )
        assert found == []

    def test_same_model_name_in_different_bases_is_another_model(self):
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"Item": {"x": "column"}}),
                refiner(
                    "y",
                    base="splent_feature_shop",
                    model_attributes={"Item": {"x": "column"}},
                ),
            ],
            {},
        )
        assert found == []


# ---------------------------------------------------------------------------
# R4 shadows-base
# ---------------------------------------------------------------------------


class TestShadowsBase:
    BASE = {AUTH: BaseFacts(AUTH, model_attributes={"User": {"email", "display_name"}})}

    def test_a_column_never_shadows(self):
        found = find_conflicts(
            [
                refiner(
                    TWOFA,
                    model_attributes={
                        "User": {
                            "email": MixinAttribute("column", marked_override=True)
                        }
                    },
                )
            ],
            self.BASE,
        )
        assert codes(found) == ["shadows-base"]
        conflict = found[0]
        assert conflict.features == (TWOFA, AUTH)
        assert conflict.target == "User.email"
        assert conflict.message == (
            "splent_feature_auth_2fa adds the column email to the model User, "
            "but splent_feature_auth already defines User.email. A refiner "
            "cannot replace a column of its base. Rename it in the mixin."
        )
        assert_plain_sentence(conflict.message)

    def test_a_relationship_never_shadows(self):
        found = find_conflicts(
            [refiner(TWOFA, model_attributes={"User": {"email": "relationship"}})],
            self.BASE,
        )
        assert "cannot replace a relationship of its base" in found[0].message

    def test_an_unmarked_method_is_refused(self):
        """e3: display_name() of the base silently became the refiner's."""
        found = find_conflicts(
            [refiner(TWOFA, model_attributes={"User": {"display_name": "method"}})],
            self.BASE,
        )
        assert codes(found) == ["shadows-base"]
        assert found[0].message == (
            "splent_feature_auth_2fa adds the method display_name to the model "
            "User, but splent_feature_auth already defines User.display_name. "
            "Rename it in the mixin, or mark it with @typing.override if it is "
            "meant to replace the method of the base."
        )

    @pytest.mark.parametrize(
        "kind", ["method", "property", "classmethod", "staticmethod"]
    )
    def test_a_marked_method_like_attribute_may_replace(self, kind):
        found = find_conflicts(
            [
                refiner(
                    TWOFA,
                    model_attributes={
                        "User": {
                            "display_name": MixinAttribute(kind, marked_override=True)
                        }
                    },
                )
            ],
            self.BASE,
        )
        assert found == []

    def test_unknown_base_model_is_not_checked(self):
        found = find_conflicts(
            [refiner(TWOFA, model_attributes={"Group": {"email": "column"}})],
            self.BASE,
        )
        assert found == []

    def test_attribute_twice_and_shadows_are_both_listed(self):
        found = find_conflicts(
            [
                refiner(TWOFA, model_attributes={"User": {"email": "column"}}),
                refiner(SSO, model_attributes={"User": {"email": "column"}}),
            ],
            self.BASE,
        )
        assert sorted(codes(found)) == [
            "attribute-twice",
            "shadows-base",
            "shadows-base",
        ]


# ---------------------------------------------------------------------------
# R5 undeclared-template and R6 missing-template
# ---------------------------------------------------------------------------


class TestTemplates:
    BASE = {
        AUTH: BaseFacts(
            AUTH,
            templates={
                "auth/login_form.html",
                "auth/my_account.html",
                "auth/users.html",
            },
        )
    }

    def test_shipping_a_base_path_without_declaring_it(self):
        """e5: sso declares my_account but also ships login_form and users."""
        found = find_conflicts(
            [
                refiner(
                    SSO,
                    overrides={"templates": ["auth/my_account.html"]},
                    templates={
                        "auth/my_account.html",
                        "auth/login_form.html",
                        "auth/users.html",
                        "sso/only_mine.html",
                    },
                )
            ],
            self.BASE,
        )
        assert codes(found) == ["undeclared-template", "undeclared-template"]
        assert [f.target for f in found] == ["auth/login_form.html", "auth/users.html"]
        assert found[0].features == (SSO, AUTH)
        assert found[0].message == (
            "splent_feature_auth_sso ships the template auth/login_form.html, "
            "which its base splent_feature_auth also ships, without declaring it "
            "as an override. Declare it in [tool.splent.refinement.overrides] "
            "templates, or rename or remove the file."
        )
        assert_plain_sentence(found[0].message)

    def test_declaring_a_template_it_does_not_ship(self):
        found = find_conflicts(
            [
                refiner(
                    TWOFA,
                    overrides={"templates": ["auth/login_form.html"]},
                    templates={"twofa/setup.html"},
                )
            ],
            self.BASE,
        )
        assert codes(found) == ["missing-template"]
        assert found[0].target == "auth/login_form.html"
        assert found[0].message == (
            "splent_feature_auth_2fa declares an override of the template "
            "auth/login_form.html of splent_feature_auth, but does not ship "
            "templates/auth/login_form.html. Add the file, or remove the "
            "declaration."
        )

    def test_declared_and_shipped_is_fine(self):
        found = find_conflicts(
            [
                refiner(
                    TWOFA,
                    overrides={"templates": ["./auth/login_form.html"]},
                    templates={"auth/login_form.html"},
                )
            ],
            self.BASE,
        )
        assert found == []

    def test_unknown_template_facts_are_not_checked(self):
        found = find_conflicts(
            [refiner(TWOFA, overrides={"templates": ["auth/login_form.html"]})],
            self.BASE,
        )
        assert found == []


# ---------------------------------------------------------------------------
# Whole result
# ---------------------------------------------------------------------------


class TestWholeResult:
    def test_rules_come_out_in_a_stable_order(self):
        found = find_conflicts(
            [
                refiner(
                    TWOFA,
                    overrides={"templates": ["auth/login_form.html"]},
                    model_attributes={"User": {"email": "column", "x": "column"}},
                    templates={"auth/users.html"},
                ),
                refiner(
                    SSO,
                    overrides={"templates": ["auth/login_form.html"]},
                    model_attributes={"User": {"x": "column"}},
                ),
                refiner("z", base=TWOFA),
            ],
            {
                AUTH: BaseFacts(
                    AUTH,
                    model_attributes={"User": {"email"}},
                    templates={"auth/login_form.html", "auth/users.html"},
                )
            },
        )
        assert codes(found) == [
            "chain",
            "duplicate-override",
            "attribute-twice",
            "shadows-base",
            "undeclared-template",
            "missing-template",
        ]

    def test_format_lists_every_conflict(self):
        found = [
            Conflict("chain", ("a", "b"), "b", "First."),
            Conflict("chain", ("c", "d"), "d", "Second."),
        ]
        assert format_conflicts(found) == (
            "The refiners of this product collide, so it cannot start.\n"
            "  - First.\n"
            "  - Second."
        )
        assert format_conflicts(found, header="Static check.") == (
            "Static check.\n  - First.\n  - Second."
        )

    def test_real_refiners_of_the_workspace_do_not_collide(self):
        """editions and edition_staff refine events with distinct columns;
        research_projects refines projects. The study checked them by hand."""
        events_list = {
            "events/list.html",
            "events/detail.html",
            "events/admin/list.html",
            "events/admin/form.html",
        }
        found = find_conflicts(
            [
                refiner(
                    "splent_feature_editions",
                    base="splent_feature_events",
                    overrides={"templates": sorted(events_list)},
                    model_attributes={"Event": {"edition_id": "column"}},
                    templates=events_list | {"editions/index.html"},
                ),
                refiner(
                    "splent_feature_edition_staff",
                    base="splent_feature_events",
                    model_attributes={"Event": {"created_by": "column"}},
                    templates={"edition_staff/index.html"},
                ),
            ],
            {
                "splent_feature_events": BaseFacts(
                    "splent_feature_events",
                    model_attributes={"Event": {"id", "title", "published"}},
                    templates=events_list,
                )
            },
        )
        assert found == []


# ---------------------------------------------------------------------------
# validate_refinements reports what the declarations alone show (e1, vE)
# ---------------------------------------------------------------------------


class TestValidatorReportsDeclarationConflicts:
    """The public validator keeps reporting the conflicts its inputs show,
    with the shared wording; the boot asks it not to and runs every rule on
    full facts instead."""

    @staticmethod
    def validate(refinements, extensibles, *, conflicts=True):
        from splent_framework.refinement.parser import (
            parse_extensible,
            parse_refinement,
        )
        from splent_framework.refinement.validator import validate_refinements

        return validate_refinements(
            {name: parse_refinement(raw) for name, raw in refinements.items()},
            {name: parse_extensible(raw) for name, raw in extensibles.items()},
            set(refinements) | set(extensibles),
            conflicts=conflicts,
        )

    def test_a_chain(self):
        """e1 'chain r2 refines r1 refines auth': errors were []."""
        errors = self.validate(
            {
                TWOFA: {"refines": AUTH},
                "splent_feature_auth_2fa_sms": {"refines": TWOFA},
            },
            {AUTH: {"services": ["S"]}},
        )
        assert errors == [c.chain("splent_feature_auth_2fa_sms", TWOFA, AUTH).message]

    def test_a_cycle(self):
        """e1 'cycle r1 refines r2, r2 refines r1': errors were []."""
        errors = self.validate({"r1": {"refines": "r2"}, "r2": {"refines": "r1"}}, {})
        assert len(errors) == 2
        assert "cannot refine each other" in errors[0]

    def test_one_refiner_listing_a_target_twice_is_fine(self):
        """vE: it was reported as 'already overridden by' itself."""
        errors = self.validate(
            {
                TWOFA: {
                    "refines": AUTH,
                    "overrides": {
                        "templates": [
                            {"target": "auth/login_form.html"},
                            {"target": "auth/login_form.html"},
                        ]
                    },
                }
            },
            {AUTH: {"templates": ["auth/login_form.html"]}},
        )
        assert errors == []

    def test_a_target_that_is_not_extensible_is_not_also_a_duplicate(self):
        errors = self.validate(
            {
                TWOFA: {"refines": AUTH, "overrides": {"services": [{"target": "S"}]}},
                SSO: {"refines": AUTH, "overrides": {"services": [{"target": "S"}]}},
            },
            {AUTH: {}},
        )
        assert len(errors) == 2
        assert all("does not declare it as extensible" in e for e in errors)

    def test_the_boot_leaves_conflicts_to_the_full_check(self):
        errors = self.validate(
            {
                TWOFA: {"refines": AUTH, "overrides": {"services": [{"target": "S"}]}},
                SSO: {"refines": AUTH, "overrides": {"services": [{"target": "S"}]}},
            },
            {AUTH: {"services": ["S"]}},
            conflicts=False,
        )
        assert errors == []
