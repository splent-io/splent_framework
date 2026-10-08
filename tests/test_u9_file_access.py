"""
send_protected_file in X-Accel mode must write a Content-Disposition that a
WSGI server can encode (latin-1), like send_file does (P16-14).
"""

import pytest
from flask import Flask

from splent_framework.services.file_access import send_protected_file


@pytest.fixture
def stored(tmp_path):
    base = tmp_path / "protected"
    base.mkdir()
    f = base / "doc.pdf"
    f.write_bytes(b"%PDF-1.4")
    return str(base), str(f)


def _accel_response(stored, download_name):
    base, path = stored
    app = Flask(__name__)
    app.config["PROTECTED_FILES_ACCEL_PREFIX"] = "/_protected"
    with app.test_request_context("/"):
        return send_protected_file(
            path, base, "application/pdf", download_name=download_name
        )


def test_accel_content_disposition_is_latin1_safe(stored):
    response = _accel_response(stored, "Résumé 简历.pdf")
    header = response.headers["Content-Disposition"]
    header.encode("latin-1")
    assert header.startswith("inline; ")
    assert "filename*=UTF-8''R%C3%A9sum%C3%A9%20%E7%AE%80%E5%8E%86.pdf" in header
    assert 'filename="Resume .pdf"' in header


def test_accel_content_disposition_ascii_name_unchanged(stored):
    response = _accel_response(stored, "report.pdf")
    assert response.headers["Content-Disposition"] == "inline; filename=report.pdf"


def test_accel_content_disposition_without_name(stored):
    response = _accel_response(stored, "")
    assert response.headers["Content-Disposition"] == "inline"
