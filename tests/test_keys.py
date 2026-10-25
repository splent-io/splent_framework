"""A key per purpose, derived from SECRET_KEY (PL-9).

SECRET_KEY signed every session, CSRF token and link a product made, so a
key that leaked through one of them forged them all, and rotating it for
one reason ended everything. With SPLENT_DERIVED_KEYS on, each purpose
signs with a key of its own, derived with HKDF-SHA256; off, nothing
changes.
"""

import pytest
from flask import Flask, session
from flask_login import LoginManager, UserMixin, login_user
from itsdangerous import BadSignature, URLSafeTimedSerializer

from splent_framework import keys
from splent_framework.managers.csrf_manager import CSRFManager

ROOT = "the-root-key-of-a-product-0123456789abcdef"


def make_app(derived, **config):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=ROOT, SPLENT_DERIVED_KEYS=derived, WTF_CSRF_ENABLED=True, **config
    )
    keys.init_app(app)
    return app


class TestTheDerivation:
    def test_hkdf_sha256_is_rfc_5869s(self):
        """Test case 1 of RFC 5869, appendix A."""
        okm = keys.hkdf_sha256(
            bytes.fromhex("0b" * 22),
            bytes.fromhex("f0f1f2f3f4f5f6f7f8f9"),
            length=42,
            salt=bytes.fromhex("000102030405060708090a0b0c"),
        )
        assert okm.hex() == (
            "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
            "34007208d5b887185865"
        )

    def test_hkdf_sha256_without_a_salt_is_rfc_5869s(self):
        """Test case 3: no salt, no info."""
        okm = keys.hkdf_sha256(bytes.fromhex("0b" * 22), b"", length=42)
        assert okm.hex() == (
            "8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d"
            "9d201395faa4b61a96c8"
        )

    def test_each_purpose_has_a_key_of_its_own(self):
        derived = {purpose: keys.derive(ROOT, purpose) for purpose in keys.PURPOSES}

        assert len(set(derived.values())) == len(keys.PURPOSES)
        assert ROOT not in derived.values()
        assert all(len(key) == 64 for key in derived.values())
        # The same key gives the same keys, in every process.
        assert keys.derive(ROOT, keys.TOKENS) == derived[keys.TOKENS]
        assert keys.derive(ROOT + "x", keys.TOKENS) != derived[keys.TOKENS]

    @pytest.mark.parametrize("purpose", ["", "Tokens", "1st", "a b", "x" * 65, None])
    def test_a_purpose_is_a_plain_name(self, purpose):
        with pytest.raises(ValueError, match="not a purpose"):
            keys.derive(ROOT, purpose)


class TestOff:
    """A product that does not turn it on signs exactly as before."""

    def test_nothing_changes(self):
        app = make_app(False)

        assert app.config["SECRET_KEY"] == ROOT
        assert "WTF_CSRF_SECRET_KEY" not in app.config
        assert not keys.is_on(app)

    def test_every_purpose_is_secret_key(self):
        app = make_app(False)

        with app.app_context():
            assert {keys.purpose_key(p) for p in keys.PURPOSES} == {ROOT}
            token = keys.serializer(keys.TOKENS, "signup").dumps({"a": 1})
            assert URLSafeTimedSerializer(ROOT, salt="signup").loads(token) == {"a": 1}

    def test_the_default_is_off(self, monkeypatch):
        from splent_framework.configuration.default_config import Config

        monkeypatch.delenv("SPLENT_DERIVED_KEYS", raising=False)
        assert Config().SPLENT_DERIVED_KEYS is False


