"""Fields, facets and sorts a search is built from, and the fields one
feature adds to another's documents (splent_framework.search)."""

import pytest
from flask import Flask

from splent_framework.search import (
    LOG_RANGE,
    TERMS,
    clear_search_sources,
    get_search_facets,
    get_search_fields,
    get_search_sorts,
    integer,
    keyword,
    nested,
    register_search_facet,
    register_search_field,
    register_search_sort,
    register_search_source,
    search_document,
    search_documents,
    text,
)


@pytest.fixture(autouse=True)
def clean_registry():
    clear_search_sources()
    yield
    clear_search_sources()


@pytest.fixture
def app():
    app = Flask(__name__)
    with app.app_context():
        yield app


def _files(items):
    register_search_source(
        "files",
        "Files",
        fetch=None,
        resolve=lambda doc_id, user: None,
        items=lambda: items,
        document=lambda item: None
        if item.get("hidden")
        else {"id": item["id"], "title": item["name"]},
        fields={"title": text(boost=2, suggest=True)},
        public=True,
    )


def test_a_field_says_how_it_is_matched():
    assert text(suggest=True).searched
    assert keyword(text=True).searched
    assert not keyword().searched
    assert not integer().searched
    authors = nested(name=text(), orcid=keyword())
    assert dict(authors.properties)["orcid"].kind == "keyword"
    with pytest.raises(ValueError):
        register_search_facet("x", "X", field="x", kind="pie")


def test_another_feature_adds_a_field_to_documents_it_does_not_own(app):
    """factlabel adds the number of features to the files hubfile indexes,
    and neither imports the other."""
    _files([{"id": "1", "name": "a.uvl", "n": 3}, {"id": "2", "name": "b.uvl", "n": 7}])
    register_search_field("files", "features", integer(), value=lambda item: item["n"])

    documents = list(search_documents("files"))

    assert documents == [
        {"id": "1", "title": "a.uvl", "features": 3},
        {"id": "2", "title": "b.uvl", "features": 7},
    ]
    assert set(get_search_fields("files")) == {"title", "features"}


def test_a_batch_field_is_asked_once_per_batch(app):
    calls = []

    def levels(items):
        calls.append(len(items))
        return ["boolean" for _ in items]

    _files([{"id": str(n), "name": f"{n}.uvl"} for n in range(1200)])
    register_search_field("files", "level", keyword(), batch=levels)

    documents = list(search_documents("files"))

    assert len(documents) == 1200 and documents[0]["level"] == "boolean"
    assert calls == [500, 500, 200]


def test_an_item_without_a_document_and_a_failing_field_are_left_out(app):
    _files([{"id": "1", "name": "a.uvl"}, {"id": "2", "name": "b.uvl", "hidden": True}])
    register_search_field("files", "broken", integer(), value=lambda item: 1 / 0)

    assert list(search_documents("files")) == [{"id": "1", "title": "a.uvl"}]
    assert search_document("files", {"id": "3", "name": "c.uvl"}) == {
        "id": "3",
        "title": "c.uvl",
    }


def test_a_source_with_only_fetch_yields_what_it_fetches(app):
    register_search_source(
        "pages",
        "Pages",
        fetch=lambda: [{"id": "p", "title": "Lab 5", "body": ""}],
        resolve=lambda doc_id, user: None,
    )
    register_search_field("pages", "never", integer(), value=lambda item: 1)

    assert list(search_documents("pages")) == [
        {"id": "p", "title": "Lab 5", "body": ""}
    ]


def test_facets_and_sorts_are_listed_in_order_and_by_source():
    register_search_facet(
        "configurations",
        "Configurations",
        field="configurations",
        kind=LOG_RANGE,
        sources=("files",),
        order=30,
    )
    register_search_facet(
        "tags", "Tags", field="tags", kind=TERMS, sources=("datasets",), order=10
    )
    register_search_facet("year", "Year", field="published_at", kind="date", order=20)
    register_search_sort("most_liked", "Most liked", ("likes", "desc"), order=30)
    register_search_sort("newest", "Newest first", ("published_at", "desc"), order=10)

    assert [f.key for f in get_search_facets()] == ["tags", "year", "configurations"]
    assert [f.key for f in get_search_facets("files")] == ["year", "configurations"]
    assert [s.key for s in get_search_sorts()] == ["newest", "most_liked"]
    with pytest.raises(ValueError):
        register_search_sort("bad", "Bad", ("likes", "up"))


def test_a_new_app_starts_with_nothing(app):
    _files([])
    register_search_field("files", "features", integer(), value=lambda item: 1)
    register_search_facet("features", "Features", field="features")
    register_search_sort("newest", "Newest", ("published_at", "desc"))

    clear_search_sources()

    assert get_search_fields("files") == {}
    assert get_search_facets() == [] and get_search_sorts() == []


def test_a_public_source_says_how_a_result_is_shown(app):
    from splent_framework.search import present_search_result

    register_search_source(
        "files",
        "Files",
        fetch=None,
        resolve=lambda doc_id, user: None,
        public=True,
        present=lambda doc: {**doc, "url": "https://hub/" + doc["path"]},
    )
    register_search_source(
        "broken",
        "Broken",
        fetch=None,
        resolve=lambda doc_id, user: None,
        public=True,
        present=lambda doc: doc["missing"],
    )

    assert present_search_result("files", {"path": "a"})["url"] == "https://hub/a"
    assert present_search_result("broken", {"path": "a"}) == {"path": "a"}
    assert present_search_result("nobody", {"path": "a"}) == {"path": "a"}
