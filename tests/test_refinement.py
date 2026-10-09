"""Tests for the refinement system: registry, parser, and validator."""

from splent_framework.refinement.registry import (
    RefinementEntry,
    RefinementRegistry,
)
from splent_framework.refinement.parser import (
    parse_extensible,
    parse_refinement,
    ExtensibleContract,
    RefinementConfig,
)
from splent_framework.refinement.validator import validate_refinements


# ── Registry ──────────────────────────────────────────────────────────────────


class TestRefinementRegistry:
    def test_empty_registry(self):
        reg = RefinementRegistry()
        assert reg.all_entries() == []
        assert reg.get_overrides("auth", "service") == []
        assert reg.get_bases() == set()
        assert reg.get_refiners() == set()

    def test_register_and_retrieve(self):
        reg = RefinementRegistry()
        entry = RefinementEntry(
            refiner="auth_2fa",
            base="auth",
            category="service",
            target="AuthenticationService",
            replacement="AuthenticationService2FA",
        )
        reg.register(entry)

        assert len(reg.all_entries()) == 1
        assert reg.get_overrides("auth", "service") == [entry]
        assert reg.get_overrides("auth", "template") == []
        assert reg.get_overrides("other", "service") == []
        assert reg.is_refiner("auth_2fa")
        assert not reg.is_refiner("auth")
        assert "auth" in reg.get_bases()

    def test_multiple_entries(self):
        reg = RefinementRegistry()
        e1 = RefinementEntry(
            refiner="auth_2fa",
            base="auth",
            category="service",
            target="AuthService",
            replacement="AuthService2FA",
        )
        e2 = RefinementEntry(
            refiner="auth_2fa",
            base="auth",
            category="template",
            target="auth/login.html",
        )
        reg.register(e1)
        reg.register(e2)

        assert len(reg.all_entries()) == 2
        assert reg.get_overrides("auth", "service") == [e1]
        assert reg.get_overrides("auth", "template") == [e2]
        assert reg.get_all_for_base("auth") == {
            "service": [e1],
            "template": [e2],
        }

    def test_clear(self):
        reg = RefinementRegistry()
        reg.register(
            RefinementEntry(
                refiner="x",
                base="y",
                category="service",
                target="S",
            )
        )
        assert len(reg.all_entries()) == 1
        reg.clear()
        assert len(reg.all_entries()) == 0
        assert reg.get_bases() == set()


# ── Parser ────────────────────────────────────────────────────────────────────


class TestParseExtensible:
    def test_empty_dict(self):
        ext = parse_extensible({})
        assert ext.services == []
        assert ext.templates == []
        assert ext.models == []
        assert ext.hooks == []
        assert ext.routes is False

    def test_full_declaration(self):
        ext = parse_extensible(
            {
                "services": ["AuthenticationService"],
                "templates": ["auth/login_form.html", "auth/signup_form.html"],
                "models": ["User"],
                "hooks": ["layout.anonymous_sidebar"],
                "routes": True,
            }
        )
        assert ext.services == ["AuthenticationService"]
        assert ext.templates == ["auth/login_form.html", "auth/signup_form.html"]
        assert ext.models == ["User"]
        assert ext.hooks == ["layout.anonymous_sidebar"]
        assert ext.routes is True

    def test_missing_keys_default(self):
        ext = parse_extensible({"services": ["Svc"]})
        assert ext.services == ["Svc"]
        assert ext.templates == []
        assert ext.routes is False


class TestParseRefinement:
    def test_no_refines_returns_none(self):
        assert parse_refinement({}) is None
        assert parse_refinement({"overrides": {}}) is None

    def test_minimal_refinement(self):
        config = parse_refinement({"refines": "splent_feature_auth"})
        assert config is not None
        assert config.refines == "splent_feature_auth"
        assert config.overrides_services == []
        assert config.extends_models == []

    def test_full_refinement(self):
        raw = {
            "refines": "splent_feature_auth",
            "overrides": {
                "services": [
                    {"target": "AuthService", "replacement": "AuthService2FA"}
                ],
                "templates": [{"target": "auth/login.html"}],
                "hooks": [{"target": "layout.sidebar"}],
            },
            "extends": {
                "models": [{"target": "User", "mixin": "User2FAMixin"}],
                "routes": [{"blueprint": "auth", "module": "routes_2fa"}],
            },
        }
        config = parse_refinement(raw)
        assert config.refines == "splent_feature_auth"
        assert len(config.overrides_services) == 1
        assert config.overrides_services[0].target == "AuthService"
        assert config.overrides_services[0].replacement == "AuthService2FA"
        assert len(config.overrides_templates) == 1
        assert config.overrides_templates[0].target == "auth/login.html"
        assert len(config.extends_models) == 1
        assert config.extends_models[0].mixin == "User2FAMixin"
        assert len(config.adds_routes) == 1
        assert config.adds_routes[0].blueprint == "auth"


