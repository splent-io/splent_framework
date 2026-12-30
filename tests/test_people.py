"""What people are called, and who did what."""

from types import SimpleNamespace

import pytest

from splent_framework import people
from splent_framework.people import (
    clear_people,
    people_pairs,
    person_name,
    person_names,
    register_people,
    register_person_names,
)
from splent_framework.targets import (
    clear_facts,
    clear_missing,
    facts_of,
    register_fact,
    register_missing,
    what_is_missing,
)

ANA = SimpleNamespace(id=1, email="ana@us.es")
EVA = SimpleNamespace(id=2, email="eva@us.es")


@pytest.fixture(autouse=True)
def nobody():
    names, kept = list(people._names), dict(people._people)
    clear_people()
    yield
    clear_people()
    people._names.extend(names)
    people._people.update(kept)


def test_without_a_name_it_is_the_address():
    assert person_name(ANA) == "ana@us.es" and person_name(None) == ""
    asked = []
    register_person_names(
        lambda ids: asked.append(ids) or {1: "Ana Ruiz", 2: "", 9: "X"}
    )
    assert person_names([ANA, EVA, None]) == {1: "Ana Ruiz", 2: "eva@us.es"}
    assert len(asked) == 1 and person_names([]) == {}


def test_who_did_something():
    assert people_pairs("attended", "talk") == set()
    kept = {(1, 5), (2, 5)}
    register_people(
        "attended",
        lambda key, user: [p for p in kept if key == "talk" and user in (None, p[0])],
    )
    assert people_pairs("attended", "talk") == kept
    assert people_pairs("attended", "talk", 1) == {(1, 5)}
    assert people_pairs("attended", "walk") == set()


def test_what_is_missing():
    clear_missing()
    register_missing(lambda item: "A file" if item == "draft" else None)
    assert what_is_missing("draft") == ["A file"] and what_is_missing("x") == []
    clear_missing()


def test_what_there_is_to_say_of_something():
    clear_facts()
    register_fact(lambda item: "2 hours" if item == "talk" else None)
    assert facts_of("talk") == ["2 hours"] and facts_of("walk") == []
    clear_facts()


def test_whether_somebody_keeps_it():
    assert not people.keeps_people("attended")
    register_people("attended", lambda key, user_id: [])
    assert people.keeps_people("attended")


def test_another_place_that_knows_who():
    people.clear_people()
    shop = people.PeopleSource(
        "shop", "Shop", lambda item: item == 1, lambda item: people.Brought({7})
    )
    people.register_people_source("attended", shop)
    assert people.people_sources("attended", 1) == [shop]
    assert people.people_sources("attended", 2) == []
    assert people.people_sources("signed", 1) == []
    people.clear_people()
    assert people.people_sources("attended", 1) == []
