"""A fetch from the server reads only where it may (splent_framework.fetch).
uvl's import by URL fetched any http(s) address: any host, any address (the
hub's own network, the cloud's metadata service), redirects followed and no
size limit."""

import io
import socket
from unittest.mock import MagicMock, patch

import pytest

from splent_framework import fetch as safe_fetch
from splent_framework.fetch import FetchError

RAW = "https://raw.githubusercontent.com/acme/models/main/model.uvl"
HOSTS = ["ide.flamapy.org", "raw.githubusercontent.com"]
PUBLIC = "185.199.108.133"


def _resolving_to(*addresses):
    return patch.object(
        safe_fetch.socket,
        "getaddrinfo",
        return_value=[(None, None, None, "", (a, 443)) for a in addresses],
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/model.uvl",
        "http://localhost:5000/model.uvl",
        "http://hub_app_db:3306/model.uvl",
        "https://evil.example.org/model.uvl",
        "https://raw.githubusercontent.com.evil.example/model.uvl",
        "file:///etc/passwd.uvl",
        "ftp://raw.githubusercontent.com/model.uvl",
        "https://user:secret@raw.githubusercontent.com/model.uvl",
    ],
)
def test_an_address_off_the_allowlist_is_refused_before_any_lookup(url):
    with (
        patch.object(safe_fetch.socket, "getaddrinfo") as lookup,
        pytest.raises(FetchError),
    ):
        safe_fetch.check(url, HOSTS)

    lookup.assert_not_called()


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "172.18.0.3",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",
        "224.0.0.1",
        "::1",
        "fe80::1%eth0",
        "fc00::1",
        "::ffff:127.0.0.1",
    ],
)
def test_an_allowed_host_that_resolves_to_a_place_that_is_not_public_is_refused(
    address,
):
    with (
        _resolving_to(address),
        pytest.raises(FetchError, match="not public"),
    ):
        safe_fetch.check(RAW, HOSTS)


def test_one_address_that_is_not_public_is_enough():
    with _resolving_to(PUBLIC, "10.0.0.5"), pytest.raises(FetchError):
        safe_fetch.check(RAW, HOSTS)


def test_an_allowed_public_host_passes_with_its_address():
    with _resolving_to(PUBLIC):
        target = safe_fetch.check(RAW + "?ref=main", ["RAW.githubusercontent.com."])

    assert (target.scheme, target.host, target.port) == (
        "https",
        "raw.githubusercontent.com",
        443,
    )
    assert target.path == "/acme/models/main/model.uvl?ref=main"
    assert target.address == PUBLIC


@pytest.mark.parametrize(
    "written, sent",
    [
        ("/año/diseño.uvl", "/a%C3%B1o/dise%C3%B1o.uvl"),
        ("/my model.uvl?tag=canción", "/my%20model.uvl?tag=canci%C3%B3n"),
        ("/a%C3%B1o.uvl?a=1&b=x%2Fy", "/a%C3%B1o.uvl?a=1&b=x%2Fy"),
        ("/@acme/(x)*,;'!$+~[1]:=", "/@acme/(x)*,;'!$+~[1]:="),
    ],
)
def test_an_address_with_accents_or_spaces_is_sent_encoded(written, sent):
    """http.client refused it with an UnicodeEncodeError, a 500."""
    with _resolving_to(PUBLIC):
        assert safe_fetch.check(f"https://{HOSTS[1]}{written}", HOSTS).path == sent


def test_a_host_that_does_not_resolve_is_refused():
    with (
        patch.object(safe_fetch.socket, "getaddrinfo", side_effect=socket.gaierror),
        pytest.raises(FetchError, match="could not be reached"),
    ):
        safe_fetch.check(RAW, HOSTS)


class _Response(io.BytesIO):
    def __init__(self, body=b"", status=200):
        super().__init__(body)
        self.status = status


def _fetch_answering(response, url=RAW, **limits):
    """fetch() against a connection that answers ``response``."""
    connection = MagicMock()
    connection.getresponse.return_value = response
    limits = {"max_bytes": 1000, "timeout": 5, **limits}
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=connection) as opened,
    ):
        body = safe_fetch.fetch(url, allowed_hosts=HOSTS, **limits)
    return body, connection, opened


def test_the_body_is_fetched_from_the_address_that_was_checked():
    body, connection, opened = _fetch_answering(_Response(b"features"))

    assert body == b"features"
    target = opened.call_args.args[0]
    assert target.address == PUBLIC
    connection.request.assert_called_once()
    assert connection.request.call_args.args[:2] == (
        "GET",
        "/acme/models/main/model.uvl",
    )
    connection.close.assert_called_once()


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_no_redirect_is_followed(status):
    with pytest.raises(FetchError, match="redirects are not followed"):
        _fetch_answering(_Response(status=status))


def test_an_http_error_reads_as_a_message():
    with pytest.raises(FetchError, match="HTTP 404") as error:
        _fetch_answering(_Response(status=404))
    assert error.value.status == 404


def test_the_fetch_stops_at_the_size_limit():
    with pytest.raises(FetchError, match="larger than 1000"):
        _fetch_answering(_Response(b"x" * 200_000))