# ── Validator ─────────────────────────────────────────────────────────────────


class TestValidator:
    def _ext(self, **kwargs) -> ExtensibleContract:
        return ExtensibleContract(**kwargs)

    def _ref(self, refines, **kwargs) -> RefinementConfig:
        return RefinementConfig(refines=refines, **kwargs)

    def test_valid_service_override(self):
        from splent_framework.refinement.parser import RefinementOverride

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    overrides_services=[
                        RefinementOverride("AuthService", "AuthService2FA")
                    ],
                )
            },
            extensibles={"auth": self._ext(services=["AuthService"])},
            known_features={"auth", "auth_2fa"},
        )
        assert errors == []

    def test_invalid_service_not_extensible(self):
        from splent_framework.refinement.parser import RefinementOverride

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    overrides_services=[RefinementOverride("AuthService", "X")],
                )
            },
            extensibles={"auth": self._ext()},  # empty extensible
            known_features={"auth", "auth_2fa"},
        )
        assert len(errors) == 1
        assert "does not declare it as extensible" in errors[0]

    def test_base_feature_not_in_product(self):
        errors = validate_refinements(
            refinements={"auth_2fa": self._ref("auth")},
            extensibles={},
            known_features={"auth_2fa"},  # auth not here
        )
        assert len(errors) == 1
        assert "not declared in the product" in errors[0]

    def test_duplicate_override_detected(self):
        from splent_framework.refinement.parser import RefinementOverride

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    overrides_services=[RefinementOverride("AuthService", "X")],
                ),
                "auth_sso": self._ref(
                    "auth",
                    overrides_services=[RefinementOverride("AuthService", "Y")],
                ),
            },
            extensibles={"auth": self._ext(services=["AuthService"])},
            known_features={"auth", "auth_2fa", "auth_sso"},
        )
        # The rule lives in refinement/conflicts.py now (duplicate-override),
        # shared with the boot check and the CLI.
        assert errors == [
            "auth_2fa and auth_sso both override the service AuthService of "
            "auth. Only one refiner may override it. Keep the override in one "
            "of them, or declare them incompatible in the UVL with "
            "!(auth_2fa & auth_sso)."
        ]

    def test_valid_template_override(self):
        from splent_framework.refinement.parser import RefinementOverride

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    overrides_templates=[RefinementOverride("auth/login.html")],
                )
            },
            extensibles={"auth": self._ext(templates=["auth/login.html"])},
            known_features={"auth", "auth_2fa"},
        )
        assert errors == []

    def test_valid_model_extension(self):
        from splent_framework.refinement.parser import RefinementModelExtension

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    extends_models=[RefinementModelExtension("User", "User2FAMixin")],
                )
            },
            extensibles={"auth": self._ext(models=["User"])},
            known_features={"auth", "auth_2fa"},
        )
        assert errors == []

    def test_route_addition_not_allowed(self):
        from splent_framework.refinement.parser import RefinementRouteAddition

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    adds_routes=[RefinementRouteAddition("auth", "routes_2fa")],
                )
            },
            extensibles={"auth": self._ext(routes=False)},
            known_features={"auth", "auth_2fa"},
        )
        assert len(errors) == 1
        assert "does not declare routes as extensible" in errors[0]

    def test_route_addition_allowed(self):
        from splent_framework.refinement.parser import RefinementRouteAddition

        errors = validate_refinements(
            refinements={
                "auth_2fa": self._ref(
                    "auth",
                    adds_routes=[RefinementRouteAddition("auth", "routes_2fa")],
                )
            },
            extensibles={"auth": self._ext(routes=True)},
            known_features={"auth", "auth_2fa"},
        )
        assert errors == []

    def test_no_refinements_passes(self):
        errors = validate_refinements(
            refinements={},
            extensibles={"auth": self._ext(services=["X"])},
            known_features={"auth"},
        )
        assert errors == []

    def test_feature_without_extensible_blocks_all(self):
        from splent_framework.refinement.parser import RefinementOverride

        errors = validate_refinements(
            refinements={
                "x": self._ref(
                    "auth",
                    overrides_services=[RefinementOverride("Svc", "Svc2")],
                )
            },
            extensibles={},  # auth has no extensible declaration
            known_features={"auth", "x"},
        )
        assert len(errors) == 1
        assert "does not declare it as extensible" in errors[0]


