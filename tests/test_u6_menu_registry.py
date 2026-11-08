"""The application shell's menu registry (splent_framework.nav.menu_registry).

Covers:
- registration: keys replace, declarations are checked, sections and their
  audiences, the default sections with site first, clear_menus restores
  the defaults
- who sees an entry: the section's audience (site is for everyone), the
  roles, an access policy covering the endpoint, an inactive account
- an entry without roles takes the roles role_required gives its screen,
  and one for visitors who are not signed in on such a screen is warned
  about once
- the URL is built first, so no policy is asked about a missing endpoint,
  and outside a request the menus answer without raising
- the current entry: the longest endpoint prefix of the whole menu wins,
  and a match prefix without a dot is warned about once
- an external entry says so in its dict, for the shell's target and rel
- badges: asked only for entries the account sees, once per request
- labels: translated at render time, lazy strings and callables, and a
  section without a heading
- the product's [tool.splent.layout.menu]: hide, order, unknown keys
- the user menu, and the Jinja globals that expose all of it
- menu_slot: the callbacks of a menu slot whose features register no entry
"""

import logging
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from flask import Blueprint, Flask, render_template_string
from flask_babel import Babel, lazy_gettext
from flask_login import LoginManager, login_user

from splent_framework.decorators.decorators import (
    isolated_access_policies,
    register_access_policy,
    role_required,
)
from splent_framework.managers.jinja_manager import JinjaManager
from splent_framework.nav import menu_registry
from splent_framework.nav.menu_registry import (
    DEFAULT_SECTIONS,
    clear_menus,
    get_menu_items,
    get_menu_sections,
    layout_menu,
    menu,
    menu_sections,
    menu_slot,
    parse_layout_menu,
    register_menu_item,
    register_menu_match,
    register_menu_section,
    register_user_menu_item,
    unknown_menu_keys,
    user_menu,
    user_menu_sections,
)


class _Account(SimpleNamespace):
    is_authenticated = True
    is_anonymous = False

    @property
    def is_active(self):
        return getattr(self, "active", False)

    def get_id(self):
        return str(self.id)


ACCOUNTS = {
    "admin": _Account(id=1, active=True, role="admin"),
    "user": _Account(id=2, active=True, role="user"),
    "inactive_admin": _Account(id=3, active=False, role="admin"),
    "staff": _Account(id=4, active=True, role="staff"),
}


@pytest.fixture(autouse=True)
def clean_registries():
    # isolated_access_policies, not clear_access_policies: the policies other
    # tests of the session registered come back when each test ends.
    clear_menus()
    with isolated_access_policies():
        yield
    clear_menus()


def _view(name):
    def view():
        return name

    view.__name__ = name
    return view


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test", TESTING=True)
    manager = LoginManager(app)
    manager.user_loader(lambda account_id: None)

    routes = {
        "admin": [("/admin/", "dashboard"), ("/admin/users", "users")],
        "explore": [("/explore", "index")],
        "events": [("/events/admin", "admin_list"), ("/events/admin/new", "admin_new")],
        "auth": [("/login", "login"), ("/logout", "logout")],
        "profile": [("/profile", "edit")],
        "item": [("/item/<int:item_id>", "show")],
    }
    for blueprint_name, rules in routes.items():
        blueprint = Blueprint(blueprint_name, __name__)
        for rule, endpoint in rules:
            blueprint.add_url_rule(rule, endpoint, _view(endpoint))
        app.register_blueprint(blueprint)

    # Screens gated by role, as a feature writes them.
    panel = Blueprint("panel", __name__)
    gated = {
        "reviews": role_required("admin", "staff"),
        "secrets": role_required("admin"),
        "sealed": role_required(),
        "stacked": lambda view: role_required("admin", "staff")(
            role_required("staff")(view)
        ),
    }
    for endpoint, guard in gated.items():
        panel.add_url_rule(f"/panel/{endpoint}", endpoint, guard(_view(endpoint)))
    app.register_blueprint(panel)

    app.add_url_rule("/", "home", _view("home"))
    return app


@contextmanager
def serving(app, path="/", account=None):
    """A request to ``path``, signed in as ``account`` when one is named."""
    with app.test_request_context(path):
        if account:
            login_user(ACCOUNTS[account], force=True)
        yield


def keys(items):
    return [item["key"] for item in items]


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


