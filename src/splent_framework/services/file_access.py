# splent_framework/services/file_access.py
#
# Generic access control for protected files (media items stored outside
# static/). The media feature stores WHO owns a restricted file
# (owner_feature + owner_ref columns); the owning feature registers a
# resolver here that decides WHETHER a given user may read it. Media's
# serving route asks resolve_file_access() before sending a single byte.
#
# The contract is deny by default: a restricted file whose owner feature
# registered no resolver, or whose resolver raises, is never served, and
# neither is an object that does not say whether it is public.
#
# NOTE: like the template-hook registry, _resolvers is populated once at app
# startup (init_feature) and read-only during request handling. Registering
# the same owner_feature twice overrides (refinement semantics).

import mimetypes
import os
import unicodedata
from urllib.parse import quote

from flask import abort, current_app, send_file, send_from_directory
from werkzeug.http import dump_options_header

_resolvers: dict[str, object] = {}


def register_file_access_resolver(owner_feature: str, resolver) -> None:
    """Register the access resolver for files owned by ``owner_feature``.

    ``resolver(item, user) -> bool`` receives the media item (duck-typed:
    ``owner_ref`` carries the feature's own reference, e.g. "document:42")
    and the current user (may be anonymous). Return True to allow reading.
    Later calls for the same owner_feature override earlier ones.
    """
    _resolvers[owner_feature] = resolver


def resolve_file_access(item, user) -> bool:
    """Decide whether ``user`` may read ``item``. Deny by default.

    Public items are always readable. Restricted items are readable only if
    the owning feature registered a resolver and it returns truthy; a missing
    owner, a missing resolver or a resolver error all deny. An item without
    an ``access`` attribute is denied too: it used to count as public, so a
    caller that passed the wrong object served a file nobody had cleared.
    """
    access = getattr(item, "access", None)
    if access is None:
        current_app.logger.warning(
            "file access asked for %r, which has no access attribute; denying",
            type(item).__name__,
        )
        return False
    if access == "public":
        return True
    owner = getattr(item, "owner_feature", None)
    resolver = _resolvers.get(owner) if owner else None
    if resolver is None:
        return False
    try:
        return bool(resolver(item, user))
    except Exception:
        current_app.logger.exception(
            "file access resolver for %r failed; denying", owner
        )
        return False


def clear_file_access_resolvers() -> None:
    """Remove all registered resolvers. Intended for use in test teardown."""
    _resolvers.clear()


# Types a browser may render in place without turning the product's own
# origin into an XSS vector. Everything else downloads as an attachment with
# a generic type, because the stored mime came from the uploader.
INLINE_SAFE_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
}


def safe_content_type(mimetype: str) -> tuple[str, str]:
    """Map a stored mime to (served type, disposition).

    text/html or image/svg+xml uploaded by a user would execute in the
    product's origin against the very staff allowed to read protected files,
    so anything outside the inline-safe set is served as an octet-stream
    attachment.
    """
    mimetype = (mimetype or "").split(";")[0].strip().lower()
    if mimetype in INLINE_SAFE_TYPES:
        return mimetype, "inline"
    return "application/octet-stream", "attachment"


def _disposition_params(download_name: str) -> dict[str, str]:
    """Content-Disposition filename parameters, the way send_file builds them.

    WSGI headers must encode as latin-1, so a non-ASCII name gets an ASCII
    fallback in ``filename`` plus the exact name in ``filename*`` (RFC 5987).
    """
    if not download_name:
        return {}
    try:
        download_name.encode("ascii")
    except UnicodeEncodeError:
        simple = unicodedata.normalize("NFKD", download_name)
        simple = simple.encode("ascii", "ignore").decode("ascii")
        # safe = RFC 5987 attr-char
        quoted = quote(download_name, safe="!#$&+-.^_`|~")
        return {"filename": simple, "filename*": f"UTF-8''{quoted}"}
    return {"filename": download_name}


def send_protected_file(
    abs_path: str, base_dir: str, mimetype: str = "", download_name: str = ""
):
    """Send a file that lives OUTSIDE static/, after access was granted.

    Callers must have checked resolve_file_access() first; this helper only
    transports bytes. With PROTECTED_FILES_ACCEL_PREFIX configured (e.g.
    "/_protected") it delegates the transfer to the front nginx via
    X-Accel-Redirect against an internal location that maps that prefix to
    the product's storage (splent_framework.storage) for a file in it, every
    feature's private folder under one location, and to ``base_dir`` for
    one outside it; otherwise Flask streams the file itself.
    """
    abs_path = os.path.realpath(abs_path)
    base_dir = os.path.realpath(base_dir)
    if not abs_path.startswith(base_dir + os.sep):
        abort(404)
    if not os.path.isfile(abs_path):
        abort(404)

    content_type, disposition = safe_content_type(mimetype)
    accel_prefix = current_app.config.get("PROTECTED_FILES_ACCEL_PREFIX", "")
    if accel_prefix:
        rel = os.path.relpath(abs_path, _accel_root(abs_path, base_dir))
        response = current_app.response_class(status=200)
        # nginx percent-decodes this value, so the path must be quoted.
        response.headers["X-Accel-Redirect"] = (
            f"{accel_prefix}/{quote(rel.replace(os.sep, '/'))}"
        )
        response.headers["Content-Type"] = content_type
        response.headers["Content-Disposition"] = dump_options_header(
            disposition, _disposition_params(download_name)
        )
    else:
        response = send_file(
            abs_path,
            mimetype=content_type,
            download_name=download_name or None,
            as_attachment=disposition == "attachment",
            conditional=True,
        )

    response.headers["X-Content-Type-Options"] = "nosniff"
    # Protected bytes must not be stored by any intermediary.
    response.headers["Cache-Control"] = "private, no-store"
    return response


# What a public file may do in the browser that opens it. The browser gives
# it the product's own origin, so a type that runs code (HTML, XML, a script)
# downloads instead of opening, whatever its uploader called it.
_PUBLIC_INLINE_FAMILIES = ("image/", "audio/", "video/", "font/")
_PUBLIC_INLINE_TYPES = {"application/pdf", "text/plain"}

# An SVG has to keep its type, or no <img> would draw it. Opened on its own it
# is a document, and this leaves it its drawing and takes away its scripts.
_SVG_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "font-src data:; sandbox"
)


def send_public_file(folder: str, filename: str, max_age: int = 3600):
    """Send a file anyone may read from ``folder``, uploads included.

    Images, audio, video, fonts, PDF and plain text open in place, an SVG
    with a policy that runs none of its scripts, and anything else downloads.
    A name outside the folder, or of no file, answers 404.
    """
    guessed, encoding = mimetypes.guess_type(filename)
    guessed = guessed or ""
    inline = not encoding and (
        guessed in _PUBLIC_INLINE_TYPES or guessed.startswith(_PUBLIC_INLINE_FAMILIES)
    )
    if inline:
        response = send_from_directory(folder, filename, max_age=max_age)
        if guessed == "image/svg+xml":
            response.headers["Content-Security-Policy"] = _SVG_POLICY
    else:
        response = send_from_directory(
            folder,
            filename,
            max_age=max_age,
            mimetype="application/octet-stream",
            as_attachment=True,
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _accel_root(abs_path: str, base_dir: str) -> str:
    """What the internal location maps to: the storage when the file is in
    it, else ``base_dir``."""
    from splent_framework.storage import storage_root

    try:
        root = os.path.realpath(storage_root())
    except RuntimeError:
        return base_dir
    return root if abs_path.startswith(root + os.sep) else base_dir
