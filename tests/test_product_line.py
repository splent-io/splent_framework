"""A product that follows a release of its line (utils.product_line)."""

import tomllib

import pytest

from splent_framework.utils.product_line import (
    LINE_FILE,
    LineError,
    collapse,
    expand,
    selection,
)
from splent_framework.utils.pyproject_reader import PyprojectReader

RELEASE = """
[line]
name = "wiki_spl"
version = "1.2.0"
[model]
doi = "10.5281/zenodo.1"
[runtime]
splent_framework = "1.46.0"
gunicorn = ">=23,<24"
[features.auth]
package = "splent_io/splent_feature_auth"
version = "v1.0.0"
always = true
[features.engine]
package = "splent_io/splent_feature_engine"
version = "v2.0.0"
[features.search]
package = "splent_io/splent_feature_search"
version = "v3.0.0"
needs = ["engine"]
"""


@pytest.fixture
def product(tmp_path):
    def make(splent, release=RELEASE):
        (tmp_path / "pyproject.toml").write_text("[tool.splent]\n" + splent)
        if release:
            (tmp_path / LINE_FILE).write_text(release)
        return PyprojectReader.for_product(str(tmp_path))

    return make


def test_two_lines_make_a_product(product):
    reader = product('line = "wiki_spl@1.2.0"\nselect = ["search"]')
    assert reader.features == [
        "splent_io/splent_feature_auth@v1.0.0",
        "splent_io/splent_feature_engine@v2.0.0",
        "splent_io/splent_feature_search@v3.0.0",
    ]
    splent = reader.splent_config
    assert splent["spl"] == "wiki_spl"
    assert splent["spl_model"] == {"doi": "10.5281/zenodo.1"}
    assert splent["runtime"]["splent_framework"] == "1.46.0"


def test_without_a_choice_it_has_what_every_product_has(product):
    reader = product('line = "wiki_spl@1.2.0"')
    assert reader.features == ["splent_io/splent_feature_auth@v1.0.0"]


@pytest.mark.parametrize(
    "own", ["splent-io/splent_feature_auth", "splent_io/splent_feature_auth@v1.0.1"]
)
def test_what_the_product_writes_wins(product, own):
    reader = product(f'line = "wiki_spl@1.2.0"\nfeatures = ["{own}"]')
    assert reader.features == [own]


def test_a_feature_the_product_keeps_for_development_is_not_in_the_base(product):
    reader = product(
        'line = "wiki_spl@1.2.0"\nselect = ["engine"]\n'
        'features_dev = ["splent_io/splent_feature_engine@v2.0.0"]'
    )
    assert reader.features == ["splent_io/splent_feature_auth@v1.0.0"]


def test_the_product_can_run_another_framework(product):
    reader = product(
        'line = "wiki_spl@1.2.0"\n[tool.splent.runtime]\nsplent_framework = "1.47.0"'
    )
    assert reader.splent_config["runtime"] == {
        "splent_framework": "1.47.0",
        "gunicorn": ">=23,<24",
    }


def test_a_product_without_a_line_reads_as_before(product):
    reader = product('features = ["splent_io/splent_feature_x@v1"]', release=None)
    assert reader.features == ["splent_io/splent_feature_x@v1"]
    assert "spl" not in reader.splent_config


def test_the_release_has_to_be_there_and_be_the_one_named(product, tmp_path):
    with pytest.raises(LineError, match="is wiki_spl@1.2.0"):
        product('line = "wiki_spl@1.3.0"')
    (tmp_path / LINE_FILE).unlink()
    with pytest.raises(LineError, match="is missing"):
        product('line = "wiki_spl@1.2.0"', release=None)


def test_a_misspelt_feature_is_said():
    release = {"line": {"name": "wiki_spl"}, "features": {"search": {}}}
    with pytest.raises(LineError, match="no feature serch. Did you mean search"):
        selection(release, ["serch"])


AUTH, ENGINE, SEARCH = (
    "splent_io/splent_feature_auth@v1.0.0",
    "splent_io/splent_feature_engine@v2.0.0",
    "splent_io/splent_feature_search@v3.0.0",
)


@pytest.fixture
def edited(tmp_path):
    """What a product writes after a command leaves it with some features."""
    (tmp_path / LINE_FILE).write_text(RELEASE)

    def edit(splent, features=None):
        written = tomllib.loads('[tool.splent]\nline = "wiki_spl@1.2.0"\n' + splent)
        data = expand(written, str(tmp_path))
        if features is not None:
            data["tool"]["splent"]["features"] = features
        found = collapse(data, written, str(tmp_path))["tool"]["splent"]
        assert found.pop("line") == "wiki_spl@1.2.0"
        return found

    return edit


@pytest.mark.parametrize(
    "splent",
    [
        "",
        'select = ["search"]',
        'select = ["search", "engine"]',
        'features = ["splent_io/splent_feature_auth"]',
        'select = ["search"]\nfeatures = ["splent_io/splent_feature_search"]',
        'features = ["acme/splent_feature_own@v1.0.0"]',
        'select = ["engine"]\nfeatures_dev = ["splent_io/splent_feature_engine@v2.0.0"]',
        'spl = "wiki_spl"\n[tool.splent.runtime]\ngunicorn = ">=23,<24"',
    ],
)
def test_reading_and_writing_back_changes_nothing(edited, splent):
    wanted = tomllib.loads("[tool.splent]\n" + splent)["tool"]["splent"]
    assert edited(splent) == wanted


def test_adding_a_feature_of_the_line_is_a_choice(edited):
    assert edited("", [AUTH, ENGINE, SEARCH]) == {"select": ["search"]}
    assert edited("", [AUTH, ENGINE]) == {"select": ["engine"]}


def test_working_on_a_feature_and_going_back(edited):
    working = "splent_io/splent_feature_auth"
    assert edited("", [working]) == {"features": [working]}
    assert edited(f'features = ["{working}"]', [AUTH]) == {"features": []}


def test_taking_a_feature_out(edited):
    assert edited('select = ["search"]', [AUTH]) == {"select": []}
    with pytest.raises(LineError, match="engine cannot be taken out, search brings"):
        edited('select = ["search"]', [AUTH, SEARCH])
    with pytest.raises(LineError, match="auth cannot be taken out, every product"):
        edited("", [])


def test_a_feature_only_for_development_goes_in_its_list(tmp_path):
    (tmp_path / LINE_FILE).write_text(
        RELEASE.replace('version = "v3.0.0"', 'version = "v3.0.0"\nenv = "dev"')
    )
    written = {"tool": {"splent": {"line": "wiki_spl@1.2.0", "select": ["search"]}}}
    data = expand(written, str(tmp_path))
    assert data["tool"]["splent"]["features"] == [AUTH, ENGINE]
    assert data["tool"]["splent"]["features_dev"] == [SEARCH]
    assert "features_prod" not in data["tool"]["splent"]
    assert collapse(data, written, str(tmp_path)) == written
