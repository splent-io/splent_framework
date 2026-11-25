"""has_endpoint and safe_next_url (splent_framework.urls), and the role
groups (splent_framework.roles)."""

import pytest
from flask import Flask

from splent_framework.roles import ADMIN_ROLES, PANEL_ROLES
from splent_framework.urls import has_endpoint, safe_next_url


def test_an_endpoint_is_asked_of_the_app():
    app = Flask(__name__)

    @app.route("/admin")
    def dashboard():
        return ""

    with app.app_context():
        assert has_endpoint("dashboard")
        assert not has_endpoint("courses.sitemap")
    assert not has_endpoint("dashboard")


@pytest.mark.parametrize(
    "candidate, expected",
    [
        ("/courses/se101?tab=2", "/courses/se101?tab=2"),
        ("  /home ", "/home"),
        ("https://evil.example/", None),
        ("//evil.example/", None),
        ("/\\evil.example/", None),
        ("javascript:alert(1)", None),
        ("/ok\nSet-Cookie: x", None),
        (None, None),
        ("", None),
    ],
)
def test_only_a_path_on_this_site_is_a_next(candidate, expected):
    assert safe_next_url(candidate) == expected


def test_the_panel_lets_in_more_than_the_site_settings():
    assert set(ADMIN_ROLES) < set(PANEL_ROLES)