class TestRegistering:
    def test_an_entry_is_kept_by_key(self):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        assert [item.key for item in get_menu_items()] == ["explore"]

    def test_registering_a_key_again_replaces_the_entry(self):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item("explore", "Browse", endpoint="explore.index", order=5)
        items = get_menu_items()
        assert len(items) == 1
        assert items[0].label == "Browse"
        assert items[0].order == 5

    @pytest.mark.parametrize(
        "kwargs",
        [{}, {"endpoint": "explore.index", "href": "/explore"}],
        ids=["neither", "both"],
    )
    def test_an_entry_needs_an_endpoint_or_an_href(self, kwargs):
        with pytest.raises(ValueError, match="exactly one"):
            register_menu_item("explore", "Explore", **kwargs)

    def test_an_entry_needs_a_key(self):
        with pytest.raises(ValueError, match="non-empty key"):
            register_menu_item("  ", "Explore", endpoint="explore.index")

    @pytest.mark.parametrize("order", ["10", 1.5, True])
    def test_order_is_a_whole_number(self, order):
        with pytest.raises(ValueError, match="whole number"):
            register_menu_item(
                "explore", "Explore", endpoint="explore.index", order=order
            )

    def test_one_role_may_be_written_as_a_string(self):
        register_menu_item("users", "Users", endpoint="admin.users", roles="admin")
        assert get_menu_items()[0].roles == ("admin",)

    def test_roles_are_kept_as_a_tuple(self):
        register_menu_item(
            "users", "Users", endpoint="admin.users", roles=["admin", "staff"]
        )
        assert get_menu_items()[0].roles == ("admin", "staff")

    def test_the_anonymous_section_takes_no_roles(self):
        with pytest.raises(ValueError, match="no role"):
            register_menu_item(
                "login",
                "Log in",
                endpoint="auth.login",
                section="anonymous",
                roles=("admin",),
            )

    def test_the_default_sections(self):
        assert [(s.key, s.order, s.audience) for s in get_menu_sections()] == [
            (key, order, audience) for key, _, order, audience in DEFAULT_SECTIONS
        ]
        # site goes first and the others keep the order they had before it.
        assert [s.key for s in get_menu_sections()] == [
            "site",
            "main",
            "admin",
            "developer",
            "account",
            "anonymous",
        ]

    def test_the_site_section_is_for_everyone_and_has_no_heading(self):
        site = get_menu_sections()[0]
        assert (site.key, site.label, site.order, site.audience) == (
            "site",
            "",
            50,
            "everyone",
        )

    def test_a_feature_adds_a_section(self):
        register_menu_section("research", "Research", 150)
        assert [s.key for s in get_menu_sections()][:4] == [
            "site",
            "main",
            "research",
            "admin",
        ]

    def test_a_section_needs_a_known_audience(self):
        with pytest.raises(ValueError, match="audience"):
            register_menu_section("help", "Help", 600, audience="staff")

    def test_clear_menus_drops_entries_and_restores_the_sections(self):
        register_menu_section("main", "Something else", 999)
        register_menu_section("research", "Research", 150)
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        clear_menus()
        assert get_menu_items() == []
        assert menu_registry.get_user_menu_items() == []
        assert [(s.key, s.label) for s in get_menu_sections()] == [
            (key, label) for key, label, _, _ in DEFAULT_SECTIONS
        ]


# ---------------------------------------------------------------------------
# Who sees an entry
# ---------------------------------------------------------------------------


