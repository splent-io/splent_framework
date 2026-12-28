"""Cross-site request forgery, which the product had no protection against.

Nothing registered CSRFProtect, so the only forms that checked a token were
the ones whose feature happened to build a FlaskForm. Forty writes across
sixteen features accepted a POST from anywhere, the media library's delete
among them: a page on another site, opened in a tab by a logged-in member
of staff, could empty it.

Registered in the framework rather than per feature, because a protection
each feature has to remember is a protection sixteen features forgot.
"""

import pytest
from flask import Flask

from splent_framework.managers.csrf_manager import CSRFManager


def make_app(enabled=True):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "test"
    app.config["WTF_CSRF_ENABLED"] = enabled

    @app.route("/delete-everything", methods=["POST"])
    def destructive():
        return "gone"

    @app.route("/token")
    def token():
        """Stands in for a page with a form on it.

        The token has to come from a page the same session was served.
        Minting one on the side and posting it back would prove nothing
        about whether the two ends agree.
        """
        from flask_wtf.csrf import generate_csrf

        return generate_csrf()

    CSRFManager(app)
    return app


class TestAWriteFromNowhere:
    def test_a_post_without_a_token_is_refused(self):
        app = make_app()
        response = app.test_client().post("/delete-everything")
        assert response.status_code == 400

    def test_a_post_with_the_token_goes_through(self):
        app = make_app()
        client = app.test_client()
        token = client.get("/token").get_data(as_text=True)

        response = client.post("/delete-everything", data={"csrf_token": token})
        assert response.status_code == 200

    def test_the_header_form_works_too(self):
        """What an AJAX call sends, the live preview among them."""
        app = make_app()
        client = app.test_client()
        token = client.get("/token").get_data(as_text=True)

        response = client.post("/delete-everything", headers={"X-CSRFToken": token})
        assert response.status_code == 200

    def test_somebody_elses_token_is_not_good_enough(self):
        """The whole point: a token has to belong to this session, or it is
        just a string an attacker can fetch for themselves."""
        app = make_app()
        stolen = app.test_client().get("/token").get_data(as_text=True)

        response = app.test_client().post(
            "/delete-everything", data={"csrf_token": stolen}
        )
        assert response.status_code == 400


class TestTheCookieHelpsToo:
    """SameSite=Lax stops a browser attaching the session to a cross-site
    POST at all, one step earlier than the token does. The token stays,
    because Lax is a browser's promise and not ours."""

    @pytest.mark.parametrize(
        "key,expected",
        [
            ("SESSION_COOKIE_SAMESITE", "Lax"),
            ("SESSION_COOKIE_HTTPONLY", True),
        ],
    )
    def test_the_defaults_are_set(self, key, expected):
        assert make_app().config[key] == expected

    def test_a_product_can_still_choose(self):
        app = Flask(__name__)
        app.config["SECRET_KEY"] = "test"
        app.config["SESSION_COOKIE_SAMESITE"] = "Strict"
        CSRFManager(app)
        assert app.config["SESSION_COOKIE_SAMESITE"] == "Strict"


def test_the_testing_configuration_can_turn_it_off():
    """Otherwise every functional test in every feature would have to mint
    a token to post a form."""
    app = make_app(enabled=False)
    assert app.test_client().post("/delete-everything").status_code == 200


class TestOverHttps:
    """Flask-WTF asks for a Referer there, and a page with a secret in its
    address sends none: its own form was refused."""

    def _post(self, token=True, **headers):
        client = make_app().test_client()
        here = {"base_url": "https://shop.example"}
        value = client.get("/token", **here).get_data(as_text=True)
        return client.post(
            "/delete-everything",
            data={"csrf_token": value if token else "forged"},
            headers={name.replace("_", "-"): v for name, v in headers.items()},
            **here,
        ).status_code

    def test_a_page_of_this_site_without_a_referer_goes_through(self):
        assert self._post(Sec_Fetch_Site="same-origin") == 200

    def test_it_still_needs_the_token(self):
        assert self._post(token=False, Sec_Fetch_Site="same-origin") == 400

    @pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
    def test_any_other_origin_is_refused(self, site):
        assert self._post(Sec_Fetch_Site=site) == 400

    def test_nothing_that_says_where_it_comes_from_is_refused(self):
        assert self._post() == 400

    def test_a_referer_is_checked_as_ever(self):
        own, other = "https://shop.example/form", "https://evil.example/"
        assert self._post(Referer=own) == 200
        assert self._post(Referer=other, Sec_Fetch_Site="same-origin") == 400


class TestHowLongAFormLasts:
    def _after_two_hours(self, monkeypatch, **config):
        import itsdangerous.timed

        app = Flask(__name__)
        app.config.update(SECRET_KEY="test", **config)
        app.add_url_rule("/save", "save", lambda: "saved", methods=["POST"])

        @app.route("/form")
        def form():
            from flask_wtf.csrf import generate_csrf

            return generate_csrf()

        CSRFManager(app)
        client = app.test_client()
        token = client.get("/form").get_data(as_text=True)
        now = itsdangerous.timed.time.time()
        monkeypatch.setattr(itsdangerous.timed.time, "time", lambda: now + 7200)
        return client.post("/save", data={"csrf_token": token}).status_code

    def test_as_long_as_its_session(self, monkeypatch):
        assert self._after_two_hours(monkeypatch) == 200

    def test_or_what_the_product_says(self, monkeypatch):
        assert self._after_two_hours(monkeypatch, WTF_CSRF_TIME_LIMIT=3600) == 400