class TestOn:
    def test_secret_key_becomes_the_sessions_and_csrf_gets_its_own(self):
        app = make_app(True)

        assert keys.is_on(app)
        assert app.config["SECRET_KEY"] == keys.derive(ROOT, keys.SESSIONS)
        assert app.config["WTF_CSRF_SECRET_KEY"] == keys.derive(ROOT, keys.CSRF)
        with app.app_context():
            assert keys.purpose_key(keys.SESSIONS) == app.config["SECRET_KEY"]
            assert keys.purpose_key(keys.TOKENS) == keys.derive(ROOT, keys.TOKENS)
            # A feature may name a purpose of its own.
            assert keys.purpose_key("auth.throttle") == keys.derive(
                ROOT, "auth.throttle"
            )

    def test_a_token_signed_with_secret_key_opens_nothing(self):
        app = make_app(True)

        with app.app_context():
            ours = keys.serializer(keys.TOKENS, "signup")
            forged = URLSafeTimedSerializer(ROOT, salt="signup").dumps({"a": 1})
            with pytest.raises(BadSignature):
                ours.loads(forged)
            # Nor one signed with another purpose's key.
            other = keys.serializer(keys.SIGNED_URLS, "signup").dumps({"a": 1})
            with pytest.raises(BadSignature):
                ours.loads(other)
            assert ours.loads(ours.dumps({"a": 1})) == {"a": 1}

    def test_the_session_cookie_is_signed_with_the_sessions_key(self):
        app = make_app(True)

        @app.route("/set")
        def set_it():
            session["who"] = "ada"
            return "ok"

        cookie = app.test_client().get("/set").headers["Set-Cookie"]
        value = cookie.split("session=", 1)[1].split(";", 1)[0]
        interface = app.session_interface
        signed_with = interface.get_signing_serializer(app)
        assert signed_with.loads(value) == {"who": "ada"}
        root_app = make_app(False)
        with pytest.raises(BadSignature):
            interface.get_signing_serializer(root_app).loads(value)

    def test_the_remember_cookie_is_signed_with_the_sessions_key(self):
        """Flask-Login reads SECRET_KEY, which is the sessions' key now."""
        from flask_login.utils import _cookie_digest

        app = make_app(True)
        LoginManager(app).user_loader(lambda user_id: None)

        class User(UserMixin):
            id = 7

        @app.route("/in")
        def sign_in():
            login_user(User(), remember=True)
            return "ok"

        cookie = app.test_client().get("/in").headers.getlist("Set-Cookie")
        remember = next(c for c in cookie if c.startswith("remember_token="))
        user_id, digest = remember.split("=", 1)[1].split(";", 1)[0].split("|")
        sessions_key = keys.derive(ROOT, keys.SESSIONS)
        assert digest == _cookie_digest(user_id, key=sessions_key)
        assert digest != _cookie_digest(user_id, key=ROOT)

    def test_a_csrf_token_of_the_root_key_is_refused(self):
        from flask_wtf.csrf import generate_csrf, validate_csrf
        from wtforms import ValidationError

        app = make_app(True)
        CSRFManager(app)

        with app.test_request_context():
            token = generate_csrf()
            validate_csrf(token)
            forged = generate_csrf(secret_key=ROOT, token_key="csrf_forged")
            session["csrf_token"] = session["csrf_forged"]
            with pytest.raises(ValidationError):
                validate_csrf(forged)

    def test_a_products_own_csrf_key_stays(self):
        app = make_app(True, WTF_CSRF_SECRET_KEY="the product's")

        assert app.config["WTF_CSRF_SECRET_KEY"] == "the product's"

    def test_deriving_twice_derives_once(self):
        app = make_app(True)
        first = app.config["SECRET_KEY"]

        keys.init_app(app)

        assert app.config["SECRET_KEY"] == first

    def test_without_secret_key_it_refuses_to_start(self):
        app = Flask(__name__)
        app.config.update(SECRET_KEY=None, SPLENT_DERIVED_KEYS=True)

        with pytest.raises(RuntimeError, match="no SECRET_KEY"):
            keys.init_app(app)

    def test_the_environment_turns_it_on(self, monkeypatch):
        from splent_framework.configuration.default_config import Config

        monkeypatch.setenv("SPLENT_DERIVED_KEYS", "true")
        config = Config()

        assert config.SPLENT_DERIVED_KEYS is True
        assert config.environment_values["SPLENT_DERIVED_KEYS"] is True

    def test_the_factory_derives_once_every_layer_is_in(self):
        from splent_framework import app_factory

        labels = [label for label, _ in app_factory._PIPELINE]
        assert labels.index("operator_settings") < labels.index("keys")
        assert labels.index("keys") < labels.index("csrf")