class TestVisibility:
    def test_an_anonymous_visitor_sees_only_the_anonymous_section(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        with serving(app):
            assert [s["key"] for s in menu_sections()] == ["anonymous"]
            assert keys(menu("anonymous")) == ["login"]
            assert menu("main") == []

    def test_a_signed_in_account_does_not_see_the_anonymous_section(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        with serving(app, account="user"):
            assert [s["key"] for s in menu_sections()] == ["main"]

    def test_without_roles_everyone_the_section_is_for_sees_it(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        for account in ("admin", "user", "inactive_admin"):
            with serving(app, account=account):
                assert keys(menu()) == ["explore"], account

    def test_roles_narrow_the_entry(self, app):
        register_menu_item(
            "users", "Users", endpoint="admin.users", section="admin", roles=("admin",)
        )
        with serving(app, account="admin"):
            assert keys(menu("admin")) == ["users"]
        with serving(app, account="user"):
            assert menu("admin") == []
        with serving(app):
            assert menu("admin") == []

    def test_an_inactive_account_does_not_see_a_role_entry(self, app):
        register_menu_item("users", "Users", endpoint="admin.users", roles=("admin",))
        with serving(app, account="inactive_admin"):
            assert menu() == []

    def test_an_access_policy_opens_a_role_entry(self, app):
        # edition_staff lets plain users into the events admin.
        register_access_policy(
            "events.admin", lambda user, endpoint, args: user.role == "user" or None
        )
        register_menu_item(
            "events", "Events", endpoint="events.admin_list", roles=("admin", "staff")
        )
        with serving(app, account="user"):
            assert keys(menu()) == ["events"]
        with serving(app, account="staff"):
            assert keys(menu()) == ["events"]

    def test_an_access_policy_closes_a_role_entry(self, app):
        register_access_policy("admin.users", lambda user, endpoint, args: False)
        register_menu_item("users", "Users", endpoint="admin.users", roles=("admin",))
        with serving(app, account="admin"):
            assert menu() == []

    def test_an_access_policy_closes_an_entry_without_roles(self, app):
        register_access_policy(
            "explore.",
            lambda user, endpoint, args: False if user.role == "user" else None,
        )
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="user"):
            assert menu() == []
        with serving(app, account="admin"):
            assert keys(menu()) == ["explore"]

    def test_a_policy_is_not_asked_about_an_inactive_account(self, app):
        asked = []
        register_access_policy(
            "explore.", lambda user, endpoint, args: asked.append(user) or False
        )
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="inactive_admin"):
            assert keys(menu()) == ["explore"]
        assert asked == []

    def test_a_section_for_everyone(self, app):
        register_menu_section("help", "Help", 600, audience="everyone")
        register_menu_item(
            "docs", "Docs", href="https://docs.example.org", section="help"
        )
        with serving(app):
            assert keys(menu("help")) == ["docs"]
        with serving(app, account="user"):
            assert keys(menu("help")) == ["docs"]

    @pytest.mark.parametrize("account", [None, "user", "admin"])
    def test_visitors_and_accounts_see_the_site_section(self, spanish_app, account):
        register_menu_item("home", "Home", endpoint="home", section="site", order=0)
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        with serving(spanish_app, account=account):
            sections = menu_sections()
        assert sections[0]["key"] == "site"
        assert sections[0]["label"] == ""
        assert keys(sections[0]["entries"]) == ["home"]
        # Above the sections each audience has to itself, with their headings.
        assert [(s["key"], s["label"]) for s in sections[1:]] == (
            [("anonymous", "Get started")] if account is None else [("main", "Menú")]
        )

    def test_roles_in_a_section_for_everyone_need_a_signed_in_account(self, app):
        register_menu_section("help", "Help", 600, audience="everyone")
        register_menu_item(
            "ops", "Operations", href="/ops", section="help", roles=("admin",)
        )
        with serving(app):
            assert menu("help") == []
        with serving(app, account="admin"):
            assert keys(menu("help")) == ["ops"]

    def test_an_entry_of_an_unknown_section_is_left_out_and_said_once(
        self, app, caplog
    ):
        register_menu_item(
            "explore", "Explore", endpoint="explore.index", section="nope"
        )
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            for _ in range(3):
                with serving(app, account="user"):
                    assert menu_sections() == []
        warnings = [r for r in caplog.records if "nope" in r.getMessage()]
        assert len(warnings) == 1

    def test_a_section_registered_after_its_entries_works(self, app):
        register_menu_item("papers", "Papers", href="/papers", section="research")
        register_menu_section("research", "Research", 150)
        with serving(app, account="user"):
            assert keys(menu("research")) == ["papers"]

    def test_an_app_without_flask_login_shows_only_what_anonymous_visitors_see(self):
        bare = Flask(__name__)
        bare.add_url_rule("/", "home", _view("home"))
        register_menu_item("home", "Home", endpoint="home")
        register_menu_item("start", "Start", endpoint="home", section="anonymous")
        with bare.test_request_context("/"):
            assert [s["key"] for s in menu_sections()] == ["anonymous"]


class TestTheRolesOfTheScreen:
    """An entry that names no roles asks for the ones role_required gives
    its screen, so the menu never offers a door that answers 403."""

    def test_only_the_accounts_the_screen_lets_in_see_it(self, app):
        register_menu_item("secrets", "Secrets", endpoint="panel.secrets")
        register_menu_item("reviews", "Reviews", endpoint="panel.reviews")
        expected = {
            "admin": ["reviews", "secrets"],
            "staff": ["reviews"],
            "user": [],
        }
        for account, shown in expected.items():
            with serving(app, account=account):
                assert keys(menu()) == shown, account

    def test_a_screen_open_to_no_role(self, app):
        register_menu_item("sealed", "Sealed", endpoint="panel.sealed")
        with serving(app, account="admin"):
            assert menu() == []

    def test_an_inactive_account_does_not_see_it(self, app):
        register_menu_item("secrets", "Secrets", endpoint="panel.secrets")
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="inactive_admin"):
            assert keys(menu()) == ["explore"]

    def test_a_visitor_who_is_not_signed_in_does_not_see_it(self, app):
        register_menu_section("help", "Help", 600, audience="everyone")
        register_menu_item(
            "secrets", "Secrets", endpoint="panel.secrets", section="help"
        )
        with serving(app):
            assert menu("help") == []
        with serving(app, account="admin"):
            assert keys(menu("help")) == ["secrets"]

    def test_an_access_policy_opens_it(self, app):
        register_access_policy(
            "panel.secrets", lambda user, endpoint, args: user.role == "user" or None
        )
        register_menu_item("secrets", "Secrets", endpoint="panel.secrets")
        with serving(app, account="user"):
            assert keys(menu()) == ["secrets"]
        with serving(app, account="staff"):
            assert menu() == []

    def test_an_access_policy_closes_it(self, app):
        register_access_policy("panel.", lambda user, endpoint, args: False)
        register_menu_item("secrets", "Secrets", endpoint="panel.secrets")
        with serving(app, account="admin"):
            assert menu() == []

    def test_stacked_gates_show_it_to_the_roles_both_let_in(self, app):
        register_menu_item("stacked", "Stacked", endpoint="panel.stacked")
        with serving(app, account="admin"):
            assert menu() == []
        with serving(app, account="staff"):
            assert keys(menu()) == ["stacked"]

    @staticmethod
    def _gated_warnings(caplog):
        return sorted(
            record.args[0]
            for record in caplog.records
            if "role_required gates" in record.getMessage()
        )

    def test_an_entry_for_visitors_on_a_gated_screen_is_said_once_per_key(
        self, app, caplog
    ):
        register_menu_item(
            "secrets", "Secrets", endpoint="panel.secrets", section="anonymous"
        )
        register_user_menu_item(
            "reviews", "Reviews", endpoint="panel.reviews", section="anonymous"
        )
        register_menu_item("start", "Start", endpoint="auth.login", section="anonymous")
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            # A signed-in account is told too, though it never sees the section.
            with serving(app, account="admin"):
                assert menu("anonymous") == []
                assert user_menu() == []
            assert self._gated_warnings(caplog) == ["reviews", "secrets"]
            for _ in range(2):
                with serving(app):
                    assert keys(menu("anonymous")) == ["start"]
                    assert user_menu() == []
        assert self._gated_warnings(caplog) == ["reviews", "secrets"]

    def test_a_section_for_visitors_a_feature_adds_is_checked_too(self, app, caplog):
        register_menu_section("visitors", "Visitors", 600, audience="anonymous")
        register_menu_item(
            "secrets", "Secrets", endpoint="panel.secrets", section="visitors"
        )
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            with serving(app):
                assert menu("visitors") == []
        assert self._gated_warnings(caplog) == ["secrets"]

    def test_entries_visitors_can_open_are_quiet(self, app, caplog):
        register_menu_item("start", "Start", endpoint="auth.login", section="anonymous")
        register_menu_item("docs", "Docs", href="/docs", section="anonymous")
        register_menu_item(
            "missing", "Missing", endpoint="nowhere.index", section="anonymous"
        )
        register_menu_item(
            "hidden", "Hidden", endpoint="panel.secrets", section="anonymous"
        )
        # A gated screen in a section for signed-in accounts is the usual case.
        register_menu_item("secrets", "Secrets", endpoint="panel.secrets")
        app.config["SPLENT_LAYOUT_MENU"] = {"hide": ["hidden"]}
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            for account in (None, "admin"):
                with serving(app, account=account):
                    menu_sections()
        assert self._gated_warnings(caplog) == []

    def test_clear_menus_lets_it_be_said_again(self, app, caplog):
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            for _ in range(2):
                clear_menus()
                register_menu_item(
                    "secrets", "Secrets", endpoint="panel.secrets", section="anonymous"
                )
                with serving(app):
                    menu_sections()
        assert self._gated_warnings(caplog) == ["secrets", "secrets"]

    def test_roles_the_entry_names_win_over_the_screens(self, app):
        register_menu_item(
            "reviews", "Reviews", endpoint="panel.reviews", roles=("admin",)
        )
        with serving(app, account="staff"):
            assert menu() == []
        with serving(app, account="admin"):
            assert keys(menu()) == ["reviews"]


