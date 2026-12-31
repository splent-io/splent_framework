"""What an account reads of a list, for the tests of whoever offers it."""

from splent_framework.records import get_records


def records_read_by(app, name: str, user, period_id=None) -> list[dict]:
    """The rows of the list ``name`` that ``user`` reads, by its key."""
    [one] = [found for found in get_records(app) if found.name == name]
    query = one.query(user, period_id)
    if query is None:
        return []
    return one.read(query.order_by(None).order_by(one.key).all(), period_id)
