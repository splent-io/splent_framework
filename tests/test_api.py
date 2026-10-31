"""What every API of a product answers the same way (splent_framework.api)."""

from datetime import datetime, timedelta

import pytest
from flask import Blueprint, Flask, abort, jsonify
from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from splent_framework.api import (
    PROBLEM,
    Problem,
    conditional,
    deprecate,
    init_app,
    page_answer,
    paginate,
    read_limit,
)
from splent_framework.db import db as _db


class Paper(_db.Model):
    __tablename__ = "api_papers"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(50))
    published_at: Mapped[datetime] = mapped_column(DateTime)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        PROPAGATE_EXCEPTIONS=False,
    )

    @app.errorhandler(404)
    def page_for_people(error):
        return "<html>Not here</html>", 404

    @app.route("/api/v2/papers")
    def papers():
        order = [(Paper.published_at, "desc"), (Paper.id, "asc")]
        page = paginate(
            Paper.query,
            order,
            read_limit(default=2, most=5),
            _cursor(),
            total=True,
        )
        return page_answer([{"id": p.id} for p in page.items], page)

    @app.route("/api/v2/papers/<int:paper_id>", methods=["GET", "DELETE"])
    def paper(paper_id):
        if paper_id == 0:
            abort(404)
        if paper_id == 1:
            abort(409, "It is published.")
        if paper_id == 2:
            raise Problem(422, "invalid_title", errors={"title": "Too long."})
        if paper_id == 3:
            raise RuntimeError("password=hunter2")
        return conditional(jsonify(id=paper_id))

    @app.route("/papers/<int:paper_id>")
    def page(paper_id):
        abort(404)

    legacy = Blueprint("legacy", __name__, url_prefix="/api/v1")

    @legacy.route("/papers/<int:paper_id>")
    def old_paper(paper_id):
        abort(404)

    @legacy.errorhandler(404)
    def old_format(error):
        return jsonify(error="not found"), 404

    deprecate(
        legacy,
        since=datetime(2026, 11, 1),
        sunset=datetime(2027, 6, 1),
        successor="/api/v2/papers",
    )
    app.register_blueprint(legacy)

    init_app(app)
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        yield app
        _db.drop_all()


def _cursor():
    from flask import request

    return request.args.get("cursor")


