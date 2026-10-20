"""The layouts a page extends, named by the shell they belong to.

``shell`` is also a Jinja global::

    {% extends shell('app') %}
"""

from splent_framework.layout.shells import SHELL_SETTINGS, SHELL_TEMPLATES, shell

__all__ = ["SHELL_SETTINGS", "SHELL_TEMPLATES", "shell"]
