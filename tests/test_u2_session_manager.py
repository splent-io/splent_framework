"""SessionManager: a product without a session feature must be told so."""

import pytest
from flask import Flask

from splent_framework.managers.session_manager import SessionManager


def test_missing_session_type_names_the_session_features():
    app = Flask(__name__)
    app.config.pop("SESSION_TYPE", None)
    with pytest.raises(RuntimeError) as excinfo:
        SessionManager(app)
    message = str(excinfo.value)
    assert "SESSION_TYPE" in message
    assert "splent_feature_session_filesystem" in message
    assert "splent_feature_session_redis" in message


def test_a_blank_session_type_is_refused_the_same_way():
    app = Flask(__name__)
    app.config["SESSION_TYPE"] = ""
    with pytest.raises(RuntimeError, match="splent_feature_session_redis"):
        SessionManager(app)


def test_a_configured_session_type_initialises_flask_session(tmp_path):
    app = Flask(__name__)
    app.config["SESSION_TYPE"] = "cachelib"
    from cachelib import FileSystemCache

    app.config["SESSION_CACHELIB"] = FileSystemCache(str(tmp_path))
    manager = SessionManager(app)
    assert manager.sess is not None
    assert app.session_interface.__class__.__name__ != "SecureCookieSessionInterface"