def _seed(count):
    start = datetime(2026, 1, 1)
    for number in range(count):
        # Two papers on each day: the id breaks the tie.
        _db.session.add(
            Paper(title=f"p{number}", published_at=start + timedelta(days=number // 2))
        )
    _db.session.commit()


def test_an_address_nobody_serves_is_a_problem_not_a_page(app):
    answer = app.test_client().get("/api/v2/nothing")
    assert answer.status_code == 404
    assert answer.mimetype == PROBLEM
    assert answer.json == {
        "type": "about:blank",
        "title": "Not found",
        "status": 404,
        "code": "not_found",
        "instance": "/api/v2/nothing",
    }


def test_a_method_it_does_not_take_says_which_it_does(app):
    answer = app.test_client().post("/api/v2/papers/7")
    assert answer.status_code == 405
    assert answer.mimetype == PROBLEM
    assert answer.json["code"] == "method_not_allowed"
    assert set(answer.headers["Allow"].split(", ")) >= {"GET", "DELETE"}


def test_an_abort_with_words_says_them(app):
    client = app.test_client()
    assert "detail" not in client.get("/api/v2/papers/0").json
    answer = client.get("/api/v2/papers/1")
    assert answer.status_code == 409
    assert answer.json["detail"] == "It is published."


def test_a_problem_of_a_view_names_the_fields(app):
    answer = app.test_client().get("/api/v2/papers/2")
    assert answer.status_code == 422
    assert answer.json["code"] == "invalid_title"
    assert answer.json["errors"] == {"title": "Too long."}


def test_a_failure_nobody_caught_never_tells_its_text(app):
    answer = app.test_client().get("/api/v2/papers/3")
    assert answer.status_code == 500
    assert answer.mimetype == PROBLEM
    assert answer.json["code"] == "internal_error"
    assert "hunter2" not in answer.get_data(as_text=True)


def test_pages_for_people_stay_pages(app):
    answer = app.test_client().get("/papers/3")
    assert answer.status_code == 404
    assert answer.get_data(as_text=True) == "<html>Not here</html>"


def test_an_api_with_its_own_errors_keeps_them(app):
    answer = app.test_client().get("/api/v1/papers/3")
    assert answer.status_code == 404
    assert answer.json == {"error": "not found"}


def test_pages_follow_one_another_without_gaps_or_repeats(app):
    _seed(7)
    client = app.test_client()
    seen, url, pages = [], "/api/v2/papers?limit=3", 0
    while url:
        answer = client.get(url)
        assert answer.status_code == 200
        seen += [row["id"] for row in answer.json["data"]]
        assert answer.json["page"] == {"limit": 3, "total": 7}
        url = answer.json["links"].get("next")
        pages += 1
    assert pages == 3
    # Newest day first, and within a day the lower id first.
    assert seen == [7, 5, 6, 3, 4, 1, 2]


def test_a_row_that_comes_in_meanwhile_does_not_shift_the_next_page(app):
    _seed(4)
    client = app.test_client()
    first = client.get("/api/v2/papers?limit=2").json
    _db.session.add(Paper(title="new", published_at=datetime(2027, 1, 1)))
    _db.session.commit()
    second = client.get(first["links"]["next"]).json
    assert [row["id"] for row in first["data"] + second["data"]] == [3, 4, 1, 2]


def test_the_links_go_in_the_header_too(app):
    _seed(3)
    answer = app.test_client().get("/api/v2/papers?limit=2")
    link = answer.headers["Link"]
    assert 'rel="self"' in link and 'rel="next"' in link
    following = app.test_client().get(answer.json["links"]["next"])
    assert "next" not in following.json["links"]
    assert following.json["links"]["first"].endswith("/api/v2/papers?limit=2")


@pytest.mark.parametrize("limit", ["0", "6", "many"])
def test_a_limit_out_of_range_is_named(app, limit):
    answer = app.test_client().get(f"/api/v2/papers?limit={limit}")
    assert answer.status_code == 400
    assert answer.json["errors"] == {"limit": "A whole number from 1 to 5."}


@pytest.mark.parametrize("cursor", ["nonsense", "WzFd"])
def test_a_cursor_it_did_not_give_out_is_refused(app, cursor):
    answer = app.test_client().get(f"/api/v2/papers?cursor={cursor}")
    assert answer.status_code == 400
    assert answer.json["code"] == "invalid_cursor"


def test_a_client_that_holds_the_answer_gets_304(app):
    client = app.test_client()
    first = client.get("/api/v2/papers/9")
    tag = first.headers["ETag"]
    assert first.headers["Cache-Control"] == "public, max-age=60"
    # A shared cache keeps the public answer apart from a token's.
    assert "Authorization" in first.headers["Vary"]
    again = client.get("/api/v2/papers/9", headers={"If-None-Match": tag})
    assert again.status_code == 304
    assert again.get_data() == b""
    other = client.get("/api/v2/papers/8", headers={"If-None-Match": tag})
    assert other.status_code == 200


def test_an_api_with_a_successor_says_so_and_when_it_goes(app):
    answer = app.test_client().get("/api/v1/papers/3")
    assert answer.headers["Deprecation"] == "@1793491200"
    assert answer.headers["Sunset"] == "Tue, 01 Jun 2027 00:00:00 GMT"
    assert answer.headers["Link"] == '</api/v2/papers>; rel="successor-version"'


def test_work_that_goes_on_points_at_where_to_follow_it(app):
    from splent_framework.api import accepted

    with app.test_request_context("/api/v2/papers/9/publication", method="POST"):
        answer = accepted("/api/v2/papers/9/publication", {"status": "pending"}, 10)
    assert answer.status_code == 202
    assert answer.headers["Location"] == "/api/v2/papers/9/publication"
    assert answer.headers["Retry-After"] == "10"
    assert answer.json == {"status": "pending"}


def test_a_problem_carries_members_of_its_own(app):
    """A refused token's reason, a limit reached: RFC 9457 extension
    members, which never replace a standard one."""
    from splent_framework.api import Problem, problem_response

    with app.test_request_context("/api/v2/tokens"):
        answer = problem_response(
            Problem(
                401,
                "token_revoked",
                "The token was revoked.",
                extra={"reason": "revoked", "status": 999},
            )
        )
    body = answer.get_json()
    assert body["reason"] == "revoked"
    assert body["status"] == 401


def test_451_has_its_title_and_code():
    from splent_framework.api import _CODES, _TITLES

    assert (_TITLES[451], _CODES[451]) == (
        "Unavailable for legal reasons",
        "unavailable_for_legal_reasons",
    )


def test_the_problem_schema_documents_every_member():
    from splent_framework.api import PROBLEM_SCHEMA

    assert set(PROBLEM_SCHEMA["required"]) == {"type", "title", "status", "code"}
    assert {"detail", "instance", "errors"} <= set(PROBLEM_SCHEMA["properties"])
    # Extension members (Problem's extra) are allowed.
    assert PROBLEM_SCHEMA["additionalProperties"] is True


def test_a_page_reads_the_values_of_its_order_as_it_is_told(app):
    """A row of a joined query does not carry a joined table's column as an
    attribute; value_of reads it."""
    _seed(4)
    read = []

    def value_of(row, column):
        read.append(column.key)
        return getattr(row, column.key)

    order = [(Paper.published_at, "desc"), (Paper.id, "asc")]
    with app.test_request_context("/api/v2/papers"):
        page = paginate(Paper.query, order, 2, value_of=value_of)
    assert page.next_cursor
    assert read == ["published_at", "id"]
