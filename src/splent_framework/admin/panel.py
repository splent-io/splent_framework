"""The screens that list, add, edit, regroup and delete a feature's items.

A content feature writes its five routes and the panel does the work::

    panel = Panel(projects_bp, Project, group="status", groups=["active", "past"])
    admin = projects_bp.group("/admin/projects", role_required(*PANEL_ROLES))

    @admin.get("")
    def admin_index():
        return panel.index()

    @admin.route("/new", methods=["GET", "POST"])
    def admin_new():
        return panel.new()

    @admin.route("/<int:project_id>/edit", methods=["GET", "POST"])
    def admin_edit(project_id):
        return panel.edit(project_id)

    @admin.post("/<int:project_id>/move")
    def admin_move(project_id):
        return panel.move(project_id)

    @admin.post("/<int:project_id>/delete")
    def admin_delete(project_id):
        return panel.delete(project_id)

It draws the feature's own ``projects/admin/list.html`` and
``projects/admin/form.html``. A save it refuses changes nothing and brings
the form back with what was typed.

A feature whose form is not one field per column extends :meth:`Panel.read`::

    class MemberPanel(Panel):
        def read(self, form):
            values, errors = super().read(form)
            values["roles"] = chosen_roles(form)
            return values, errors
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from math import isfinite
from types import SimpleNamespace

from flask import flash, redirect, render_template, request, url_for
from flask_babel import gettext as _

from splent_framework.content import unique_slug
from splent_framework.periods import of_period, period_shown
from splent_framework.dates import from_field
from splent_framework.db import db


class Panel:
    """The admin screens of ``model``, for the routes of ``blueprint``.

    ``item`` is the name the templates know an item by, the model's in lower
    case unless given. ``title`` is the column that names it and that its slug
    is made from, and the form must send it unless ``required`` is False.
    ``order`` are the columns the list is sorted by, ``"-published_at"`` for
    the latest first.

    ``group`` is the column the list is split by. ``groups`` are the values
    offered first, and ``ungrouped`` the one of an item without any, the
    column's default unless given.

    ``check`` receives what the form sent, by column, and returns the
    reasons it cannot be saved. ``readonly`` are columns the form never sets.
    ``moment`` reads a datetime-local field, as :func:`from_field` does unless
    given: the site's wall clock, kept in UTC.
    """

    def __init__(
        self,
        blueprint,
        model,
        *,
        item: str | None = None,
        title: str = "title",
        required: bool = True,
        order: tuple[str, ...] | None = None,
        group: str | None = None,
        groups: list[str] | tuple[str, ...] = (),
        ungrouped: str | None = None,
        check: Callable[[dict], list[str]] | None = None,
        readonly: tuple[str, ...] = (),
        moment: Callable[[str], datetime | None] = from_field,
    ):
        self.blueprint = blueprint
        self.model = model
        self.item = item or model.__name__.lower()
        self.title = title
        self.required = required
        self.order = order or ("order", title)
        self.group = group
        self.groups = list(groups)
        self.ungrouped = ungrouped
        self.check = check
        self.readonly = {"id", "slug", *readonly}
        self.moment = moment

    # ── The screens ──────────────────────────────────────────────────────

    def index(self, **context):
        """The list, as ``groups`` by group or, without one, as ``projects``
        (the item's name and an s). ``context`` goes to the template too."""
        if self.group:
            context = {
                "groups": self.grouped(),
                "known_groups": self.known_groups(),
                **context,
            }
        else:
            context = {f"{self.item}s": self.items(), **context}
        return render_template(f"{self.blueprint.name}/admin/list.html", **context)

    def new(self, **context):
        return self._form(None, context)

    def edit(self, item_id, **context):
        return self._form(db.get_or_404(self.model, item_id), context)

    def move(self, item_id):
        """Puts the item in the group the list's form sent."""
        item = db.get_or_404(self.model, item_id)
        group = (request.form.get("group") or "").strip()
        if group and group != getattr(item, self.group):
            setattr(item, self.group, group)
            db.session.commit()
            flash(
                _("Moved %(name)s to %(group)s.", name=self._name(item), group=group),
                "success",
            )
        return self._back()

    def delete(self, item_id):
        item = db.get_or_404(self.model, item_id)
        name = self._name(item)
        db.session.delete(item)
        db.session.commit()
        flash(_("Removed %(name)s.", name=name), "success")
        return self._back()

    # ── What they show ───────────────────────────────────────────────────

    def items(self) -> list:
        """Every item, drafts included, in order. One with a ``period_id``
        shows those of the period asked for."""
        by = [
            getattr(self.model, name.lstrip("-")).desc()
            if name.startswith("-")
            else getattr(self.model, name).asc()
            for name in self.order
        ]
        query = self.model.query
        if hasattr(self.model, "period_id"):
            query = of_period(query, self.model, period_shown())
        return query.order_by(*by).all()

    def grouped(self) -> dict[str, list]:
        """The items by group, the known groups first."""
        found: dict[str, list] = {}
        for item in self.items():
            group = getattr(item, self.group) or self._ungrouped()
            found.setdefault(group, []).append(item)
        known = [group for group in self.groups if group in found]
        return {group: found[group] for group in dict.fromkeys([*known, *found])}

    def known_groups(self) -> list[str]:
        """The groups an item can be put in: the known ones and any in use."""
        column = getattr(self.model, self.group)
        in_use = [value for (value,) in db.session.query(column).distinct() if value]
        return list(dict.fromkeys([*self.groups, *in_use]))

    # ── Saving ───────────────────────────────────────────────────────────

    def _form(self, item, context):
        if request.method != "POST":
            return self._draw(item, context)
        values, errors = self.read(request.form)
        if errors:
            for error in errors:
                flash(error, "danger")
            return self._draw(item, context, submitted=values), 400
        adding = item is None
        if adding:
            item = self.model()
        self._store(item, values)
        db.session.commit()
        name = self._name(item)
        flash(
            _("Added %(name)s.", name=name)
            if adding
            else _("Updated %(name)s.", name=name),
            "success",
        )
        return self.saved(item)

    def saved(self, item):
        """Where a save takes the reader, the list unless a feature says."""
        return self._back()

    def _store(self, item, values):
        renamed = values[self.title] != getattr(item, self.title)
        if renamed and "slug" in self.model.__table__.columns:
            item.slug = unique_slug(
                self.model, values[self.title], item.id, fallback=self.item
            )
        for name, value in values.items():
            setattr(item, name, value)
        db.session.add(item)

    def _draw(self, item, context, submitted=None):
        """The form. After a refusal ``submitted`` has what was typed over
        what is stored, so a field the form does not show keeps its value."""
        if submitted is not None:
            stored = {
                column.name: getattr(item, column.name)
                for column in self.model.__table__.columns
                if item is not None
            }
            submitted = SimpleNamespace(**{**stored, **submitted})
        if self.group:
            context = {"known_groups": self.known_groups(), **context}
        return render_template(
            f"{self.blueprint.name}/admin/form.html",
            **{self.item: item, "submitted": submitted, **context},
        )

    def read(self, form) -> tuple[dict, list[str]]:
        """What ``form`` sends for each column, and why it cannot be saved.

        The columns come from the model, so the ones a refinement adds are
        saved too. A column the form does not have is left alone, except a
        checkbox, which a browser sends only when it is ticked.
        """
        values, errors = {}, []
        for column in self.model.__table__.columns:
            name = column.name
            if name in self.readonly:
                continue
            if isinstance(column.type, db.Boolean):
                values[name] = name in form
            elif name in form:
                values[name], error = self._value(column, form[name].strip())
                if error:
                    errors.append(error)
        if not values.setdefault(self.title, "") and self.required:
            label = _label(self.title)
            errors.insert(0, _("%(field)s is required.", field=label))
        if values.get(self.group) == "":
            values[self.group] = self._ungrouped()
        if self.check:
            errors += self.check(values)
        return values, errors

    def _value(self, column, text: str):
        """``text`` as ``column`` keeps it, and the reason it cannot, if any."""
        kind = column.type
        if isinstance(kind, db.String):
            if kind.length and len(text) > kind.length:
                return text, _(
                    "%(field)s is too long, %(most)s characters at most.",
                    field=_label(column.name),
                    most=kind.length,
                )
            return text, None
        if not text:
            return _default(column), None
        try:
            if isinstance(kind, db.Integer):
                return int(text), None
            if isinstance(kind, db.Numeric):  # Float is one of them
                number = float(text) if isinstance(kind, db.Float) else Decimal(text)
                if not isfinite(number):
                    raise ValueError(text)
                return number, None
            if isinstance(kind, db.DateTime):
                return self.moment(text), None
            if isinstance(kind, db.Date):
                return date.fromisoformat(text), None
        except (ValueError, InvalidOperation):
            # A number comes back as typed. A template formats a date, so one
            # nobody can read comes back empty.
            typed = None if isinstance(kind, (db.Date, db.DateTime)) else text
            return typed, _("%(field)s is not valid.", field=_label(column.name))
        return text, None

    # ── Small things ─────────────────────────────────────────────────────

    def _ungrouped(self):
        return self.ungrouped or _default(self.model.__table__.columns[self.group])

    def _name(self, item) -> str:
        return getattr(item, self.title) or self.item

    def _back(self):
        return redirect(url_for(f"{self.blueprint.name}.admin_index"))


def _label(name: str) -> str:
    return _(name.replace("_", " ").capitalize())


def _default(column):
    default = column.default
    return default.arg if default is not None and default.is_scalar else None
