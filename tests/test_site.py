"""What the site is called and what time it is there (splent_framework.site)."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from flask import Flask

from splent_framework import site


@pytest.fixture
def app():
    return Flask("someproduct.app")


def test_the_name_the_admin_gave_comes_first(app, monkeypatch):
    app.config["SITE_NAME"] = "From the config"
    monkeypatch.setattr(site, "_stored_name", lambda: "From the panel")
    with app.app_context():
        assert site.site_name() == "From the panel"


def test_then_the_config_then_the_product_then_the_package(app, monkeypatch):
    monkeypatch.setattr(site, "_stored_name", lambda: "")
    monkeypatch.setenv("SPLENT_APP", "hub_app")
    with app.app_context():
        app.config["SITE_NAME"] = "hub.example.org"
        assert site.site_name() == "hub.example.org"
        app.config["SITE_NAME"] = "  "
        assert site.site_name() == "hub_app"
        monkeypatch.delenv("SPLENT_APP")
        assert site.site_name() == "someproduct"


def test_outside_an_app_it_still_has_a_name(monkeypatch):
    monkeypatch.delenv("SPLENT_APP", raising=False)
    assert site.site_name() == "Site"


def test_the_clock_is_the_products(app):
    app.config["TIMEZONE"] = "America/New_York"
    with app.app_context():
        assert site.site_timezone() == ZoneInfo("America/New_York")
        now = site.local_now()
        assert now.tzinfo == ZoneInfo("America/New_York")
        assert abs(now - datetime.now(timezone.utc)).total_seconds() < 5
        assert site.local_now(naive=True).tzinfo is None
        assert site.local_today() == now.date()


def test_a_zone_nobody_knows_is_the_default(app):
    app.config["TIMEZONE"] = "Mars/Olympus"
    with app.app_context():
        assert (
            site.site_timezone() == ZoneInfo(site.DEFAULT_TIMEZONE) == ZoneInfo("UTC")
        )


def test_without_an_app_it_is_the_default():
    assert site.site_timezone() == ZoneInfo(site.DEFAULT_TIMEZONE) == ZoneInfo("UTC")
