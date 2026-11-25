# splent_framework/search/search_registry.py
#
# What a product can be searched for, declared by the features that own the
# material. A content feature says what it has; a search feature decides how
# to find it. Neither imports the other, so a product can install one, both
# or neither, and a search feature written today works with a content
# feature written next year.
#
# The seam is three callables per source, and the split between them is the
# whole point:
#
#   fetch()                        every document, for building an index
#   resolve(doc_id, user)          may this reader see this, and how is it
#                                  shown
#   find(term, user, scope=None)   optional, search without an index
#
# A source may also say where a search can be narrowed to, which is what
# turns one box into "search this course" without the search feature ever
# learning what a course is:
#
#   scopes(user)            the narrowings this reader may pick
#   current_scope()         the one the reader is already standing in
#
# Both belong to the feature that owns the material, because both are
# answers about its own URLs and its own visibility rules.
#
# ``resolve`` is where visibility is decided, and it is asked at request
# time, once per candidate, by the feature that owns the material. An index
# is a cache: it is stale between the moment material is withheld and the
# moment it is reindexed, and a search that trusted the index would answer
# with the title of an unreleased exam. Titles leak as much as bodies do, so
# the index is only ever allowed to propose candidates.
#
# Deny by default, exactly like the file access registry: an unknown source,
# a missing resolver, a resolver that raises, all drop the candidate.
#
# NOTE: like the other registries, _sources is populated once at app startup
# (init_feature) and read-only during request handling. Registering the same
# key twice overrides, which is the refinement semantics used everywhere.

from collections.abc import Mapping

from flask import current_app

_sources: dict[str, dict] = {}


def register_search_source(
    key: str,
    label: str,
    fetch,
    resolve,
    find=None,
    resolve_many=None,
    scopes=None,
    current_scope=None,
    order: int = 100,
    *,
    items=None,
    document=None,
    fields=None,
    public: bool = False,
    card: str | None = None,
    present=None,
) -> None:
    """Declare that this feature has material worth searching.

    Args:
        key: stable identifier, normally the feature's short name
            ("courses"). It is the index name a search feature derives and
            the value it stores on every hit, so it must not change once
            anything has been indexed.
        label: human name for the group of results ("Pages"). Translated at
            render time by whoever displays it, so pass the untranslated
            string or a lazy one.
        fetch: ``() -> iterable[dict]`` yielding every document, for a full
            reindex. Each document is ``{"id": str, "title": str, "body":
            str}`` and may carry ``"url"``, ``"scope"`` and any extra fields
            the feature wants stored. ``scope`` is the key of the place this
            document belongs to, one of the keys ``scopes`` offers, and it
            is what a narrowed search filters on. Visibility is NOT part of
            a document: an index that recorded who may read what would be
            wrong the moment somebody withheld a page.
        resolve: ``(doc_id, user) -> dict | None``. The authority. Return a
            presentable result for this reader, or None to drop it. The
            returned dict carries at least ``title`` and ``url``, and
            normally ``snippet``. Called once per candidate, so it should be
            a primary key lookup and not a scan.
        find: optional ``(term, user, scope=None) -> list[dict]`` for
            products with no search engine installed, or whose engine is
            down. Same return shape as ``resolve``. A source that omits it
            simply contributes nothing when there is no index. When a scope
            arrives, the answer must be narrowed to it: without an index
            there is nothing else standing between the reader and the whole
            site.
        resolve_many: optional ``(doc_ids, user) -> dict[doc_id, result]``,
            answering a whole page of candidates at once and leaving out
            what this reader may not see. Worth implementing, because a
            search asks about far more candidates than it shows: a
            resolver called in a loop turns one query into hundreds, and
            the time it takes then depends on how much withheld material
            matched, which is a signal a reader should not be able to
            measure. Falls back to ``resolve`` per id when absent.
        scopes: optional ``(user) -> iterable[dict]`` naming the places a
            search may be narrowed to, as ``{"key": str, "label": str}`` in
            display order. Already filtered to what this reader may see,
            because the list is rendered in a selector and a course that
            has not been announced yet is a course whose name the selector
            would announce.
        current_scope: optional ``() -> str | None`` saying where the
            reader is standing right now, read out of the request. It is
            this feature's job and not the search feature's: only the
            feature that owns ``/courses/se101-20252026/pages/lab-5`` knows
            that the second segment names a course, and a search feature
            that took the URL apart itself would be guessing at another
            feature's routing, would guess wrong the day the product serves
            it under a different word, and would have to guess again for
            every content feature ever written. Return None when the reader
            is somewhere this source knows nothing about.
        order: lower sorts first when results are grouped by source.
        items: optional ``() -> iterable`` of the objects to index, with
            ``document``. Given both, the documents are built from them, and
            another feature can add a field to each (register_search_field),
            which a ``fetch`` of finished dicts does not allow.
        document: ``(item) -> dict | None``, the document of one item, in the
            shape ``fetch`` yields, or None for one that is not indexed.
        fields: optional ``{name: Field}`` (schema.text(), keyword(), ...)
            saying how each part of a document is matched and narrowed. A
            field not named is stored and not searched.
        public: True when everything this source indexes may be read by
            anyone, the published datasets of a hub. A search feature may
            then answer from the index itself, with exact counts per facet,
            instead of asking ``resolve`` about every candidate. Left False,
            the index only ever proposes, as above.
        card: optional template that draws one result of this source.
        present: optional ``(document) -> dict``, what a page or an API
            shows of one result of a public source read from the index: its
            absolute address, its dates and sizes in words. Without it, the
            document as it was stored.
    """
    _sources[key] = {
        "key": key,
        "label": label,
        "fetch": fetch,
        "resolve": resolve,
        "resolve_many": resolve_many,
        "find": find,
        "scopes": scopes,
        "current_scope": current_scope,
        "order": order,
        "items": items,
        "document": document,
        "fields": dict(fields or {}),
        "public": bool(public),
        "card": card,
        "present": present,
    }


