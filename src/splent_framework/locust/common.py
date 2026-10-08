"""Helpers for feature locustfiles.

Faker comes from splent_framework[dev], which the product's dev image installs.
The CSRF token is read with the standard library's HTML parser, so nothing
else is needed.
"""

import logging
from html.parser import HTMLParser

from faker import Faker

fake = Faker()
logger = logging.getLogger(__name__)


class _CsrfTokenParser(HTMLParser):
    """Records the value of the first ``<input name="csrf_token">``."""

    def __init__(self):
        super().__init__()
        self.token = None

    def handle_starttag(self, tag, attrs):
        if self.token is not None or tag != "input":
            return
        values = dict(attrs)
        if values.get("name") == "csrf_token" and values.get("value") is not None:
            self.token = values["value"]

    handle_startendtag = handle_starttag


def get_csrf_token(response):
    parser = _CsrfTokenParser()
    parser.feed(response.text)
    parser.close()
    if parser.token is None:
        logger.debug("CSRF token not found. Response HTML: %s", response.text)
        raise ValueError("CSRF token not found in the response")
    return parser.token
