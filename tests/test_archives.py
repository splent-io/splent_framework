"""Several files in one download, and what each thing gives to it."""

import io
import zipfile

import pytest
from flask import Flask

from splent_framework.archives import safe_name, send_archive, write_archive
from splent_framework.targets import clear_contents, contents_of, register_content


def _open(entries):
    file = io.BytesIO()
    write_archive(file, entries)
    return zipfile.ZipFile(file)


def test_what_goes_in(tmp_path):
    report = tmp_path / "abc"
    report.write_bytes(b"pdf")
    archive = _open(
        [
            ("One/report.pdf", report),
            ("One/REPORT.pdf", b"another"),
            ("One/notes.md", "Año"),
            ("Two/gone.txt", tmp_path / "gone"),
        ]
    )
    assert archive.testzip() is None
    assert archive.namelist() == [
        "One/report.pdf",
        "One/REPORT (2).pdf",
        "One/notes.md",
        "MISSING.txt",
    ]
    assert archive.read("One/notes.md").decode() == "Año"
    assert archive.read("MISSING.txt") == b"Two/gone.txt\n"
    assert archive.getinfo("One/report.pdf").compress_type == zipfile.ZIP_STORED


@pytest.mark.parametrize(
    "name, safe",
    [
        ("Acta: 3/4?", "Acta_ 3_4_"),
        ("..", "_"),
        ("CON.txt", "_CON.txt"),
        ("a" * 300 + ".pdf", "a" * 96 + ".pdf"),
        ("dots. ", "dots"),
        ("a\nb", "a_b"),
    ],
)
def test_names_any_system_takes(name, safe):
    assert safe_name(name) == safe


def test_no_name_gets_out_of_its_folder():
    names = _open([("../../etc/passwd", b"x"), ("/abs/file", b"x")]).namelist()
    assert names == ["_/_/etc/passwd", "abs/file"]


def test_the_answer():
    app = Flask(__name__)
    with app.test_request_context():
        answer = send_archive("mine.zip", [("a.txt", "a")])
        answer.direct_passthrough = False
        assert zipfile.ZipFile(io.BytesIO(answer.data)).read("a.txt") == b"a"
        assert "mine.zip" in answer.headers["Content-Disposition"]
        assert "no-store" in answer.headers["Cache-Control"]


def test_what_a_thing_holds():
    clear_contents()
    register_content(lambda item: [("a.txt", b"a")] if item == "essay" else None)
    register_content(lambda item: iter([("b.txt", "b")]))
    assert contents_of("essay") == [("a.txt", b"a"), ("b.txt", "b")]
    assert contents_of("talk") == [("b.txt", "b")]
    clear_contents()
    assert contents_of("essay") == []
