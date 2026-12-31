from flask import Flask
from splent_framework.assets.asset_registry import get_assets, render_assets
from splent_framework.assets.feature_assets import feature_script, feature_style
from splent_framework.context.context_manager import build_jinja_context
from splent_framework.dates import format_date, format_datetime, time_tag, to_field
from splent_framework.empty import empty_state
from splent_framework.pages import pager
from splent_framework.security import escapes, trusted_or_clean
from splent_framework.utils.text import summary
from splent_framework.sizes import format_size
from splent_framework.decorators.decorators import has_role
from splent_framework.hooks.template_hooks import (
    get_template_hooks,
    render_template_hooks,
)
from splent_framework.i18n import localized
from splent_framework.icons import icon
from splent_framework.layout.shells import shell
from splent_framework.managers.security_headers_manager import csp_nonce
from splent_framework.params.runtime import param
from splent_framework.nav.menu_registry import (
    menu,
    menu_sections,
    menu_slot,
    user_menu,
    user_menu_sections,
)
from splent_framework.rich_text import safe_url, sanitize_html
from splent_framework.fields import field_inputs, field_values
from splent_framework.people import person_name, person_url
from splent_framework.periods import deadline_text, is_open, period_picker
from splent_framework.roles import role_label
from splent_framework.ui.parts import delete_button, flashes
from splent_framework.urls import external_url_for
from splent_framework.settings.settings_schema import get_config, setting_value