def get_search_sources() -> list[dict]:
    """Every registered source, in display order."""
    return sorted(_sources.values(), key=lambda s: (s["order"], s["key"]))


def get_search_source(key: str) -> dict | None:
    return _sources.get(key)


def resolve_search_hit(key: str, doc_id, user):
    """Turn one candidate into a result this reader may see, or None.

    Deny by default: a source nobody registered, and a resolver that raises,
    both drop the candidate rather than showing it.
    """
    source = _sources.get(key)
    if source is None:
        return None
    try:
        return source["resolve"](doc_id, user)
    except Exception:
        current_app.logger.exception(
            "search resolver for %r failed on %r; dropping the hit", key, doc_id
        )
        return None


def resolve_search_hits(key: str, doc_ids, user) -> dict:
    """Turn a page of candidates into the results this reader may see.

    Returns ``{doc_id: result}`` holding only what survived, so the caller
    can keep the engine's ranking by walking ``doc_ids`` and looking each
    one up. A source that registered ``resolve_many`` answers in one go;
    otherwise this asks ``resolve`` per id, which is correct but costs a
    query per candidate.

    Deny by default all the way through: an unknown source answers nothing,
    a batch resolver that raises or answers with anything but a dict
    answers nothing, a batch answer for an id nobody asked about is
    dropped, and a single resolver that raises drops only its own
    candidate.
    """
    source = _sources.get(key)
    if source is None:
        return {}

    batch = source.get("resolve_many")
    if batch is not None:
        asked = list(doc_ids)
        try:
            answered = batch(asked, user) or {}
            if not isinstance(answered, Mapping):
                raise TypeError(
                    f"resolve_many must return a dict, not {type(answered).__name__}"
                )
            wanted = set(asked)
            return {
                doc_id: result
                for doc_id, result in answered.items()
                if result and doc_id in wanted
            }
        except Exception:
            current_app.logger.exception(
                "search batch resolver for %r failed; dropping the whole page", key
            )
            return {}

    resolved = {}
    for doc_id in doc_ids:
        result = resolve_search_hit(key, doc_id, user)
        if result:
            resolved[doc_id] = result
    return resolved


def get_search_scopes(user) -> list[dict]:
    """Everywhere this reader may narrow a search to, in source order.

    Merged into one flat list rather than kept per source, because a reader
    picks a place to look and does not care which feature holds it. A key
    offered twice is kept once: two features covering the same material, a
    course's pages and a course's attachments, name the same narrowing, and
    a selector listing it twice looks broken.

    The empty key is left to whoever renders the selector, since it means
    "do not narrow at all" and no source owns that.

    Deny by default, as everywhere else here: a source whose scopes() raises
    contributes none rather than taking the whole selector down.
    """
    merged: list[dict] = []
    seen: set[str] = set()
    for source in get_search_sources():
        offer = source.get("scopes")
        if offer is None:
            continue
        try:
            offered = list(offer(user) or ())
        except Exception:
            current_app.logger.exception(
                "search source %r failed to say where it can be narrowed to; "
                "leaving it out of the selector",
                source["key"],
            )
            continue
        for scope in offered:
            if not isinstance(scope, dict):
                continue
            key = str(scope.get("key") or "").strip()
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append({"key": key, "label": str(scope.get("label") or key)})
    return merged


