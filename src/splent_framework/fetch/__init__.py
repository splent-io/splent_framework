"""A fetch from the server of an address someone else chose.

A feature that reads a URL a visitor, an editor or an imported page gave it
(a model to import, an image for the media library) makes the server read
it, so without care anyone who can type a URL reads the server's own
network: the database, the cloud's metadata service. fetch() reads one
address and refuses the rest:

- http or https, with no user name or password in the address;
- a host the caller allows, by its exact name, or any host when it allows
  ``None``;
- every address the host resolves to public: no private, loopback,
  link-local, multicast or reserved one, an IPv4 address inside an IPv6 one
  included;
- the connection made to the address that was checked, never to a second
  lookup, so a name that resolves elsewhere the next time (DNS rebinding)
  reaches nothing new; https still checks the certificate of the host;
- no redirect followed unless the caller allows some, and then each one is
  checked as the first address was;
- at most ``max_bytes``, within ``timeout`` seconds in all.

The answer is the body (bytes) with the ``content_type`` and the ``url`` it
came from. The connection is made with http.client and not urllib, which
also reads proxies from the environment and follows redirects on its own.
"""

import http.client
import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass
from urllib import parse as urllib_parse

__all__ = ["FetchError", "Fetched", "Target", "check", "fetch"]

#: The chunk the body is read in.
CHUNK = 64 * 1024


class FetchError(ValueError):
    """Why an address was not fetched, as a user can read it. ``status`` is
    the HTTP status the address answered, when it answered one."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Target:
    """An address that passed the checks, and the address to connect to."""

    scheme: str
    host: str
    port: int
    path: str
    address: str


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast


class Fetched(bytes):
    """The body of an answer, with what it is and where it came from."""

    content_type: str = ""
    url: str = ""

    def __new__(cls, body: bytes, content_type: str = "", url: str = ""):
        fetched = super().__new__(cls, body)
        fetched.content_type = content_type
        fetched.url = url
        return fetched


def check(url: str, allowed_hosts) -> Target:
    """The target ``url`` names, or FetchError: another scheme, a host off
    ``allowed_hosts`` (None allows any), or a host that resolves to an
    address that is not public."""
    parsed = urllib_parse.urlsplit((url or "").strip())
    if parsed.scheme not in {"http", "https"}:
        raise FetchError("The address must use HTTP or HTTPS.")
    if parsed.username or parsed.password:
        raise FetchError("The address may not carry a user name or a password.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise FetchError("The address names no host.")
    if allowed_hosts is not None:
        allowed = [name.lower().rstrip(".") for name in allowed_hosts]
        if host not in allowed:
            raise FetchError(
                f"Files can only be fetched from {', '.join(allowed) or 'no host'}."
            )
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise FetchError("The address names a port that is not a number.") from exc
    try:
        addresses = [
            info[4][0]
            for info in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        ]
    except (socket.gaierror, UnicodeError) as exc:
        raise FetchError("The address could not be reached.") from exc
    if not addresses:
        raise FetchError("The address could not be reached.")
    for address in addresses:
        if not _public(address):
            raise FetchError("The address leads to a place that is not public.")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    # As a browser does with an address that is typed or pasted: accents and
    # spaces are encoded, and what was encoded already stays as it is.
    path = urllib_parse.quote(path, safe="/%:=&?~#+!$,;'@()*[]")
    return Target(parsed.scheme, host, port, path, addresses[0])


def _connection(target: Target, timeout: float):
    """An HTTP(S) connection to ``target.host`` that opens its socket to the
    address that was checked. The host stays the connection's own, so https
    sends it (SNI) and checks the certificate against it."""
    if target.scheme == "https":
        connection = http.client.HTTPSConnection(
            target.host,
            target.port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
    else:
        connection = http.client.HTTPConnection(
            target.host, target.port, timeout=timeout
        )

    # http.client opens its socket through this attribute, with (host, port).
    def create_connection(address, timeout=None, source_address=None):
        return socket.create_connection(
            (target.address, address[1]), timeout, source_address
        )

    connection._create_connection = create_connection
    return connection


def _left(deadline: float) -> float:
    """Seconds left before ``deadline``, or FetchError once it passed."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise FetchError("The file took too long to arrive.")
    return left


def fetch(
    url: str,
    *,
    allowed_hosts,
    max_bytes: int,
    timeout: float,
    user_agent: str = "SPLENT safe fetch",
    max_redirects: int = 0,
    headers: dict[str, str] | None = None,
) -> Fetched:
    """The body at ``url``, at most ``max_bytes`` of it, within ``timeout``
    seconds in all, or FetchError saying why not (see the module doc).
    ``headers`` go to the first address only, as they may carry a key.

    Every wait on the socket (connecting, the headers, each read of the
    body) gets only the time left, and the body is read as it arrives, so a
    server that sends it a byte at a time cannot stretch the limit."""
    deadline = time.monotonic() + timeout
    for _hop in range(max_redirects + 1):
        target = check(url, allowed_hosts)
        connection = _connection(target, _left(deadline))
        try:
            try:
                connection.request(
                    "GET",
                    target.path,
                    headers={
                        "User-Agent": user_agent,
                        "Accept": "*/*",
                        **((not _hop and headers) or {}),
                    },
                )
                response = connection.getresponse()
            except (OSError, http.client.HTTPException) as exc:
                raise FetchError("The address could not be reached.") from exc
            if 300 <= response.status < 400:
                location = (
                    getattr(response, "getheader", lambda _n: None)("Location") or ""
                ).strip()
                if not max_redirects or not location:
                    raise FetchError(
                        "The address redirects elsewhere, and redirects are not followed."
                    )
                url = urllib_parse.urljoin(url, location)
                continue
            if response.status != 200:
                raise FetchError(
                    f"The file could not be fetched (HTTP {response.status}).",
                    status=response.status,
                )
            chunks, size = [], 0
            read = getattr(response, "read1", None) or response.read
            while True:
                left = _left(deadline)
                sock = getattr(connection, "sock", None)
                if sock is not None:
                    sock.settimeout(left)
                try:
                    chunk = read(CHUNK)
                except TimeoutError as exc:
                    raise FetchError("The file took too long to arrive.") from exc
                except (OSError, http.client.HTTPException) as exc:
                    raise FetchError("The file could not be read to the end.") from exc
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise FetchError(f"The file is larger than {max_bytes} bytes.")
                chunks.append(chunk)
            header = (
                getattr(response, "getheader", lambda _n: None)("Content-Type") or ""
            )
            return Fetched(b"".join(chunks), header.split(";")[0].strip(), url)
        finally:
            connection.close()
    raise FetchError("The address redirects too many times.")
