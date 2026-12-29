"""
PyprojectReader — single source of truth for reading pyproject.toml in SPLENT.

All framework and CLI code that needs to *read* a pyproject.toml should go
through this class instead of calling ``tomllib.load()`` directly.

Write operations (feature add/remove, version bumps) are CLI-specific and
remain in the CLI, which edits the file in place so comments and layout stay
(``splent_cli.utils.toml_edit``).

Usage::

    # Active app (uses SPLENT_APP + WORKING_DIR env vars)
    reader = PyprojectReader.for_active_app()

    # Explicit directory containing a pyproject.toml
    reader = PyprojectReader.for_product("/workspace/my_app")

    # Specific file path
    reader = PyprojectReader("/workspace/my_app/pyproject.toml")

    reader.features       # list[str]
    reader.name           # str | None
    reader.version        # str | None
    reader.uvl_config     # dict  ([tool.splent.uvl])
    reader.splent_config  # dict  ([tool.splent])
    reader.layout_menu    # dict | None  ([tool.splent.layout.menu])
    reader.csp            # dict | None  ([tool.splent.csp])
"""

import logging
import os
import tomllib

from splent_framework.utils.product_line import expand

logger = logging.getLogger(__name__)

# SPLENT_ENV aliases, the same table ConfigManager uses to pick the Flask
# profile (managers/config_manager._PROFILE_BY_ENV), so the value that selects
# ProductionConfig also selects features_prod.
_ENV_ALIASES = {
    "dev": "dev",
    "development": "dev",
    "prod": "prod",
    "production": "prod",
    "test": "test",
    "testing": "test",
}

# Org used by an entry that names none ("splent_feature_auth@v1.0.0"), as in
# managers.feature_loader.FeatureEntryParser.
_DEFAULT_ORG = "splent-io"


def normalize_splent_env(value: str | None) -> str | None:
    """Return the canonical SPLENT_ENV (``dev``, ``prod``, ``test``) or None.

    The value is stripped and lowercased, and the long aliases
    (``development``, ``production``, ``testing``) map to the short form.
    An unknown value is returned lowercased, so ``features_<value>`` is read
    as before; an empty value is None (base features only).
    """
    if value is None:
        return None
    env = value.strip().lower()
    if not env:
        return None
    return _ENV_ALIASES.get(env, env)


def strip_source(entry: str) -> str:
    """*entry* without the host it comes from, when it names one.

    A reference may name its git host first, as a Go module path does:
    ``github.com/acme/splent_feature_x@v1.0.0``. The host only says where the
    CLI fetches the feature from; the application knows the feature by
    ``acme/splent_feature_x``. Three parts mean the first is a host, which
    has a dot or a port, or is ``localhost``. Anything else is returned as
    is, and ``splent check:features`` reports it.
    """
    parts = entry.partition("@")[0].split("/")
    if len(parts) == 3:
        first = parts[0]
        if "." in first or ":" in first or first == "localhost":
            return entry[len(first) + 1 :]
    return entry


def _feature_identity(entry: str) -> tuple[tuple[str, str], str | None]:
    """Return ``((org, name), version)`` for a feature entry.

    The org is normalised the way the CLI does it ('-' and '.' become '_'),
    so "splent-io/x", "splent_io/x" and "x" are the same feature, and a
    host in front ("github.com/acme/x") is not part of the identity.
    """
    org, sep, rest = strip_source(entry).partition("/")
    if not sep:
        org, rest = _DEFAULT_ORG, entry
    name, at, version = rest.partition("@")
    org_safe = org.replace("-", "_").replace(".", "_")
    return (org_safe, name), (version if at else None)