def get_current_scope() -> str | None:
    """Where the reader is standing, according to the first source that knows.

    Sources are asked in display order and the first non-None answer wins.
    A source that does not recognise the request says None, which is the
    ordinary answer: on any given page at most one feature owns the URL.

    Deny by default here means answering None: a source whose reading of the
    request raises leaves the search unnarrowed, which shows the reader more
    than they asked for rather than hiding what they wanted.
    """
    for source in get_search_sources():
        report = source.get("current_scope")
        if report is None:
            continue
        try:
            scope = report()
        except Exception:
            current_app.logger.exception(
                "search source %r failed to say where the reader is; "
                "searching everything instead",
                source["key"],
            )
            continue
        if scope is not None:
            return str(scope)
    return None


# ── Fields other features add to a source's documents ────────────────────

_contributions: dict[str, dict[str, dict]] = {}

#: How many items a document batch holds, for the fields computed per batch.
BATCH = 500


def register_search_field(
    source_key: str, name: str, field, value=None, *, batch=None
) -> None:
    """Add the field ``name`` to every document of ``source_key``.

    The feature that knows a value adds it to documents it does not own:
    factlabel the number of features of each file hubfile indexes, uvl the
    language level of each model. ``value(item)`` gives it for one item of
    the source; ``batch(items)`` for a list of them at once, as a list in
    the same order, so that indexing thousands of files does not ask the
    database once per file. One of the two is needed. ``field`` is a
    schema.Field saying how it is narrowed and matched.

    It only reaches sources registered with ``items`` and ``document``.
    """
    if value is None and batch is None:
        raise ValueError("A search field needs value(item) or batch(items).")
    _contributions.setdefault(source_key, {})[name] = {
        "name": name,
        "field": field,
        "value": value,
        "batch": batch,
    }


def get_search_fields(source_key: str) -> dict:
    """The fields of a source's documents, its own and those others add."""
    source = _sources.get(source_key)
    fields = dict(source["fields"]) if source else {}
    for name, contribution in _contributions.get(source_key, {}).items():
        fields[name] = contribution["field"]
    return fields


def _contributed(source_key: str, items: list) -> list[dict]:
    """The added fields of each of ``items``, in order. A contributor that
    fails leaves its field out of this batch and is logged: one feature's
    bug costs that field, not the whole index."""
    extra = [{} for _ in items]
    for name, contribution in _contributions.get(source_key, {}).items():
        try:
            if contribution["batch"] is not None:
                values = list(contribution["batch"](items))
                if len(values) != len(items):
                    raise ValueError(
                        f"batch gave {len(values)} values for {len(items)} items"
                    )
            else:
                values = [contribution["value"](item) for item in items]
        except Exception:
            current_app.logger.exception(
                "search field %r of %r failed; indexing without it", name, source_key
            )
            continue
        for fields, value in zip(extra, values):
            if value is not None:
                fields[name] = value
    return extra


def search_documents(source_key: str, items=None):
    """Every document of a source, or of ``items`` of it, ready to index.

    From ``items`` and ``document`` with the fields other features add,
    BATCH items at a time; from ``fetch`` for a source that only has that.
    """
    source = _sources.get(source_key)
    if source is None:
        return
    if source["items"] is None or source["document"] is None:
        if items is None and source["fetch"] is not None:
            yield from source["fetch"]() or ()
        return
    pending = []
    for item in source["items"]() if items is None else items:
        pending.append(item)
        if len(pending) == BATCH:
            yield from _documents_of(source, pending)
            pending = []
    if pending:
        yield from _documents_of(source, pending)


def _documents_of(source: dict, items: list):
    built = []
    for item in items:
        document = source["document"](item)
        if document is not None:
            built.append((item, document))
    if not built:
        return
    extra = _contributed(source["key"], [item for item, _ in built])
    for (_, document), fields in zip(built, extra):
        yield {**document, **fields}


def search_document(source_key: str, item) -> dict | None:
    """The document of one item, for indexing it when it changes."""
    return next(iter(search_documents(source_key, [item])), None)


def present_search_result(source_key: str, document: dict) -> dict:
    """What is shown of one result of a public source: its ``present`` of
    the stored document, or the document itself. A presenter that fails
    gives the stored document, logged: a search does not fail on one hit."""
    source = _sources.get(source_key)
    if source is None or source.get("present") is None:
        return dict(document)
    try:
        return source["present"](dict(document))
    except Exception:
        current_app.logger.exception(
            "search presenter of %r failed; showing the stored document", source_key
        )
        return dict(document)


def clear_search_sources() -> None:
    """Remove every source, every added field, facet and sort. For test
    teardown and for an app that starts again."""
    from splent_framework.search.schema import clear_search_schema

    _sources.clear()
    _contributions.clear()
    clear_search_schema()
