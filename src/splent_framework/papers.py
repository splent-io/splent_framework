"""A page to print, or to save as a PDF from the browser.

    return render_paper("meetings/_minutes.html", title=..., back=url, meeting=m)

The template has only what goes on the paper, as one ``<section class="sheet">``
or several, each on a page of its own. It is A4 with room around it, without
the menus, and a bar on top that is not printed. A ``<style>`` in the template
comes after the one here, so it changes what it needs.
"""

from __future__ import annotations

from flask import render_template, render_template_string
from flask_babel import get_locale
from flask_babel import gettext as _
from markupsafe import Markup

_PAGE = """<!DOCTYPE html>
<html lang="{{ get_locale() }}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{{ paper_title }}</title>
<style nonce="{{ csp_nonce() }}">
@page { size: A4; margin: 18mm; }
* { box-sizing: border-box; }
body { margin: 0; background: #e9ecef; color: #1f2933; font: 11pt/1.5 system-ui, "Segoe UI", sans-serif; }
.bar { display: flex; gap: .5rem; justify-content: center; padding: 1rem; }
.bar button, .bar a { font: inherit; padding: .5rem 1rem; border: 1px solid #1f2933; border-radius: .4rem; background: #fff; color: #1f2933; text-decoration: none; cursor: pointer; }
.bar button { background: #1f2933; color: #fff; }
.sheet { width: 210mm; max-width: 100%; min-height: 297mm; margin: 0 auto 2rem; padding: 18mm; background: #fff; overflow-wrap: anywhere; }
.sheet h1 { font-size: 18pt; line-height: 1.25; margin: 0 0 6mm; }
.sheet h2 { font-size: 13pt; margin: 8mm 0 3mm; break-after: avoid; }
.sheet h3 { font-size: 11pt; margin: 5mm 0 1mm; break-after: avoid; }
.sheet p { margin: 0 0 3mm; }
.sheet table { width: 100%; border-collapse: collapse; }
.sheet thead { display: table-header-group; }
.sheet tr { break-inside: avoid; }
.sheet th, .sheet td { border: 1px solid #9aa5b1; padding: 2mm 3mm; text-align: left; vertical-align: top; }
.sheet .facts { display: grid; grid-template-columns: max-content 1fr; gap: 1mm 6mm; margin: 0 0 6mm; }
.sheet .facts dt { color: #52606d; }
.sheet .facts dd { margin: 0; }
@media print {
  body { background: #fff; }
  .bar { display: none; }
  .sheet { width: auto; min-height: 0; margin: 0; padding: 0; break-after: page; }
  .sheet:last-child { break-after: auto; }
}
</style>
</head>
<body>
<div class="bar"><button type="button" id="print">{{ print_label }}</button><a href="{{ paper_back }}">{{ back_label }}</a></div>
<main>{{ paper_body }}</main>
<script nonce="{{ csp_nonce() }}">document.getElementById("print").addEventListener("click", () => window.print());</script>
</body>
</html>
"""


def render_paper(template: str, *, title: str, back: str, **context) -> str:
    """``template`` on paper. ``title`` names the file that is saved, and
    ``back`` is where the button to go back leads."""
    return render_template_string(
        _PAGE,
        paper_title=title,
        paper_back=back,
        paper_body=Markup(render_template(template, **context)),  # noqa: S704
        print_label=_("Print or save as PDF"),
        back_label=_("Back"),
        get_locale=get_locale,
    )
