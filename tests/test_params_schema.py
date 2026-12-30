"""[tool.splent.config_schema], read without an app (01 §5.2 P1, P5, P6, P10).

A feature listed its settings in [tool.splent.config] with nothing to say
what a value may be, so a typo in a product reached the feature, which
kept its default without a word. The schema declares each key's type and
limits once, and the framework and the CLI check the values against it.
"""

import pytest

from splent_framework.params.schema import (
    MISSING,
    ParamError,
    breaking_changes,
    env_text,
    parse_schema,
    parse_size,
    read_pyproject,
)


def one(entry, config=None, key="KEY"):
    declared = parse_schema("splent_feature_demo", {key: entry}, config or {})
    assert declared.errors == []
    return declared.params[key]


def error_of(entry, config=None, key="KEY"):
    declared = parse_schema("splent_feature_demo", {key: entry}, config or {})
    assert key not in declared.params
    (error,) = declared.errors
    return error


class TestDeclaration:
    def test_a_feature_without_the_table_declares_nothing(self):
        declared = read_pyproject("splent_feature_demo", {"tool": {"splent": {}}})
        assert not declared.declared
        assert declared.params == {}
        assert declared.errors == []

    def test_the_default_comes_from_the_config_table(self):
        param = one({"type": "int"}, {"KEY": 8})
        assert param.default == 8

    def test_a_default_of_its_own_wins_over_the_config_table(self):
        assert one({"type": "int", "default": 9}, {"KEY": 8}).default == 9

    def test_no_default_anywhere(self):
        assert one({"type": "str"}).default is MISSING

    def test_the_set_placeholder_means_no_default(self):
        param = one({"type": "str", "required": True}, {"KEY": "<SET>"})
        assert param.required
        assert param.default is MISSING

    def test_bind_defaults_to_derivation_and_to_deploy_for_a_secret(self):
        assert one({"type": "bool"}).bind == "derivation"
        assert one({"type": "secret"}).bind == "deploy"

    @pytest.mark.parametrize(
        "entry, words",
        [
            ({"type": "lst"}, "type is 'lst'"),
            ({}, "type is missing"),
            ({"type": "int", "colour": 1}, "unknown field colour"),
            ({"type": "enum"}, "needs its choices"),
            ({"type": "int", "choices": ["a"]}, "choices applies to an enum or a list"),
            ({"type": "str", "min": 1}, "min applies to"),
            ({"type": "int", "min": 5, "max": 1}, "min is greater than max"),
            ({"type": "int", "pattern": "x"}, "pattern applies to"),
            ({"type": "str", "pattern": "("}, "does not compile"),
            ({"type": "int", "bind": "later"}, "bind is 'later'"),
            ({"type": "secret", "bind": "runtime"}, "cannot be bound at runtime"),
            ({"type": "float", "uvl": True}, "uvl applies to"),
            ({"type": "str", "uvl": True}, "uvl applies to"),
            (
                {"type": "int", "front": "request_size"},
                "front is 'request_size'; it applies to",
            ),
            ({"type": "size", "front": "long_request"}, "it applies to a size"),
            ({"type": "int", "items": "int"}, "items applies to"),
            ({"type": "int", "required": "yes"}, "required must be true or false"),
            ("int", "must be a table"),
        ],
    )
    def test_a_declaration_that_cannot_be_used(self, entry, words):
        assert words in error_of(entry)

    def test_a_key_in_small_letters(self):
        assert "capitals" in error_of({"type": "int"}, key="key")

    def test_a_default_of_the_wrong_type(self):
        error = error_of({"type": "int"}, {"KEY": "eight"})
        assert "[tool.splent.config]" in error
        assert "expected a whole number, got 'eight'" in error

    def test_a_required_key_with_a_default(self):
        assert "no default" in error_of({"type": "int", "required": True}, {"KEY": 3})

    def test_a_secret_with_a_default_in_a_committed_file(self):
        assert "committed file" in error_of({"type": "secret"}, {"KEY": "hunter2"})

    def test_a_secret_may_declare_an_empty_value(self):
        assert one({"type": "secret"}, {"KEY": ""}).default == ""

    def test_one_bad_key_leaves_the_others(self):
        declared = parse_schema(
            "splent_feature_demo",
            {"GOOD": {"type": "bool"}, "BAD": {"type": "nope"}},
            {"GOOD": True},
        )
        assert list(declared.params) == ["GOOD"]
        assert declared.errors[0].startswith("BAD:")


