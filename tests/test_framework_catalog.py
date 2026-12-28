"""The framework's own Spanish catalog says every word its UI script shows."""

import os
import re

from babel.messages.mofile import read_mo
from babel.messages.pofile import read_po

import splent_framework.ui as ui
from splent_framework.managers.locale_manager import FRAMEWORK_TRANSLATIONS

PO = os.path.join(FRAMEWORK_TRANSLATIONS, "es", "LC_MESSAGES", "messages.po")
MO = os.path.join(FRAMEWORK_TRANSLATIONS, "es", "LC_MESSAGES", "messages.mo")


def _spanish():
    with open(PO, "rb") as f:
        return {m.id: m.string for m in read_po(f) if m.id}


def test_every_ui_script_label_has_its_spanish():
    with open(ui.__file__, encoding="utf-8") as f:
        labels = set(re.findall(r'_\("([^"]+)"\)', f.read()))
    assert "Show password" in labels
    spanish = _spanish()
    assert {label for label in labels if not spanish.get(label)} == set()


def test_the_catalog_is_compiled():
    """By content, since a checkout writes both files in any order."""
    with open(MO, "rb") as f:
        compiled = {m.id: m.string for m in read_mo(f) if m.id}
    with open(PO, "rb") as f:
        written = {
            m.id: m.string for m in read_po(f) if m.id and m.string and not m.fuzzy
        }
    assert compiled == written
