"""A key per purpose, derived from SECRET_KEY (PL-9).

A product signs its sessions, its CSRF tokens, the one-time tokens its
links carry and its signed URLs. With SECRET_KEY doing all of it, a key
that leaks through one of them (a token signed by a careless feature, a
debug page that printed it) forges every other, and rotating it for one
reason ends all of them at once. With ``SPLENT_DERIVED_KEYS`` on, each
purpose signs with a key of its own, derived from SECRET_KEY with
HKDF-SHA256 (RFC 5869), so SECRET_KEY itself signs nothing and one purpose's
key says nothing of another's:

- ``sessions``: what Flask and its extensions read from ``SECRET_KEY``, so
  app.config["SECRET_KEY"] becomes this key at start. Flask's session
  cookie, Flask-Session's signer and Flask-Login's remember-me cookie sign
  with it, and so does whatever still reads SECRET_KEY directly instead of
  asking for its purpose;
- ``csrf``: Flask-WTF's ``WTF_CSRF_SECRET_KEY``, unless the product set one;
- ``tokens``: the one-time tokens a link carries (a confirmation, a sign-up
  link), for a feature that asks :func:`purpose_key` or :func:`serializer`;
- ``signed_urls``: the URLs that open something for a while.

A feature may name a purpose of its own (``auth.throttle``): any name of
small letters, digits, ``.``, ``_`` and ``-``. The four above are the
framework's.

Off, the default, nothing changes: SECRET_KEY stays what the environment
says and signs everything, as before, and :func:`purpose_key` answers
SECRET_KEY for every purpose, so a feature can ask for its purpose's key
now and sign exactly as it did until a product turns the switch on.

Turning it on is a rotation for everything signed before: every session
and remember-me cookie ends, and every link signed with SECRET_KEY opens
nothing. Do it when keys rotate anyway, as at a migration (DM-1), or accept
that everyone signs in again. SECRET_KEY stays the one secret to keep and
to rotate; the derived keys are never stored anywhere.
"""

import hashlib
import hmac
import re

from flask import current_app

#: The setting that turns the derivation on.
SETTING = "SPLENT_DERIVED_KEYS"
#: Where an app keeps its keys, when the derivation is on.
EXTENSION = "splent_keys"

SESSIONS = "sessions"
CSRF = "csrf"
TOKENS = "tokens"
SIGNED_URLS = "signed_urls"
#: The purposes the framework names.
PURPOSES = (SESSIONS, CSRF, TOKENS, SIGNED_URLS)

#: What a purpose may be called.
PURPOSE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")

# HKDF's salt: fixed, so the same SECRET_KEY gives the same keys in every
# process of a deployment, and named, so no other scheme that derives from
# the same secret gives the same keys.
_SALT = b"splent_framework/derived-keys/v1"
# The bytes of a derived key, 256 bits, written as 64 hex characters.
_LENGTH = 32


def hkdf_sha256(
    ikm: bytes, info: bytes, length: int = _LENGTH, salt: bytes = b""
) -> bytes:
    """HKDF with HMAC-SHA256 (RFC 5869): ``length`` bytes from the input key
    material ``ikm`` for the context ``info``."""
    if not 0 < length <= 255 * hashlib.sha256().digest_size:
        raise ValueError("HKDF-SHA256 gives from 1 to 8160 bytes")
    prk = hmac.new(salt or bytes(hashlib.sha256().digest_size), ikm, hashlib.sha256)
    prk = prk.digest()
    okm, block, counter = b"", b"", 1
    while len(okm) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        okm += block
        counter += 1
    return okm[:length]


def _check(purpose: str) -> str:
    if not isinstance(purpose, str) or not PURPOSE.match(purpose):
        raise ValueError(
            f"{purpose!r} is not a purpose: small letters, digits, '.', '_' and "
            "'-', starting with a letter"
        )
    return purpose


def derive(secret_key, purpose: str) -> str:
    """The key of ``purpose`` derived from ``secret_key``, as 64 hex
    characters."""
    if isinstance(secret_key, str):
        secret_key = secret_key.encode("utf-8")
    info = b"splent:" + _check(purpose).encode("ascii")
    return hkdf_sha256(secret_key, info, salt=_SALT).hex()


class KeyRing:
    """The keys of one app, derived from its SECRET_KEY, which only the
    ring keeps once the derivation is on."""

    def __init__(self, secret_key):
        if not secret_key:
            raise RuntimeError(
                f"{SETTING} is on, and there is no SECRET_KEY to derive the keys from."
            )
        self._secret_key = secret_key
        self._keys = {}

    def key(self, purpose: str) -> str:
        if purpose not in self._keys:
            self._keys[purpose] = derive(self._secret_key, purpose)
        return self._keys[purpose]

    def __repr__(self):
        return f"<KeyRing {sorted(self._keys)}>"


def is_on(app=None) -> bool:
    """Whether ``app`` (the current one by default) signs with derived keys."""
    app = app or current_app
    return app.extensions.get(EXTENSION) is not None


def init_app(app) -> None:
    """Derive the keys of ``app`` when SPLENT_DERIVED_KEYS is on, and put
    them where Flask and Flask-WTF read theirs. The app factory calls it
    once every layer of the configuration is in. Off, it does nothing."""
    if not app.config.get(SETTING):
        app.extensions.setdefault(EXTENSION, None)
        return
    if app.extensions.get(EXTENSION) is not None:
        # Already derived: SECRET_KEY is the sessions' key by now.
        return
    ring = KeyRing(app.config.get("SECRET_KEY"))
    app.extensions[EXTENSION] = ring
    app.config["SECRET_KEY"] = ring.key(SESSIONS)
    if not app.config.get("WTF_CSRF_SECRET_KEY"):
        app.config["WTF_CSRF_SECRET_KEY"] = ring.key(CSRF)


def purpose_key(purpose: str, app=None):
    """The key ``purpose`` signs with in ``app`` (the current one by
    default): derived from SECRET_KEY when SPLENT_DERIVED_KEYS is on,
    SECRET_KEY itself when it is off."""
    _check(purpose)
    app = app or current_app
    ring = app.extensions.get(EXTENSION)
    if ring is None:
        return app.config["SECRET_KEY"]
    return ring.key(purpose)


def serializer(purpose: str, salt: str, app=None, **options):
    """An itsdangerous URLSafeTimedSerializer that signs with the key of
    ``purpose``, salted with ``salt``, as a feature builds one for the
    tokens its links carry::

        from splent_framework.keys import TOKENS, serializer

        token = serializer(TOKENS, "signup-link").dumps(payload)
    """
    from itsdangerous import URLSafeTimedSerializer

    return URLSafeTimedSerializer(purpose_key(purpose, app), salt=salt, **options)


__all__ = [
    "CSRF",
    "EXTENSION",
    "PURPOSES",
    "SESSIONS",
    "SETTING",
    "SIGNED_URLS",
    "TOKENS",
    "KeyRing",
    "derive",
    "hkdf_sha256",
    "init_app",
    "is_on",
    "purpose_key",
    "serializer",
]