class PyprojectReader:
    """Read-only access to the contents of a pyproject.toml file."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._data: dict = self._load()

    # ── constructors ──────────────────────────────────────────────────────

    @classmethod
    def for_active_app(cls) -> "PyprojectReader":
        """
        Load pyproject.toml for the currently active SPLENT_APP.
        Resolves path via WORKING_DIR + SPLENT_APP environment variables.
        """
        from splent_framework.utils.path_utils import PathUtils

        path = os.path.join(PathUtils.get_app_base_dir(), "pyproject.toml")
        return cls(path)

    @classmethod
    def for_product(cls, product_dir: str) -> "PyprojectReader":
        """Load pyproject.toml from a product root directory."""
        return cls(os.path.join(product_dir, "pyproject.toml"))

    # ── internal ──────────────────────────────────────────────────────────

    def _load(self) -> dict:
        if not os.path.exists(self._path):
            raise FileNotFoundError(f"pyproject.toml not found at {self._path}")
        try:
            with open(self._path, "rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise RuntimeError(f"Invalid TOML in {self._path}: {e}") from e
        return expand(data, os.path.dirname(self._path))

    # ── [project] ─────────────────────────────────────────────────────────

    @property
    def name(self) -> str | None:
        """Value of [project].name."""
        return self._data.get("project", {}).get("name")

    @property
    def version(self) -> str | None:
        """Value of [project].version."""
        return self._data.get("project", {}).get("version")

    @property
    def optional_dependencies(self) -> dict[str, list[str]]:
        """Full contents of [project.optional-dependencies] as {group: [entries]}."""
        raw = self._data.get("project", {}).get("optional-dependencies", {})
        return {
            group: [x.strip() for x in entries if isinstance(x, str) and x.strip()]
            for group, entries in raw.items()
            if isinstance(entries, list)
        }

    def _read_feature_list(self, key: str) -> list[str]:
        """Read a feature list from [tool.splent.<key>], with legacy fallback for base key."""
        raw = self._data.get("tool", {}).get("splent", {}).get(key)
        if raw is None and key == "features":
            raw = (
                self._data.get("project", {})
                .get("optional-dependencies", {})
                .get("features", [])
            )
        if raw is None:
            return []
        if not isinstance(raw, list):
            raise ValueError(
                f"[tool.splent.{key}] in {self._path} must be a list, got {type(raw).__name__}"
            )
        return [x.strip() for x in raw if isinstance(x, str) and x.strip()]

    @property
    def features(self) -> list[str]:
        """Base feature entries from ``[tool.splent.features]`` (always active)."""
        return self._read_feature_list("features")

    @property
    def features_dev(self) -> list[str]:
        """Dev-only feature entries from ``[tool.splent.features_dev]``."""
        return self._read_feature_list("features_dev")

    @property
    def features_prod(self) -> list[str]:
        """Prod-only feature entries from ``[tool.splent.features_prod]``."""
        return self._read_feature_list("features_prod")

    def features_for_env(self, env: str | None = None) -> list[str]:
        """Return merged feature list: base + env-specific (deduplicated).

        Entries are deduplicated by feature identity (normalised org and
        package name), keeping the first spelling. The same package declared
        with two different versions raises ValueError naming both entries.

        Args:
            env: ``"dev"``, ``"prod"``, ``"test"``, one of their long aliases
                (see :func:`normalize_splent_env`), or ``None`` (base only).
        """
        entries = list(self.features)
        env = normalize_splent_env(env)
        if env:
            entries += self._read_feature_list(f"features_{env}")

        merged: list[str] = []
        seen: dict[tuple[str, str], tuple[str, str | None]] = {}
        for entry in entries:
            identity, version = _feature_identity(entry)
            if identity in seen:
                first, first_version = seen[identity]
                if version != first_version:
                    raise ValueError(
                        f"Feature {identity[1]} is declared twice with different "
                        f"versions in {self._path}: {first!r} and {entry!r}. "
                        "Keep one entry."
                    )
                continue
            seen[identity] = (entry, version)
            merged.append(entry)
        return merged

    # ── [tool.splent] ─────────────────────────────────────────────────────

    @property
    def splent_config(self) -> dict:
        """Full contents of [tool.splent]."""
        return self._data.get("tool", {}).get("splent", {})

    @property
    def uvl_config(self) -> dict:
        """Contents of [tool.splent.uvl] (mirror, doi, file, …)."""
        return self.splent_config.get("uvl", {})

    @property
    def contract(self) -> dict:
        """Contents of [tool.splent.contract]."""
        return self.splent_config.get("contract", {})

    @property
    def extensible_contract(self) -> dict:
        """Contents of [tool.splent.contract.extensible] — what can be overridden."""
        return self.contract.get("extensible", {})

    @property
    def refinement_config(self) -> dict:
        """Contents of [tool.splent.refinement] — what this feature overrides."""
        return self.splent_config.get("refinement", {})

    @property
    def layout_config(self) -> dict:
        """Contents of [tool.splent.layout] (base_template, hooks, menu)."""
        layout = self.splent_config.get("layout", {})
        return layout if isinstance(layout, dict) else {}

    @property
    def layout_menu(self) -> dict | None:
        """Contents of [tool.splent.layout.menu], or None when it is absent.

        Returned as written; ``splent_framework.nav.menu_registry.
        parse_layout_menu`` checks and normalizes it.
        """
        return self.layout_config.get("menu")

    @property
    def csp(self) -> dict | None:
        """Contents of [tool.splent.csp], or None when it is absent: the
        sources the product approves for what its features ask to add to
        the Content-Security-Policy (``splent_framework.managers.csp``)."""
        return self.splent_config.get("csp")

    # ── helpers ───────────────────────────────────────────────────────────

    @property
    def path(self) -> str:
        """Absolute path to the pyproject.toml file."""
        return self._path

    def __repr__(self) -> str:
        return f"PyprojectReader({self._path!r})"
