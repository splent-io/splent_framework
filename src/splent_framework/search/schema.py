# splent_framework/search/schema.py
#
# How a source's documents are searched and narrowed, said in words no
# engine owns. A feature declares that a title is text worth three times the
# body and is matched as the reader types, that the authors are a list of
# names and affiliations, that a model has a number of features; a search
# feature turns that into its engine's mapping and queries. The framework
# never names Elasticsearch, so a hub of feature models and a hub of BPMN
# diagrams declare their own fields the same way and the same search serves
# both.
#
# Three things are declared here:
#
#   fields   what a document holds and how each part is matched
#            (text, keyword, nested, integer, number, date, boolean)
#   facets   what a reader narrows by, with how many results each choice
#            leaves (TERMS, RANGE, LOG_RANGE, BOOLEAN, DATE)
#   sorts    the orders a reader picks from
#
# Facets and sorts are registered apart from the sources, by key, so the
# feature that knows a number (factlabel, the features of a model) adds the
# facet over a source it does not own (hubfile's files). Registering a key
# again replaces it, the refinement semantics of every registry.

from dataclasses import dataclass, field as dataclass_field

TEXT = "text"
KEYWORD = "keyword"
NESTED = "nested"
INTEGER = "integer"
NUMBER = "number"
DATE = "date"
BOOLEAN = "boolean"

KINDS = frozenset({TEXT, KEYWORD, NESTED, INTEGER, NUMBER, DATE, BOOLEAN})


@dataclass(frozen=True)
class Field:
    """How one part of a document is kept and matched.

    ``boost`` weighs a match in it against the others. ``suggest`` matches
    it while the reader is still typing a word, by its beginning. ``text``
    makes a keyword (a tag, a type) matched by the words typed as well as
    narrowed by exactly. ``parts`` splits a name at its underscores, dots
    and dashes, so "model_v2.uvl" is found by "model", "v2" or "uvl".
    ``properties`` are the parts of a NESTED field, one entry each of a
    list (the authors of a dataset).
    """

    kind: str
    boost: float = 1.0
    suggest: bool = False
    text: bool = False
    properties: tuple = ()
    parts: bool = False

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError(f"Unknown field kind {self.kind!r}.")

    @property
    def searched(self) -> bool:
        """Whether the words a reader types are looked for in it."""
        return self.kind == TEXT or (self.kind == KEYWORD and self.text)


def text(boost: float = 1.0, suggest: bool = False, parts: bool = False) -> Field:
    return Field(TEXT, boost=boost, suggest=suggest, parts=parts)


def keyword(text: bool = False, boost: float = 1.0) -> Field:
    return Field(KEYWORD, boost=boost, text=text)


def nested(**properties: Field) -> Field:
    return Field(NESTED, properties=tuple(sorted(properties.items())))


def integer() -> Field:
    return Field(INTEGER)


def number() -> Field:
    return Field(NUMBER)


def date() -> Field:
    return Field(DATE)


def boolean() -> Field:
    return Field(BOOLEAN)


# ── Facets ────────────────────────────────────────────────────────────────

#: Values with how many results each leaves, several at once (tags, a type).
TERMS = "terms"
#: A least and a most (the number of features).
RANGE = "range"
#: Orders of magnitude, for numbers that span many (configurations).
LOG_RANGE = "log_range"
#: Yes or no (satisfiable).
BOOLEAN_FACET = "boolean"
#: A year, or from one day to another.
DATE_FACET = "date"

FACET_KINDS = frozenset({TERMS, RANGE, LOG_RANGE, BOOLEAN_FACET, DATE_FACET})


@dataclass(frozen=True)
class Facet:
    """What a reader narrows by.

    ``field`` is the field it narrows (a contributed one or a source's own),
    ``sources`` the sources whose documents have it, all of them when empty.
    ``group`` gathers facets under a heading on the page ("Models",
    "Datasets"), and ``order`` places it among the others, lower first.
    ``size`` caps the values a TERMS facet lists. ``labels`` names the
    values a TERMS facet stores as codes: a dict, or ``(value) -> label``
    for names only known later (a type another feature registers).
    """

    key: str
    label: object
    field: str
    kind: str = RANGE
    sources: tuple = ()
    group: object = None
    order: int = 100
    size: int = 10
    labels: dict = dataclass_field(default_factory=dict)
    help: object = None

    def __post_init__(self):
        if self.kind not in FACET_KINDS:
            raise ValueError(f"Unknown facet kind {self.kind!r}.")

    def applies_to(self, source_key: str) -> bool:
        return not self.sources or source_key in self.sources

    def label_of(self, value):
        """What a page calls one of its values."""
        if callable(self.labels):
            try:
                return self.labels(value) or value
            except Exception:
                return value
        return self.labels.get(value, value)


@dataclass(frozen=True)
class Sort:
    """An order of the results: ``clauses`` as ``(field, "asc"|"desc")``,
    or the reserved field ``_score`` for the best match."""

    key: str
    label: object
    clauses: tuple
    order: int = 100


_facets: dict[str, Facet] = {}
_sorts: dict[str, Sort] = {}


def register_search_facet(
    key: str,
    label,
    *,
    field: str,
    kind: str = RANGE,
    sources=(),
    group=None,
    order: int = 100,
    size: int = 10,
    labels=None,
    help=None,
) -> Facet:
    facet = Facet(
        key,
        label,
        field,
        kind,
        tuple(sources),
        group,
        order,
        size,
        labels if callable(labels) else dict(labels or {}),
        help,
    )
    _facets[key] = facet
    return facet


def get_search_facet(key: str) -> Facet | None:
    return _facets.get(key)


def get_search_facets(source_key: str | None = None) -> list[Facet]:
    """Every facet, or those of one source, in the order of their controls."""
    found = [
        facet
        for facet in _facets.values()
        if source_key is None or facet.applies_to(source_key)
    ]
    return sorted(found, key=lambda facet: (facet.order, facet.key))


def register_search_sort(key: str, label, *clauses, order: int = 100) -> Sort:
    """``register_search_sort("most_liked", _l("Most liked"), ("likes", "desc"))``."""
    for clause in clauses:
        if (
            not isinstance(clause, tuple)
            or len(clause) != 2
            or clause[1] not in ("asc", "desc")
        ):
            raise ValueError(
                f"A sort clause is (field, 'asc' or 'desc'), not {clause!r}."
            )
    sort = Sort(key, label, tuple(clauses), order)
    _sorts[key] = sort
    return sort


def get_search_sort(key: str) -> Sort | None:
    return _sorts.get(key)


def get_search_sorts() -> list[Sort]:
    return sorted(_sorts.values(), key=lambda sort: (sort.order, sort.key))


def clear_search_schema() -> None:
    """Remove every facet and sort. For test teardown and a new app."""
    _facets.clear()
    _sorts.clear()
