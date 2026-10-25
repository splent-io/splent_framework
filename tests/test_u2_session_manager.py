"""SessionManager: a product without a session feature must be told so."""

import pytest
from flask import Flask

from splent_framework.managers.session_manager import SessionManager


def test_missing_session_type_says_what_a_session_feature_does():
    """By what it does, not by name: the framework names no feature."""
    app = Flask(__name__)
    app.config.pop("SESSION_TYPE", None)
    with pytest.raises(RuntimeError) as excinfo:
        SessionManager(app)
    message = str(excinfo.value)
    assert "SESSION_TYPE is not set" in message
    assert "inject_config sets SESSION_TYPE" in message
    assert "splent_feature_" not in message


def test_a_blank_session_type_is_refused_the_same_way():
    app = Flask(__name__)
    app.config["SESSION_TYPE"] = ""
    with pytest.raises(RuntimeError, match="a feature that keeps them"):
        SessionManager(app)


def test_a_configured_session_type_initialises_flask_session(tmp_path):
    app = Flask(__name__)
    app.config["SESSION_TYPE"] = "cachelib"
    from cachelib import FileSystemCache

    app.config["SESSION_CACHELIB"] = FileSystemCache(str(tmp_path))
    manager = SessionManager(app)
    assert manager.sess is not None
    assert app.session_interface.__class__.__name__ != "SecureCookieSessionInterface"
