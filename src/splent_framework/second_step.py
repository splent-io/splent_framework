"""Whether a password is enough for an account.

The feature that asks for something more says of whom::

    register_second_step(app, lambda user: service.asks(user) is not None)

and whoever takes a password outside the sign-in page, to give a token for
it, asks first::

    if needs_second_step(user): ...  # refuse, the site asks for the rest

A stolen password would open there what the sign-in page keeps closed.
"""

from __future__ import annotations

from collections.abc import Callable

from flask import current_app

_KEY = "splent_second_step"


def register_second_step(app, needs: Callable) -> None:
    app.extensions.setdefault(_KEY, []).append(needs)


def needs_second_step(user) -> bool:
    return any(needs(user) for needs in current_app.extensions.get(_KEY, ()))
