"""splent_framework.locust.common, the helpers feature locustfiles import."""

import ast
import importlib
import re
import sys
import tomllib
import types
from pathlib import Path

import pytest

MODULE = "splent_framework.locust.common"
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "splent_framework" / "locust" / "common.py"

# Import name -> distribution name, for the third-party modules this file may use.
DISTRIBUTIONS = {"faker": "faker", "bs4": "beautifulsoup4"}


class _FakeFaker:
    def email(self):
        return "someone@example.com"


@pytest.fixture
def common(monkeypatch):
    """Import the module with a stub faker, which the test venv may not have."""
    faker = types.ModuleType("faker")
    faker.Faker = _FakeFaker
    monkeypatch.setitem(sys.modules, "faker", faker)
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    return importlib.import_module(MODULE)


def _response(text):
    return types.SimpleNamespace(text=text)


def test_get_csrf_token_reads_the_hidden_input(common):
    html = """
    <html><body><form method="post">
      <input type="text" name="email" value="x@y.z">
      <input id="csrf_token" name="csrf_token" type="hidden" value="tok-123.abc">
    </form></body></html>
    """
    assert common.get_csrf_token(_response(html)) == "tok-123.abc"


def test_get_csrf_token_handles_attribute_order_and_self_closing(common):
    html = '<form><input value="v1" type="hidden" name="csrf_token" /></form>'
    assert common.get_csrf_token(_response(html)) == "v1"


def test_get_csrf_token_takes_the_first_token(common):
    html = (
        '<input name="csrf_token" value="first">'
        '<input name="csrf_token" value="second">'
    )
    assert common.get_csrf_token(_response(html)) == "first"


def test_get_csrf_token_unescapes_entities(common):
    html = '<input name="csrf_token" value="a&amp;b">'
    assert common.get_csrf_token(_response(html)) == "a&b"


def test_get_csrf_token_missing_raises(common):
    html = '<form><input name="email" value="x"></form>'
    with pytest.raises(ValueError, match="CSRF token not found"):
        common.get_csrf_token(_response(html))


def test_fake_is_a_faker_instance(common):
    assert isinstance(common.fake, _FakeFaker)


def _third_party_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return {
        n for n in names if n not in sys.stdlib_module_names and n != "splent_framework"
    }


def _declared_distributions() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    specs = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        specs.extend(extra)
    names = set()
    for spec in specs:
        name = re.split(r"[\s\[<>=!~;]", spec, maxsplit=1)[0]
        names.add(re.sub(r"[-_.]+", "-", name).lower())
    return names


def test_every_import_is_declared_by_the_framework():
    """The dev image installs splent_framework[dev], so that is where they go."""
    declared = _declared_distributions()
    missing = sorted(
        imp
        for imp in _third_party_imports(SOURCE)
        if DISTRIBUTIONS.get(imp, imp) not in declared
    )
    assert missing == [], f"undeclared imports in locust/common.py: {missing}"


def test_faker_is_in_the_dev_extra():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = data["project"]["optional-dependencies"]["dev"]
    assert any(re.match(r"(?i)faker\b", spec) for spec in dev)
