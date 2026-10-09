"""A request body over the limit gets 413, never a crash.

Nothing set MAX_CONTENT_LENGTH, so a worker read whatever a caller chose to
send. The base config now caps it at 16 MB, a product raises it in its
config.py and an operator with the MAX_CONTENT_LENGTH variable.
"""

import pytest
from flask import Flask, request

from splent_framework.configuration.default_config import (
    DEFAULT_MAX_CONTENT_LENGTH,
    Config,
    DevelopmentConfig,
    ProductionConfig,
    parse_size,
)
from splent_framework.managers.error_handler_manager import ErrorHandlerManager

MB = 1024 * 1024


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "k" * 48)
    monkeypatch.delenv("MAX_CONTENT_LENGTH", raising=False)
    # No product package, so the framework's own error handlers answer.
    monkeypatch.setenv("SPLENT_APP", "no_such_product_for_413_tests")


def test_the_default_is_sixteen_megabytes():
    assert DEFAULT_MAX_CONTENT_LENGTH == 16 * MB
    assert ProductionConfig().MAX_CONTENT_LENGTH == 16 * MB
    assert DevelopmentConfig().MAX_CONTENT_LENGTH == 16 * MB


def test_a_product_raises_it_in_its_config():
    class MediaHeavy(ProductionConfig):
        MAX_CONTENT_LENGTH = 200 * MB

    assert MediaHeavy().MAX_CONTENT_LENGTH == 200 * MB


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("33554432", 32 * MB),
        ("32M", 32 * MB),
        ("32MB", 32 * MB),
        ("32 mb", 32 * MB),
        ("512K", 512 * 1024),
        ("1G", 1024 * MB),
        ("0", None),
        ("unlimited", None),
    ],
)
def test_an_operator_sets_it_from_the_environment(monkeypatch, raw, expected):
    monkeypatch.setenv("MAX_CONTENT_LENGTH", raw)
    assert Config().MAX_CONTENT_LENGTH == expected


def test_the_environment_wins_over_the_product(monkeypatch):
    class Product(ProductionConfig):
        MAX_CONTENT_LENGTH = 1 * MB

    monkeypatch.setenv("MAX_CONTENT_LENGTH", "64M")
    assert Product().MAX_CONTENT_LENGTH == 64 * MB


def test_a_typo_is_reported_instead_of_removing_the_limit(monkeypatch):
    monkeypatch.setenv("MAX_CONTENT_LENGTH", "16 megas")
    with pytest.raises(ValueError):
        Config()
    with pytest.raises(ValueError):
        parse_size("MB")


def _app(limit):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = limit
    ErrorHandlerManager(app).register_error_handlers()

    @app.post("/upload")
    def upload():
        return str(len(request.files["file"].read()))

    @app.post("/form")
    def form():
        return request.form.get("text", "")

    return app


def _post_file(app, size):
    import io

    return app.test_client().post(
        "/upload",
        data={"file": (io.BytesIO(b"x" * size), "big.bin")},
        content_type="multipart/form-data",
    )


def test_a_body_over_the_default_limit_gets_413_not_500():
    app = _app(Config().MAX_CONTENT_LENGTH)
    response = _post_file(app, 16 * MB + 1)
    assert response.status_code == 413


def test_a_body_under_the_limit_is_read():
    app = _app(Config().MAX_CONTENT_LENGTH)
    response = _post_file(app, 1 * MB)
    assert response.status_code == 200
    assert response.get_data(as_text=True) == str(1 * MB)


def test_a_large_form_gets_413_as_well():
    app = _app(1024)
    response = app.test_client().post("/form", data={"text": "y" * 4096})
    assert response.status_code == 413


def test_a_product_413_page_is_used_when_it_ships_one(tmp_path):
    (tmp_path / "413.html").write_text("too big for us")
    app = _app(1024)
    app.template_folder = str(tmp_path)
    response = app.test_client().post("/form", data={"text": "y" * 4096})
    assert response.status_code == 413
    assert response.get_data(as_text=True) == "too big for us"


def _app_with_api(limit):
    app = _app(limit)

    @app.post("/api/items")
    def items():
        return {"size": len(request.get_data())}

    return app


def test_an_api_client_posting_json_gets_a_json_413():
    app = _app_with_api(1024)
    response = app.test_client().post(
        "/api/items", data="[" + "1," * 4096 + "1]", content_type="application/json"
    )
    assert response.status_code == 413
    assert response.is_json
    assert response.get_json()["code"] == "body_too_large"
    assert "1 KB" in response.get_json()["error"]


def test_a_client_that_asks_for_json_gets_a_json_413():
    app = _app_with_api(1024)
    response = app.test_client().post(
        "/form", data={"text": "y" * 4096}, headers={"Accept": "application/json"}
    )
    assert response.status_code == 413
    assert response.get_json()["code"] == "body_too_large"


def test_a_browser_still_gets_the_page():
    app = _app_with_api(1024)
    response = app.test_client().post(
        "/form",
        data={"text": "y" * 4096},
        headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
    )
    assert response.status_code == 413
    assert not response.is_json