class TestValues:
    @pytest.mark.parametrize(
        "raw, value",
        [(True, True), ("true", True), ("Yes", True), ("0", False), (False, False)],
    )
    def test_bool(self, raw, value):
        assert one({"type": "bool"}).convert(raw) is value

    @pytest.mark.parametrize("raw", ["maybe", 1, ""])
    def test_not_a_bool(self, raw):
        with pytest.raises(ParamError, match="expected true or false"):
            one({"type": "bool"}).convert(raw)

    def test_int_from_toml_and_from_the_environment(self):
        param = one({"type": "int", "min": 8, "max": 128})
        assert param.convert(8) == 8
        assert param.convert(" 12 ") == 12

    def test_an_int_out_of_range(self):
        with pytest.raises(ParamError, match="from 8 to 128, got 6"):
            one({"type": "int", "min": 8, "max": 128}).convert(6)

    def test_a_bool_is_not_an_int(self):
        with pytest.raises(ParamError):
            one({"type": "int"}).convert(True)

    def test_float(self):
        assert one({"type": "float", "min": 0}).convert("0.5") == 0.5

    def test_enum(self):
        param = one({"type": "enum", "choices": ["none", "email_readonly"]})
        assert param.convert("none") == "none"
        with pytest.raises(ParamError, match="one of none, email_readonly"):
            param.convert("email")

    def test_a_string_is_a_string(self):
        with pytest.raises(ParamError, match="expected a string, got 5"):
            one({"type": "str"}).convert(5)

    def test_a_pattern(self):
        param = one({"type": "str", "pattern": r"[A-Z]{2}-\d+"})
        assert param.convert("CC-4") == "CC-4"
        with pytest.raises(ParamError, match="matching"):
            param.convert("cc-4")

    def test_an_empty_string_is_not_held_to_the_pattern(self):
        assert one({"type": "str", "pattern": "x+"}).convert("") == ""

    @pytest.mark.parametrize("raw", ["https://orcid.org", "http://x.test/a", "/api"])
    def test_url(self, raw):
        assert one({"type": "url"}).convert(raw) == raw

    @pytest.mark.parametrize("raw", ["orcid.org", "ftp://x", "//x", "https://"])
    def test_not_a_url(self, raw):
        with pytest.raises(ParamError):
            one({"type": "url"}).convert(raw)

    def test_endpoint_and_template(self):
        assert one({"type": "endpoint"}).convert("auth.login") == "auth.login"
        with pytest.raises(ParamError, match="blueprint.view"):
            one({"type": "endpoint"}).convert("/login")
        assert one({"type": "template"}).convert("base_template.html")
        with pytest.raises(ParamError):
            one({"type": "template"}).convert("../secrets.html")

    def test_size(self):
        param = one({"type": "size", "max": "1G"})
        assert param.convert("20M") == 20 * 1024**2
        assert param.convert(524288) == 524288
        assert param.convert("0") is None
        with pytest.raises(ParamError, match="at most 1G, got '2G'"):
            param.convert("2G")
        with pytest.raises(ParamError, match=r"a size \(100M"):
            param.convert("20Q")

    def test_a_secret_is_not_repeated_in_the_message(self):
        with pytest.raises(ParamError) as raised:
            one({"type": "secret", "pattern": "[a-f0-9]{32}"}).convert("hunter2")
        assert "hunter2" not in str(raised.value)

    def test_parse_size_matches_the_framework(self):
        from splent_framework.configuration import default_config

        for raw in ("16M", "16 MB", 1024, "unlimited", "0"):
            assert parse_size(raw) == default_config.parse_size(raw)


class TestStructured:
    def test_a_list_from_toml(self):
        param = one({"type": "list", "choices": ["signup", "login"]})
        assert param.convert(["signup"]) == ["signup"]

    def test_a_list_from_the_environment(self):
        param = one({"type": "list"})
        assert param.convert("a, b,,c") == ["a", "b", "c"]
        assert param.convert('["x,y", "z"]') == ["x,y", "z"]
        assert param.convert("") == []

    def test_an_item_out_of_the_choices(self):
        param = one({"type": "list", "choices": ["signup", "login"]})
        with pytest.raises(ParamError, match="got 'contact'"):
            param.convert(["signup", "contact"])

    def test_typed_items(self):
        assert one({"type": "list", "items": "int"}).convert("1,2") == [1, 2]

    def test_a_list_is_not_a_table(self):
        with pytest.raises(ParamError):
            one({"type": "list"}).convert({"a": 1})

    def test_a_map(self):
        param = one({"type": "map", "items": "int"})
        assert param.convert({"a": 1}) == {"a": 1}
        assert param.convert('{"a": 2}') == {"a": 2}
        with pytest.raises(ParamError, match="not a JSON object"):
            param.convert("a=1")

    def test_what_the_environment_carries(self):
        listed = one({"type": "list"})
        assert env_text(listed, ["signup", "login"]) == "signup,login"
        # An item with a comma would come back as two, so it goes as JSON.
        assert env_text(listed, ["a,b", "c"]) == '["a,b", "c"]'
        assert listed.convert(env_text(listed, ["a,b", "c"])) == ["a,b", "c"]
        mapped = one({"type": "map"})
        assert mapped.convert(env_text(mapped, {"k": "v"})) == {"k": "v"}
        assert env_text(one({"type": "bool"}), True) == "true"
        assert env_text(one({"type": "size"}), "20M") == "20M"

    def test_what_the_environment_cannot_be_given(self):
        with pytest.raises(ParamError):
            env_text(one({"type": "int"}), "eight")