class JinjaManager:
    def __init__(self, app: Flask, context: dict | None = None):
        self.app = app
        self.context = context or {}
        self._register_context_processor()
        self._register_globals()
        self._register_filters()

    def _register_context_processor(self):
        @self.app.context_processor
        def inject_vars():
            return build_jinja_context(self.app, self.context)

    def _register_globals(self):
        self.app.jinja_env.globals["get_template_hooks"] = get_template_hooks
        # The rendered output of a slot as one Markup string, so a template
        # can ask "did any feature contribute here?" and fall back to its own
        # markup only when the answer is no. Iterating get_template_hooks
        # cannot tell an empty contribution from an absent one.
        self.app.jinja_env.globals["render_template_hooks"] = render_template_hooks
        self.app.jinja_env.globals["get_assets"] = get_assets
        self.app.jinja_env.globals["render_assets"] = render_assets
        # A feature's bundle as its build wrote it (assets/meta/manifest.json):
        # {{ feature_script('uploads') }} draws the providers it consumes
        # first, the integrity of a production build and the CSP nonce, and
        # {{ feature_style('uploads') }} its stylesheet.
        self.app.jinja_env.globals["feature_script"] = feature_script
        self.app.jinja_env.globals["feature_style"] = feature_style
        # Product-supplied strings that still have to follow the language
        # switcher. A feature translates its own text through gettext; a
        # value the product wrote in its .env cannot be in any catalog, and
        # without this it stays in one language forever.
        self.app.jinja_env.globals["localized"] = localized
        # A setting a feature declared as admin-editable, resolved through
        # the panel and then the environment. Templates reaching for
        # config.SOMETHING see only the environment, so a value changed in
        # the panel would appear to do nothing.
        self.app.jinja_env.globals["feature_setting"] = setting_value
        self.app.jinja_env.globals["feature_settings"] = get_config
        # A parameter a feature declares in [tool.splent.config_schema],
        # typed, and from the panel for a runtime one:
        # {{ param('media', 'MEDIA_PUBLIC_GALLERY') }}. A key the feature
        # does not declare fails the render instead of reading as nothing.
        self.app.jinja_env.globals["param"] = param
        # Whether a URL endpoint exists in this product's derivation. Lets one
        # feature's template link to another's route only when that feature is
        # installed, degrading to nothing otherwise: {% if
        # has_endpoint('edition_staff.admin_edition') %}…{% endif %}.
        self.app.jinja_env.globals["has_endpoint"] = self._has_endpoint
        # Whether the signed-in account may open a screen role_required
        # gates, so a template shows a link or a button only to the accounts
        # the screen lets in: {% if has_role('admin', endpoint='x.y') %}.
        # Pass the endpoint the link opens, so an access policy counts.
        self.app.jinja_env.globals["has_role"] = has_role
        # The application shell's menus, resolved for the account being
        # served: the entries it may open, the current one marked, badges
        # counted. Plain data, so the shell owns all of the markup.
        self.app.jinja_env.globals["menu"] = menu
        self.app.jinja_env.globals["menu_sections"] = menu_sections
        self.app.jinja_env.globals["user_menu"] = user_menu
        self.app.jinja_env.globals["user_menu_sections"] = user_menu_sections
        # The callbacks of a menu slot whose features register no entry, so
        # a shell that draws the registry still draws a link a feature adds
        # only through the slot, and no entry twice.
        self.app.jinja_env.globals["menu_slot"] = menu_slot
        # The layout a page extends, by shell rather than by file name:
        # {% extends shell('app') %}. See layout/shells.py.
        self.app.jinja_env.globals["shell"] = shell
        # The request's Content-Security-Policy nonce, for the tags a
        # template owns: <script nonce="{{ csp_nonce() }}">.
        self.app.jinja_env.globals["csp_nonce"] = csp_nonce
        # An icon of the set a shell registered, drawn as inline SVG:
        # {{ icon("download") }}. See icons/__init__.py.
        self.app.jinja_env.globals["icon"] = icon
        # What a page or a list says when it has nothing to show, one way
        # for every feature: {{ empty_state(title, text, icon, action) }}.
        # See empty/__init__.py.
        self.app.jinja_env.globals["empty_state"] = empty_state
        # {{ pager(page) }} under a list paged with pages.page_of().
        self.app.jinja_env.globals["pager"] = pager
        # What a view flashed, and the button that asks and removes a row:
        # {{ flashes() }}, {{ delete_button(url, note.title) }}. See
        # ui/parts.py.
        self.app.jinja_env.globals["flashes"] = flashes
        self.app.jinja_env.globals["delete_button"] = delete_button
        self.app.jinja_env.globals["role_label"] = role_label
        self.app.jinja_env.globals["person_name"] = person_name
        self.app.jinja_env.globals["person_url"] = person_url
        self.app.jinja_env.globals["deadline_text"] = deadline_text
        self.app.jinja_env.globals["is_open"] = is_open
        self.app.jinja_env.globals["period_picker"] = period_picker
        # The fields a product adds to a form. See splent_framework.fields.
        self.app.jinja_env.globals["field_inputs"] = field_inputs
        self.app.jinja_env.globals["field_values"] = field_values
        # {{ post.content | summary }}: plain text for a meta description.
        self.app.jinja_env.filters["summary"] = summary
        # Escaping is not left to each template. Every template but a plain
        # text one (a mail body, .txt) escapes what it prints, and | safe
        # trusts only markup code marked as such (Markup, a hook's output,
        # tojson): any other string it gets is cleaned as rich text, so a
        # stored value under | safe cannot run a script (security.py).
        self.app.jinja_env.autoescape = escapes
        self.app.jinja_env.filters["safe"] = trusted_or_clean
        # A link on the site's own address, never on the request's Host, for
        # a page a mail is made from: {{ external_url_for("reset.form") }}.
        # See urls/__init__.py.
        self.app.jinja_env.globals["external_url_for"] = external_url_for

    def _register_filters(self):
        # HTML a feature stored, cut down to the rich text allowlist:
        # {{ event.description | rich_text }}. A stored value is never
        # rendered with | safe, which runs whatever it contains. The list
        # and the reasons for it are in rich_text/sanitize.py.
        self.app.jinja_env.filters["rich_text"] = sanitize_html
        # A stored address in href or src: {{ event.link | safe_url }}
        # gives "" for javascript:, data: and any scheme but http, https
        # and mailto, so a bad link points nowhere instead of running.
        self.app.jinja_env.filters["safe_url"] = safe_url
        # Dates in the page's language and the product's time zone, one
        # way for every page: {{ x.created_at | date }}, | datetime, and
        # | time_tag for a <time> with the full date on hover. See
        # dates/__init__.py.
        self.app.jinja_env.filters["date"] = format_date
        self.app.jinja_env.filters["datetime"] = format_datetime
        self.app.jinja_env.filters["time_tag"] = time_tag
        # The value of an <input type="datetime-local">, on the site's clock.
        self.app.jinja_env.filters["datetime_field"] = to_field
        # A size in bytes as words, the upload zone's way: {{ n | filesize }}
        # gives "1.5 MB". See sizes/__init__.py.
        self.app.jinja_env.filters["filesize"] = format_size

    def _has_endpoint(self, name: str) -> bool:
        return name in self.app.view_functions
