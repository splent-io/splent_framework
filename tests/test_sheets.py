"""A sheet goes out and comes back the same."""

import pytest
from flask import Flask
from flask_babel import Babel
from splent_framework.sheets import MAX_BYTES, SheetError, as_sheet, read_sheet

ROWS = [["ñ", "=1+1", "- one\n- two"], ["", "it's", "'quoted'"]]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_there_and_back(encoding):
    text = as_sheet(["a", "b", "c"], ROWS).lstrip("\ufeff")
    assert read_sheet(text.encode(encoding), most=2) == [["a", "b", "c"], *ROWS]


@pytest.mark.parametrize("mark", [";", ",", "\t"])
def test_whatever_parts_the_cells(mark):
    data = f"a{mark}b\n1{mark}2\n".encode()
    assert read_sheet(data, most=1) == [["a", "b"], ["1", "2"]]


@pytest.mark.parametrize(
    "data",
    [b"PK\0", b"a\n1\n2\n", b"a" * (MAX_BYTES + 1)],
    ids=["no text", "too many", "too big"],
)
def test_what_cannot_be_read(data):
    app = Flask(__name__)
    Babel(app)
    with app.app_context(), pytest.raises(SheetError):
        read_sheet(data, most=1)