# ---------------------------------------------------------------------------
# URLs and the current entry
# ---------------------------------------------------------------------------


class TestUrlsAndCurrentEntry:
    def test_an_endpoint_becomes_its_url_and_an_href_is_kept(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item("docs", "Docs", href="https://docs.example.org", order=200)
        with serving(app, account="user"):
            assert [item["url"] for item in menu()] == [
                "/explore",
                "https://docs.example.org",
            ]

    def test_an_endpoint_this_product_lacks_leaves_the_entry_out(self, app):
        register_menu_item("datasets", "Datasets", endpoint="dataset.list")
        register_menu_item("needs_args", "Item", endpoint="item.show")
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="user"):
            assert keys(menu()) == ["explore"]

    def test_no_policy_is_asked_about_an_endpoint_this_product_lacks(self, app):
        asked = []
        register_access_policy(
            "dataset.", lambda user, endpoint, args: asked.append(endpoint) or None
        )
        register_menu_item("datasets", "Datasets", endpoint="dataset.list")
        register_menu_item(
            "review", "Review", endpoint="dataset.review", roles=("admin",)
        )
        with serving(app, account="admin"):
            assert menu() == []
        assert asked == []

    def test_the_entry_of_the_screen_is_current(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item("profile", "Profile", endpoint="profile.edit")
        with serving(app, "/explore", account="user"):
            items = {item["key"]: item for item in menu()}
        assert items["explore"]["active"] is True
        assert items["explore"]["aria_current"] == "page"
        assert items["profile"]["active"] is False
        assert items["profile"]["aria_current"] is None

    def test_the_endpoint_is_a_prefix(self, app):
        register_menu_item("events", "Events", endpoint="events.admin_list")
        with serving(app, "/events/admin", account="user"):
            assert menu()[0]["active"] is True
        # admin_new does not start with admin_list.
        with serving(app, "/events/admin/new", account="user"):
            assert menu()[0]["active"] is False

    def test_match_widens_the_entry_to_a_blueprint(self, app):
        register_menu_item(
            "admin",
            "Admin",
            endpoint="admin.dashboard",
            section="admin",
            match="admin.",
        )
        with serving(app, "/admin/users", account="user"):
            assert menu("admin")[0]["active"] is True

    def test_the_longest_prefix_of_the_whole_menu_wins(self, app):
        register_menu_item(
            "admin",
            "Admin",
            endpoint="admin.dashboard",
            section="admin",
            match="admin.",
        )
        register_menu_item("users", "Users", endpoint="admin.users", section="main")
        with serving(app, "/admin/users", account="user"):
            flat = [item for s in menu_sections() for item in s["entries"]]
        assert [(item["key"], item["active"]) for item in flat] == [
            ("users", True),
            ("admin", False),
        ]

    def test_a_match_without_a_dot_is_said_once(self, caplog):
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            register_menu_item("admin", "Admin", href="/admin/", match="admin")
            register_menu_item(
                "panel", "Panel", href="/panel/", match=("panel.", "admin")
            )
        warnings = [r.getMessage() for r in caplog.records]
        assert len(warnings) == 1
        assert "'admin'" in warnings[0] and "'admin.'" in warnings[0]

    def test_a_blueprint_match_and_the_default_match_are_quiet(self, caplog):
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            register_menu_item("admin", "Admin", href="/admin/", match="admin.")
            # An app route has no blueprint, so its endpoint has no dot.
            register_menu_item("home", "Home", endpoint="home")
        assert caplog.records == []

    def test_several_prefixes(self, app):
        register_menu_item(
            "content", "Content", href="/admin/", match=("events.", "explore.")
        )
        with serving(app, "/explore", account="user"):
            assert menu()[0]["active"] is True

    def test_another_feature_makes_an_entry_current_on_its_screens(self, app):
        """events adds its screens under explore's entry, which lit up for
        explore's own screens only."""
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_match("explore", "events.")
        with serving(app, "/events/admin", account="user"):
            assert menu()[0]["active"] is True
        with serving(app, "/explore", account="user"):
            assert menu()[0]["active"] is True

    def test_it_works_before_the_entry_is_registered(self, app):
        # The feature that adds the screens may load first.
        register_menu_match("explore", ("events.",))
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, "/events/admin/new", account="user"):
            assert menu()[0]["active"] is True

    def test_it_survives_the_entry_being_registered_again(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_match("explore", "events.")
        # A refiner of explore replaces the entry.
        register_menu_item("explore", "Discover", endpoint="explore.index")
        with serving(app, "/events/admin", account="user"):
            assert menu()[0]["active"] is True

    def test_the_longest_prefix_still_wins(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_match("explore", "events.")
        register_menu_item("new", "New event", endpoint="events.admin_new")
        with serving(app, "/events/admin/new", account="user"):
            assert [(i["key"], i["active"]) for i in menu()] == [
                ("explore", False),
                ("new", True),
            ]

    def test_it_applies_to_the_user_menu_too(self, app):
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        register_menu_match("profile", "events.")
        with serving(app, "/events/admin", account="user"):
            assert user_menu()[0]["active"] is True

    def test_a_key_no_entry_has_changes_nothing(self, app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_match("nobody", "events.")
        with serving(app, "/events/admin", account="user"):
            assert menu()[0]["active"] is False

    def test_it_is_checked(self, caplog):
        with pytest.raises(ValueError):
            register_menu_match("", "events.")
        with pytest.raises(ValueError):
            register_menu_match("explore", ())
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            register_menu_match("explore", "events")
        assert "'events.'" in caplog.records[0].getMessage()

    def test_clear_menus_drops_it(self, app):
        register_menu_match("explore", "events.")
        clear_menus()
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, "/events/admin", account="user"):
            assert menu()[0]["active"] is False

    def test_an_href_entry_without_match_is_never_current(self, app):
        register_menu_item("home", "Home", href="/")
        with serving(app, "/", account="user"):
            assert menu()[0]["active"] is False

    def test_a_tie_goes_to_the_first_entry_drawn(self, app):
        register_menu_item("b", "B", endpoint="explore.index", order=20)
        register_menu_item("a", "A", endpoint="explore.index", order=10)
        with serving(app, "/explore", account="user"):
            assert [(i["key"], i["active"]) for i in menu()] == [
                ("a", True),
                ("b", False),
            ]

    def test_entries_sort_by_order_then_key(self, app):
        register_menu_item("zeta", "Zeta", href="/z", order=10)
        register_menu_item("beta", "Beta", href="/b", order=20)
        register_menu_item("alpha", "Alpha", href="/a", order=20)
        with serving(app, account="user"):
            assert keys(menu()) == ["zeta", "alpha", "beta"]

    def test_the_dict_of_an_entry(self, app):
        register_menu_item(
            "explore", "Explore", endpoint="explore.index", icon="search", badge=3
        )
        with serving(app, "/explore", account="user"):
            assert menu() == [
                {
                    "key": "explore",
                    "label": "Explore",
                    "url": "/explore",
                    "icon": "search",
                    "active": True,
                    "aria_current": "page",
                    "badge": 3,
                    "section": "main",
                    "external": False,
                }
            ]

    def test_an_external_entry_says_so_in_both_menus(self, app):
        register_menu_item(
            "apidocs", "API docs", endpoint="explore.index", external=True
        )
        register_menu_item("docs", "Docs", href="https://docs.example.org")
        register_user_menu_item(
            "help", "Help", href="https://help.example.org", external=True
        )
        assert get_menu_items()[0].external is True
        with serving(app, account="user"):
            assert [(i["key"], i["external"]) for i in menu()] == [
                ("apidocs", True),
                ("docs", False),
            ]
            assert [(i["key"], i["external"]) for i in user_menu()] == [("help", True)]
            # Only the link changes: the URL is still built from the endpoint.
            assert menu()[0]["url"] == "/explore"


# ---------------------------------------------------------------------------
# Badges
# ---------------------------------------------------------------------------


class TestBadges:
    def test_a_callable_badge_is_asked_only_for_entries_the_account_sees(self, app):
        asked = []

        def pending_users():
            asked.append("users")
            return 4

        def pending_events():
            asked.append("events")
            return 2

        register_menu_item(
            "users",
            "Users",
            endpoint="admin.users",
            roles=("admin",),
            badge=pending_users,
        )
        register_menu_item(
            "events", "Events", endpoint="events.admin_list", badge=pending_events
        )
        with serving(app, account="user"):
            assert [(i["key"], i["badge"]) for i in menu()] == [("events", 2)]
        assert asked == ["events"]

    def test_nothing_is_asked_when_registering(self):
        register_menu_item(
            "users", "Users", endpoint="admin.users", badge=lambda: 1 / 0
        )

    def test_a_badge_is_asked_once_per_request(self, app):
        calls = []
        register_menu_item(
            "events",
            "Events",
            endpoint="events.admin_list",
            badge=lambda: calls.append(1) or 7,
        )
        with serving(app, account="user"):
            menu()
            menu("main")
            menu_sections()
        assert len(calls) == 1
        with serving(app, account="user"):
            menu()
        assert len(calls) == 2

    @pytest.mark.parametrize("value", [None, 0, ""])
    def test_an_empty_badge_shows_nothing(self, app, value):
        register_menu_item(
            "events", "Events", endpoint="events.admin_list", badge=value
        )
        with serving(app, account="user"):
            assert menu()[0]["badge"] is None

    def test_a_badge_that_fails_shows_nothing_and_is_logged(self, app, caplog):
        register_menu_item(
            "events", "Events", endpoint="events.admin_list", badge=lambda: 1 / 0
        )
        with caplog.at_level(logging.WARNING, logger=menu_registry.__name__):
            with serving(app, account="user"):
                assert menu()[0]["badge"] is None
        assert "events" in caplog.text


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


@pytest.fixture
def spanish_app(app, tmp_path):
    catalog = Catalog(locale="es")
    for msgid, msgstr in {"Explore": "Explorar", "Menu": "Menú"}.items():
        catalog.add(msgid, msgstr)
    lc_messages = tmp_path / "es" / "LC_MESSAGES"
    lc_messages.mkdir(parents=True)
    with open(lc_messages / "messages.mo", "wb") as handle:
        write_mo(handle, catalog)
    app.config["BABEL_TRANSLATION_DIRECTORIES"] = str(tmp_path)
    Babel(app, locale_selector=lambda: "es")
    return app


class TestLabels:
    def test_a_plain_label_is_translated_at_render_time(self, spanish_app):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(spanish_app, account="user"):
            section = menu_sections()[0]
        assert section["label"] == "Menú"
        assert section["entries"][0]["label"] == "Explorar"

    def test_a_lazy_label(self, spanish_app):
        register_menu_item("explore", lazy_gettext("Explore"), endpoint="explore.index")
        with serving(spanish_app, account="user"):
            assert menu()[0]["label"] == "Explorar"

    def test_a_callable_label(self, spanish_app):
        register_menu_item("explore", lambda: "Datasets (3)", endpoint="explore.index")
        with serving(spanish_app, account="user"):
            assert menu()[0]["label"] == "Datasets (3)"

    def test_without_babel_the_label_is_as_written(self, app):
        register_menu_item("explore", lazy_gettext("Explore"), endpoint="explore.index")
        register_menu_item("profile", "Profile", endpoint="profile.edit")
        with serving(app, account="user"):
            assert [i["label"] for i in menu()] == ["Explore", "Profile"]

    @pytest.mark.parametrize(
        "label",
        ["", None, lambda: "", lazy_gettext("")],
        ids=["empty", "none", "callable", "lazy"],
    )
    @pytest.mark.parametrize("app_name", ["spanish_app", "app"])
    def test_a_section_without_a_heading(self, request, app_name, label):
        # gettext("") answers with the header of the catalog, and str(None)
        # is "None": neither may reach the sidebar as a heading, nor _l("").
        served = request.getfixturevalue(app_name)
        register_menu_section("quiet", label, 150)
        register_menu_item(
            "explore", "Explore", endpoint="explore.index", section="quiet"
        )
        with serving(served, account="user"):
            assert [(s["key"], s["label"]) for s in menu_sections()] == [("quiet", "")]


# ---------------------------------------------------------------------------
# The product's [tool.splent.layout.menu]
# ---------------------------------------------------------------------------


class TestProductLayout:
    def test_hide_removes_an_entry_from_both_menus(self, app):
        app.config["SPLENT_LAYOUT_MENU"] = {"hide": ["explore", "profile"]}
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_menu_item("events", "Events", endpoint="events.admin_list")
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        with serving(app, account="user"):
            assert keys(menu()) == ["events"]
            assert user_menu() == []

    def test_order_overrides_the_feature_order(self, app):
        app.config["SPLENT_LAYOUT_MENU"] = {"order": {"events": 1}}
        register_menu_item("explore", "Explore", endpoint="explore.index", order=10)
        register_menu_item("events", "Events", endpoint="events.admin_list", order=50)
        with serving(app, account="user"):
            assert keys(menu()) == ["events", "explore"]

    def test_a_hidden_entry_never_asks_its_badge(self, app):
        app.config["SPLENT_LAYOUT_MENU"] = {"hide": ["events"]}
        register_menu_item(
            "events", "Events", endpoint="events.admin_list", badge=lambda: 1 / 0
        )
        with serving(app, account="user"):
            assert menu() == []

    def test_unknown_keys_are_listed(self, app):
        app.config["SPLENT_LAYOUT_MENU"] = {
            "hide": ["explore", "datasets"],
            "order": {"profile": 1, "zenodo": 2},
        }
        register_menu_item("explore", "Explore", endpoint="explore.index")
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        with app.app_context():
            assert unknown_menu_keys() == ["datasets", "zenodo"]
        assert unknown_menu_keys(app) == ["datasets", "zenodo"]

    def test_unknown_keys_of_a_parsed_table(self):
        register_menu_item("explore", "Explore", endpoint="explore.index")
        layout = parse_layout_menu({"hide": ["explore", "typo"]})
        assert unknown_menu_keys(layout=layout) == ["typo"]

    def test_no_table_means_nothing_hidden(self, app):
        with app.app_context():
            assert layout_menu() == {"hide": [], "order": {}}
            assert unknown_menu_keys() == []

    def test_parse_normalizes(self):
        assert parse_layout_menu({"hide": [" explore "], "order": {"events": 3}}) == {
            "hide": ["explore"],
            "order": {"events": 3},
        }
        assert parse_layout_menu({}) == {"hide": [], "order": {}}
        assert parse_layout_menu(None) == {"hide": [], "order": {}}

    @pytest.mark.parametrize(
        "raw, message",
        [
            ({"hide": "explore"}, "hide must be a list"),
            ({"hide": ["explore", 3]}, "hide must be a list"),
            ({"order": ["explore"]}, "order must be a table"),
            ({"order": {"explore": "1"}}, "order must be a table"),
            ({"order": {"explore": True}}, "order must be a table"),
            ({"hidden": ["explore"]}, "unknown option 'hidden'"),
            (["explore"], "must be a table"),
        ],
    )
    def test_parse_refuses_a_malformed_table(self, raw, message):
        with pytest.raises(ValueError, match=message):
            parse_layout_menu(raw)

    def test_a_malformed_config_value_counts_as_empty_while_serving(self, app):
        app.config["SPLENT_LAYOUT_MENU"] = {"hide": "explore"}
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="user"):
            assert keys(menu()) == ["explore"]


# ---------------------------------------------------------------------------
# The user menu
# ---------------------------------------------------------------------------


class TestUserMenu:
    def test_entries_go_to_the_account_section_by_default(self, app):
        register_user_menu_item(
            "profile", "Profile", endpoint="profile.edit", icon="user"
        )
        register_user_menu_item("logout", "Log out", endpoint="auth.logout", order=900)
        with serving(app, "/profile", account="user"):
            items = user_menu()
            sections = user_menu_sections()
        assert keys(items) == ["profile", "logout"]
        assert items[0]["active"] is True
        assert items[0]["section"] == "account"
        assert [s["key"] for s in sections] == ["account"]

    def test_anonymous_visitors_get_the_anonymous_entries(self, app):
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        register_user_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        with serving(app):
            assert keys(user_menu()) == ["login"]

    def test_the_user_menu_and_the_sidebar_each_have_their_current_entry(self, app):
        register_menu_item("me", "Me", endpoint="profile.edit", section="account")
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        with serving(app, "/profile", account="user"):
            assert menu("account")[0]["active"] is True
            assert user_menu()[0]["active"] is True

    def test_a_dividers_dropdown(self, app):
        register_menu_section("developer", "Developer", 300)
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")
        register_user_menu_item(
            "tokens", "API tokens", href="/tokens", section="developer"
        )
        with serving(app, account="user"):
            assert [(s["key"], keys(s["entries"])) for s in user_menu_sections()] == [
                ("developer", ["tokens"]),
                ("account", ["profile"]),
            ]


# ---------------------------------------------------------------------------
# One request, then the next
# ---------------------------------------------------------------------------


class TestPerRequest:
    def test_each_request_resolves_for_its_own_account(self, app):
        register_menu_item("users", "Users", endpoint="admin.users", roles=("admin",))
        with app.app_context():
            # One app context, two requests: g is shared, the answer is not.
            with app.test_request_context("/"):
                login_user(ACCOUNTS["admin"], force=True)
                assert keys(menu()) == ["users"]
            with app.test_request_context("/"):
                login_user(ACCOUNTS["user"], force=True)
                assert menu() == []

    def test_outside_a_request_nobody_is_signed_in_and_nothing_is_current(self, app):
        register_menu_item("start", "Start", href="/", section="anonymous")
        with app.app_context():
            assert [(i["key"], i["active"]) for i in menu("anonymous")] == [
                ("start", False)
            ]

    def test_outside_a_request_an_endpoint_entry_is_left_out(self, app):
        # Without SERVER_NAME, url_for raises RuntimeError outside a request.
        register_menu_item("start", "Start", href="/", section="anonymous")
        register_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        register_user_menu_item(
            "signin", "Sign in", endpoint="auth.login", section="anonymous"
        )
        with app.app_context():
            assert keys(menu("anonymous")) == ["start"]
            assert [s["key"] for s in menu_sections()] == ["anonymous"]
            assert user_menu() == []
            assert user_menu_sections() == []

    def test_outside_a_request_with_a_server_name_the_url_is_built(self, app):
        app.config["SERVER_NAME"] = "example.org"
        register_menu_item(
            "login", "Log in", endpoint="auth.login", section="anonymous"
        )
        with app.app_context():
            assert [i["url"] for i in menu("anonymous")] == ["http://example.org/login"]

    def test_outside_any_app_context_the_menus_are_empty(self):
        register_menu_item("start", "Start", href="/", section="anonymous")
        register_user_menu_item("login", "Log in", href="/login", section="anonymous")
        assert menu("anonymous") == []
        assert menu_sections() == []
        assert user_menu() == []
        assert user_menu_sections() == []


# ---------------------------------------------------------------------------
# Jinja
# ---------------------------------------------------------------------------


class TestJinja:
    def test_the_globals_are_registered(self, app):
        JinjaManager(app)
        for name, func in {
            "menu": menu,
            "menu_sections": menu_sections,
            "menu_slot": menu_slot,
            "user_menu": user_menu,
            "user_menu_sections": user_menu_sections,
        }.items():
            assert app.jinja_env.globals[name] is func

    def test_a_section_holds_its_entries_under_entries(self, app):
        # Not "items": a template reads section.items as the dict's method.
        register_menu_item("explore", "Explore", endpoint="explore.index")
        with serving(app, account="user"):
            assert sorted(menu_sections()[0]) == ["entries", "key", "label"]

    def test_a_template_draws_the_menu(self, app):
        JinjaManager(app)
        register_menu_item("explore", "Explore", endpoint="explore.index", badge=2)
        source = (
            "{% for s in menu_sections() %}[{{ s.label }}]"
            "{% for i in s.entries %}<a href='{{ i.url }}'"
            "{% if i.aria_current %} aria-current='{{ i.aria_current }}'{% endif %}>"
            "{{ i.label }}{% if i.badge %} ({{ i.badge }}){% endif %}</a>"
            "{% endfor %}{% endfor %}"
        )
        with serving(app, "/explore", account="user"):
            html = render_template_string(source)
        assert html == "[Menu]<a href='/explore' aria-current='page'>Explore (2)</a>"


class TestMenuSlot:
    """A shell that draws the registry draws a menu slot through menu_slot:
    the features that fill the slot alone show, those with entries do not
    show twice."""

    @pytest.fixture(autouse=True)
    def _hooks(self):
        # A booted registry left by another test would credit the callbacks
        # to the test module instead of the feature that holds them.
        from splent_framework.hooks.template_hooks import clear_hooks
        from splent_framework.refinement.registry import clear_registry

        clear_registry()
        clear_hooks()
        yield
        clear_hooks()
        clear_registry()

    @staticmethod
    def _hook(feature, html):
        def draw():
            return html

        draw.__module__ = f"splent_io.{feature}.hooks"
        return draw

    def test_only_the_features_without_entries_are_drawn(self, monkeypatch):
        from splent_framework.hooks.template_hooks import register_template_hook

        slot = "layout.sidebar.authenticated.items"
        register_template_hook(slot, self._hook("splent_feature_profile", "profile"))
        register_template_hook(slot, self._hook("splent_feature_notes", "notes"))
        monkeypatch.setattr(
            menu_registry, "_calling_feature", lambda: "splent_feature_profile"
        )
        register_user_menu_item("profile", "Profile", endpoint="profile.edit")

        assert [hook() for hook in menu_slot(slot)] == ["notes"]

    def test_clear_menus_forgets_who_registered(self, monkeypatch):
        from splent_framework.hooks.template_hooks import register_template_hook

        slot = "layout.authenticated_sidebar"
        register_template_hook(slot, self._hook("splent_feature_notes", "notes"))
        monkeypatch.setattr(
            menu_registry, "_calling_feature", lambda: "splent_feature_notes"
        )
        register_menu_item("notes", "Notes", endpoint="notes.index")
        assert menu_slot(slot) == []

        clear_menus()

        assert [hook() for hook in menu_slot(slot)] == ["notes"]

    def test_an_entry_belongs_to_the_feature_that_registers_it(self):
        register_menu_item("explore", "Explore", endpoint="explore.index")

        assert menu_registry._owners == {"tests"}
