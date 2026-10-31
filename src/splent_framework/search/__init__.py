"""What a product can be searched for, declared by the features that own it.

``search_registry`` holds the sources (what each feature has, who may see
each hit, and how its documents are built) and the fields other features
add to them; ``schema`` how each part of a document is matched and what a
reader narrows by and orders by. A search feature reads both and never
imports the features that registered them.
"""

from splent_framework.search.schema import (  # noqa: F401
    BOOLEAN_FACET,
    DATE_FACET,
    LOG_RANGE,
    RANGE,
    TERMS,
    Facet,
    Field,
    Sort,
    boolean,
    date,
    get_search_facet,
    get_search_facets,
    get_search_sort,
    get_search_sorts,
    integer,
    keyword,
    nested,
    number,
    register_search_facet,
    register_search_sort,
    text,
)
from splent_framework.search.search_registry import (  # noqa: F401
    clear_search_sources,
    get_search_fields,
    get_search_source,
    get_search_sources,
    present_search_result,
    register_search_field,
    register_search_source,
    search_document,
    search_documents,
)
