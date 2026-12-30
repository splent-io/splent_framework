"""The words of a product: what it says instead of what its features say.

    [tool.splent.wording]
    "My submissions" = { es = "Mis evidencias", en = "My evidence" }
    "Text" = "Description"

The key is the sentence as the feature writes it, in English. It is the
whole sentence and not a word in it, because changing one word breaks the
ones around it in most languages. A language left out keeps what the feature
says, and a plain string is for all of them.

It changes that sentence wherever it is said in the product.
"""

import re

from flask_babel import Domain, get_locale

from splent_framework.params.fields import check_text

#: Where the app keeps them.
WORDING = "splent_wording"

_PLACEHOLDER = re.compile(r"%\((\w+)\)[a-z]")


def wording_errors(wording) -> list[str]:
    """What is wrong with a [tool.splent.wording] table."""
    if not isinstance(wording, dict):
        return ["it must be a table, one entry per sentence"]
    errors = []
    for sentence, said in wording.items():
        if wrong := check_text(said):
            errors.append(f"{sentence!r}: {wrong}")
            continue
        known = set(_PLACEHOLDER.findall(sentence))
        for text in said.values() if isinstance(said, dict) else [said]:
            for name in sorted(set(_PLACEHOLDER.findall(text)) - known):
                errors.append(f"{sentence!r}: it has no %({name})s to show")
            if known and "%" in _PLACEHOLDER.sub("", text).replace("%%", ""):
                errors.append(f"{sentence!r}: write %% for a percent sign")
    return errors


def words_for(wording: dict, locale: str) -> dict:
    """What is said in ``locale``: the exact one, or its language."""
    locale = locale.replace("-", "_").lower()
    words = {}
    for sentence, said in wording.items():
        if isinstance(said, dict):
            said = {str(k).replace("-", "_").lower(): v for k, v in said.items()}
            said = said.get(locale) or said.get(locale.split("_")[0])
        if said:
            words[sentence] = said
    return words


class WordedDomain(Domain):
    """The catalogs of the features, with the product's words over them."""

    def __init__(self, app, domain):
        super().__init__(domain=domain)
        self._app = app
        self._worded = {}

    def get_translations(self):
        translations = super().get_translations()
        wording = self._app.extensions.get(WORDING)
        if wording:
            locale = str(get_locale())
            if self._worded.get(locale) is not translations:
                translations._catalog.update(words_for(wording, locale))
                self._worded[locale] = translations
        return translations
