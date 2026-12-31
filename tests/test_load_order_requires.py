"""A feature loads after what its contract requires, with no rule in the model."""

import json
import logging

import pytest

from splent_framework.managers.feature_manager import FeatureManager
from splent_framework.managers.feature_order import (
    FeatureLoadOrderResolver,
    required_package,
)

F = "splent_feature_"
RESOLVER = FeatureLoadOrderResolver()


def entries(*names):
    return [f"splent_io/{F}{name}" for name in names]


def order(*names, uvl=None, refines=None, **requires):
    needs = {F + a: [F + b for b in more] for a, more in requires.items()}
    found = RESOLVER.resolve(entries(*names), uvl, refines=refines, requires=needs)
    return [entry.split(F)[1] for entry in found]


@pytest.mark.parametrize(
    "written",
    ["auth", "auth>=1.29.0", "auth ~= 1.2", F + "auth", f"splent_io/{F}auth@v1.0.0"],
)
def test_a_requirement_names_a_package(written):
    assert required_package(written) == F + "auth"


def test_what_is_required_loads_first():
    assert order("reset", "notes", "mail", "auth", reset=["auth", "mail"]) == [
        "notes",
        "mail",
        "auth",
        "reset",
    ]


def test_one_that_is_not_in_the_product_orders_nothing():
    assert order("reset", "auth", reset=["mail"]) == ["reset", "auth"]


def test_with_the_rules_of_the_model(tmp_path):
    uvl = tmp_path / "m.uvl"
    uvl.write_text(
        "features\n\tApp\n\t\toptional\n"
        f"\t\t\tmail {{package '{F}mail'}}\n\t\t\tauth {{package '{F}auth'}}\n"
        "constraints\n\tmail => auth\n"
    )
    assert order("reset", "mail", "auth", uvl=str(uvl), reset=["mail"]) == [
        "auth",
        "mail",
        "reset",
    ]


def test_two_that_require_each_other_still_start(caplog):
    with caplog.at_level(logging.WARNING):
        found = order("a", "b", "c", "d", a=["b"], b=["c"], c=["a"], d=["d"])
    assert found == ["c", "b", "a", "d"]
    assert f"{F}c requires {F}a" in caplog.text


def test_a_refinement_wins_over_a_requirement(caplog):
    found = order("two", "one", refines={F + "two": F + "one"}, one=["two"])
    assert found == ["one", "two"]
    assert "already loads after it" in caplog.text


def test_what_starts_after_what():
    found = RESOLVER.dependencies(
        entries("reset", "auth"), None, requires={F + "reset": [F + "auth"]}
    )
    assert found == dict(zip(entries("reset", "auth"), [entries("auth"), []]))


def test_it_is_read_from_the_feature_and_from_a_built_image(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKING_DIR", str(tmp_path))
    here = tmp_path / "features" / "splent_io" / f"{F}reset"
    here.mkdir(parents=True)
    (here / "pyproject.toml").write_text(
        '[tool.splent.contract.requires]\nfeatures = ["auth>=1.2", 3]\n'
    )
    (tmp_path / "splent.contracts.json").write_text(
        json.dumps(
            {
                "format": 1,
                "features": {
                    f"{F}mail": {"requires": {"features": ["settings"]}},
                    f"{F}old": {},
                },
            }
        )
    )
    found = FeatureManager.read_requires(str(tmp_path), entries("reset", "mail", "old"))
    assert found == {
        f"{F}reset": [f"{F}auth"],
        f"{F}mail": [f"{F}settings"],
        f"{F}old": [],
    }