# ── Shape errors (P16-10) ─────────────────────────────────────────────────────
#
# A malformed declaration used to crash startup with a bare KeyError,
# TypeError or AttributeError that named neither the feature nor the key.
# The parser now raises ValueError with the key path below [tool.splent],
# which the FeatureManager reports in "Refinement validation failed:".


class TestParseRefinementShapeErrors:
    def _raises(self, raw, message):
        import pytest

        with pytest.raises(ValueError) as exc_info:
            parse_refinement(raw)
        assert str(exc_info.value) == message

    def test_refinement_not_a_table(self):
        self._raises(["x"], "refinement must be a table, got list")

    def test_refines_must_be_a_string(self):
        self._raises(
            {"refines": ["splent_feature_auth"]},
            "refinement.refines must be a string naming the base feature, got list",
        )

    def test_overrides_without_refines(self):
        self._raises(
            {"overrides": {"templates": [{"target": "a.html"}]}},
            'refinement declares overrides or extends but no "refines"',
        )

    def test_overrides_not_a_table(self):
        self._raises(
            {"refines": "base", "overrides": [1]},
            "refinement.overrides must be a table, got list",
        )

    def test_extends_not_a_table(self):
        self._raises(
            {"refines": "base", "extends": "models"},
            "refinement.extends must be a table, got str",
        )

    def test_category_not_a_list(self):
        self._raises(
            {"refines": "base", "overrides": {"templates": "a.html"}},
            "refinement.overrides.templates must be a list of tables, got str",
        )

    def test_item_not_a_table(self):
        self._raises(
            {"refines": "base", "overrides": {"services": [{"target": "S"}, "T"]}},
            "refinement.overrides.services[1] must be a table, got str",
        )

    def test_override_missing_target(self):
        self._raises(
            {"refines": "base", "overrides": {"templates": [{"replacement": "x"}]}},
            'refinement.overrides.templates[0] is missing "target"',
        )

    def test_model_missing_mixin(self):
        self._raises(
            {"refines": "base", "extends": {"models": [{"target": "User"}]}},
            'refinement.extends.models[0] is missing "mixin"',
        )

    def test_route_missing_module(self):
        self._raises(
            {"refines": "base", "extends": {"routes": [{"blueprint": "auth"}]}},
            'refinement.extends.routes[0] is missing "module"',
        )

    def test_route_missing_blueprint(self):
        self._raises(
            {"refines": "base", "extends": {"routes": [{"module": "r"}]}},
            'refinement.extends.routes[0] is missing "blueprint"',
        )


class TestParseExtensibleShapeErrors:
    def _raises(self, raw, message):
        import pytest

        with pytest.raises(ValueError) as exc_info:
            parse_extensible(raw)
        assert str(exc_info.value) == message

    def test_not_a_table(self):
        self._raises(["services"], "contract.extensible must be a table, got list")

    def test_list_key_not_a_list(self):
        self._raises(
            {"templates": "a.html"},
            "contract.extensible.templates must be a list, got str",
        )

    def test_routes_not_a_bool(self):
        self._raises(
            {"routes": "false"},
            "contract.extensible.routes must be true or false, got str",
        )


class TestRefinementEntryRefinerImport:
    def test_defaults_to_empty_and_stays_frozen(self):
        import dataclasses

        import pytest

        entry = RefinementEntry(
            refiner="r", base="b", category="model", target="User", replacement="M"
        )
        assert entry.refiner_import == ""
        with pytest.raises(dataclasses.FrozenInstanceError):
            entry.refiner_import = "x"

    def test_carries_the_refiner_import_name(self):
        entry = RefinementEntry(
            refiner="splent_feature_x",
            base="b",
            category="model",
            target="User",
            replacement="M",
            refiner_import="my_org.splent_feature_x",
        )
        assert entry.refiner_import == "my_org.splent_feature_x"