def test_the_fetch_stops_at_its_time_limit():
    # The clock reads 0 until the body is being read, then 100.
    times = iter([0, 0, 0, 100])

    def clock():
        return next(times, 100)

    with (
        patch.object(safe_fetch.time, "monotonic", clock),
        pytest.raises(FetchError, match="too long"),
    ):
        _fetch_answering(_Response(b"x" * 200_000), max_bytes=10**9, timeout=5)


def test_each_wait_on_the_socket_gets_only_the_time_left():
    connection = MagicMock()
    connection.getresponse.return_value = _Response(b"features")
    times = iter([0, 1, 3.5, 3.5, 4])

    with (
        patch.object(safe_fetch.time, "monotonic", lambda: next(times, 4)),
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=connection) as opened,
    ):
        safe_fetch.fetch(RAW, allowed_hosts=HOSTS, max_bytes=100, timeout=5)

    assert opened.call_args.args[1] == 4  # connecting: 5 less the 1 gone
    assert connection.sock.settimeout.call_args_list[0].args[0] == 1.5


def test_a_read_that_times_out_says_so():
    connection = MagicMock()
    response = MagicMock(status=200)
    response.read1.side_effect = TimeoutError
    connection.getresponse.return_value = response
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=connection),
        pytest.raises(FetchError, match="too long"),
    ):
        safe_fetch.fetch(RAW, allowed_hosts=HOSTS, max_bytes=100, timeout=5)


def test_a_connection_that_fails_reads_as_unreachable():
    connection = MagicMock()
    connection.request.side_effect = ConnectionRefusedError
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=connection),
        pytest.raises(FetchError, match="could not be reached"),
    ):
        safe_fetch.fetch(RAW, allowed_hosts=HOSTS, max_bytes=10, timeout=1)


def test_the_socket_opens_to_the_checked_address_and_keeps_the_host():
    """DNS rebinding: a second lookup could answer an address of the hub's
    own network. The socket goes to the one that was checked, and the
    connection keeps the host name for SNI and the certificate."""
    target = safe_fetch.Target("https", "raw.githubusercontent.com", 443, "/", PUBLIC)
    connection = safe_fetch._connection(target, 5)
    with patch.object(safe_fetch.socket, "create_connection") as create:
        connection._create_connection(("raw.githubusercontent.com", 443), 5, None)

    assert create.call_args.args[0] == (PUBLIC, 443)
    assert connection.host == "raw.githubusercontent.com"


# ── Any public host, and redirects when asked for ────────────────────


def test_without_an_allowlist_any_public_host_passes():
    with _resolving_to(PUBLIC):
        target = safe_fetch.check("https://cdn.example.org/photo.jpg", None)
    assert target.host == "cdn.example.org"


def test_without_an_allowlist_a_place_that_is_not_public_is_still_refused():
    with (
        _resolving_to("169.254.169.254"),
        pytest.raises(FetchError, match="not public"),
    ):
        safe_fetch.check("http://metadata.example/latest", None)


class _Answer(_Response):
    def __init__(self, body=b"", status=200, headers=None):
        super().__init__(body, status)
        self.headers = headers or {}

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


def test_the_answer_says_what_it_is_and_where_it_came_from():
    body, _connection, _opened = _fetch_answering(
        _Answer(b"img", headers={"Content-Type": "image/png; charset=binary"})
    )
    assert body == b"img"
    assert body.content_type == "image/png"
    assert body.url == RAW


def test_a_redirect_allowed_is_followed_and_checked_again():
    first = MagicMock()
    first.getresponse.return_value = _Answer(
        status=302, headers={"Location": "https://ide.flamapy.org/model.uvl"}
    )
    second = MagicMock()
    second.getresponse.return_value = _Answer(b"features")
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", side_effect=[first, second]) as opened,
    ):
        body = safe_fetch.fetch(
            RAW, allowed_hosts=HOSTS, max_bytes=100, timeout=5, max_redirects=2
        )

    assert body == b"features"
    assert body.url == "https://ide.flamapy.org/model.uvl"
    assert [call.args[0].host for call in opened.call_args_list] == [
        "raw.githubusercontent.com",
        "ide.flamapy.org",
    ]


def test_a_redirect_to_a_place_that_is_not_public_is_refused():
    first = MagicMock()
    first.getresponse.return_value = _Answer(
        status=301, headers={"Location": "http://localhost/admin"}
    )
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=first),
        pytest.raises(FetchError),
    ):
        safe_fetch.fetch(
            RAW, allowed_hosts=None, max_bytes=100, timeout=5, max_redirects=2
        )


def test_redirects_have_an_end():
    loop = MagicMock()
    loop.getresponse.return_value = _Answer(status=302, headers={"Location": RAW})
    with (
        _resolving_to(PUBLIC),
        patch.object(safe_fetch, "_connection", return_value=loop),
        pytest.raises(FetchError, match="too many times"),
    ):
        safe_fetch.fetch(
            RAW, allowed_hosts=HOSTS, max_bytes=100, timeout=5, max_redirects=2
        )