class TestSnapshot:
    def test_the_declaration_as_json_with_its_default(self):
        param = one({"type": "size", "bind": "deploy"}, {"KEY": "100M"})
        assert param.as_dict() == {
            "type": "size",
            "bind": "deploy",
            "default": 100 * 1024**2,
        }

    def test_read_back_it_is_the_same_parameter(self):
        param = one(
            {"type": "list", "choices": ["a", "b"], "uvl": True}, {"KEY": ["a"]}
        )
        again = parse_schema("splent_feature_demo", {"KEY": param.as_dict()}).params
        assert again["KEY"] == param

    def test_a_list_without_choices_may_select_its_node(self):
        """hubfile's HUBFILE_FILE_EXTENSIONS: the line's generic_files node
        stands for it, selected when the list is not empty."""
        param = one({"type": "list", "uvl": True}, {"KEY": ["*"]})
        assert param.uvl is True and param.choices == ()
        again = parse_schema("splent_feature_demo", {"KEY": param.as_dict()}).params
        assert again["KEY"] == param

    @pytest.mark.parametrize("kind, value", [("int", 3), ("size", "20M")])
    def test_a_number_can_be_in_the_model(self, kind, value):
        assert one({"type": kind, "uvl": True}, {"KEY": value}).uvl is True

    def test_a_secret_goes_without_its_default(self):
        assert "default" not in one({"type": "secret"}, {"KEY": ""}).as_dict()


class TestBreakingChanges:
    def schema(self, **entries):
        return parse_schema("splent_feature_demo", entries).params

    def test_nothing_changed(self):
        before = self.schema(A={"type": "int", "min": 1})
        assert breaking_changes(before, before) == []

    def test_a_key_added_is_not_breaking(self):
        before = self.schema(A={"type": "int"})
        after = self.schema(A={"type": "int"}, B={"type": "bool"})
        assert breaking_changes(before, after) == []

    def test_what_breaks_a_product(self):
        before = self.schema(
            GONE={"type": "int"},
            TYPE={"type": "int"},
            ENUM={"type": "enum", "choices": ["a", "b"]},
            LOW={"type": "int", "min": 0, "max": 10},
            PAT={"type": "str"},
            REQ={"type": "str"},
            ITEMS={"type": "list"},
        )
        after = self.schema(
            TYPE={"type": "str"},
            ENUM={"type": "enum", "choices": ["a"]},
            LOW={"type": "int", "min": 1, "max": 5},
            PAT={"type": "str", "pattern": "x"},
            REQ={"type": "str", "required": True},
            ITEMS={"type": "list", "choices": ["a"]},
        )
        assert breaking_changes(before, after) == [
            "ENUM no longer accepts b",
            "GONE was removed",
            "ITEMS now accepts only a",
            "LOW raised its min from 0 to 1",
            "LOW lowered its max from 10 to 5",
            "PAT now has to match x",
            "REQ became required",
            "TYPE changed type from int to str",
        ]

    def test_widening_is_not_breaking(self):
        before = self.schema(
            A={"type": "enum", "choices": ["a"]}, B={"type": "size", "max": "1M"}
        )
        after = self.schema(
            A={"type": "enum", "choices": ["a", "b"]}, B={"type": "size", "max": "1G"}
        )
        assert breaking_changes(before, after) == []


def test_a_size_says_that_a_request_has_to_fit_it():
    """nginx reads it from the schema, whatever feature it is of."""
    param = one({"type": "size", "front": "request_size"}, {"KEY": "20M"})

    assert param.front == "request_size"
    assert param.as_dict()["front"] == "request_size"
    again = parse_schema("splent_feature_demo", {"KEY": param.as_dict()}).params["KEY"]
    assert again == param
    assert "front" not in one({"type": "size"}, {"KEY": "20M"}).as_dict()


def test_the_words_of_the_marks_are_the_ones_a_list_takes():
    from splent_framework.front import NEEDS
    from splent_framework.params.schema import FRONT

    assert set(FRONT["list"]) == set(NEEDS)
    param = one({"type": "list", "front": "long_request"}, {"KEY": [r"a/\d+"]})
    assert param.front == "long_request"
