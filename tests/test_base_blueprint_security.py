"""
Tests for BaseBlueprint.send_file — path traversal protection and normal serving.

We create a minimal Flask app, register a BaseBlueprint pointing to a temp
assets directory, and verify:
  - Legitimate files are served with correct MIME types
  - Subfolders outside the whitelist → 404
  - Filenames with path traversal sequences → 403
  - Non-existent files → 404
"""

import os
import pytest
from flask import Flask
from unittest.mock import patch, MagicMock

from splent_framework.blueprints.base_blueprint import BaseBlueprint


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_asset_tree(base: str):
    """Create a small asset tree under base/assets/."""
    for subfolder in ("js", "css", "dist"):
        os.makedirs(os.path.join(base, "assets", subfolder), exist_ok=True)

    with open(os.path.join(base, "assets", "js", "app.js"), "w") as f:
        f.write("console.log('hello');")

    with open(os.path.join(base, "assets", "css", "style.css"), "w") as f:
        f.write("body { margin: 0; }")

    with open(os.path.join(base, "assets", "dist", "bundle.js"), "w") as f:
        f.write("// bundle")

    # A sensitive file outside assets (simulates a config file)
    with open(os.path.join(base, "secret.txt"), "w") as f:
        f.write("super secret")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def feature_dir(tmp_path):
    """Temp directory acting as a feature package root."""
    make_asset_tree(str(tmp_path))
    return tmp_path


@pytest.fixture
def app(feature_dir):
    """Flask test app with a BaseBlueprint wired to the temp feature dir."""
    application = Flask(__name__)
    application.config["TESTING"] = True
    application.config["SECRET_KEY"] = "test"

    # Patch the module resolution inside BaseBlueprint so it uses our temp dir
    fake_module = MagicMock()
    fake_module.__file__ = str(feature_dir / "__init__.py")

    with patch.dict("sys.modules", {"test_feature": fake_module}):
        bp = BaseBlueprint("test_feature", "test_feature")
        application.register_blueprint(bp)

    return application


@pytest.fixture
def client(app):
    return app.test_client()


# ---------------------------------------------------------------------------
# Serving legitimate files
# ---------------------------------------------------------------------------


class TestServeLegitimateFiles:
    def test_serves_js_with_correct_mimetype(self, client):
        resp = client.get("/test_feature/js/app.js")
        assert resp.status_code == 200
        assert "javascript" in resp.content_type

    def test_serves_css_with_correct_mimetype(self, client):
        resp = client.get("/test_feature/css/style.css")
        assert resp.status_code == 200
        assert "css" in resp.content_type

    def test_serves_dist_file(self, client):
        resp = client.get("/test_feature/dist/bundle.js")
        assert resp.status_code == 200

    def test_js_content_is_correct(self, client):
        resp = client.get("/test_feature/js/app.js")
        assert b"console.log" in resp.data


# ---------------------------------------------------------------------------
# Security: path traversal blocked
# ---------------------------------------------------------------------------


class TestPathTraversalBlocked:
    def test_traversal_in_filename_blocked(self, client):
        # Attempt to escape assets/js/ via ../
        resp = client.get("/test_feature/js/../../secret.txt")
        assert resp.status_code in (403, 404)

    def test_double_traversal_blocked(self, client):
        resp = client.get("/test_feature/js/../../../etc/passwd")
        assert resp.status_code in (403, 404)

    def test_encoded_traversal_blocked(self, client):
        resp = client.get("/test_feature/js/%2e%2e%2fsecret.txt")
        assert resp.status_code in (403, 404)

    def test_nested_traversal_blocked(self, client):
        # The route accepts nested paths, so a traversal can start deeper.
        resp = client.get("/test_feature/js/sub/dir/../../../../secret.txt")
        assert resp.status_code in (403, 404)
        assert b"super secret" not in resp.data


# ---------------------------------------------------------------------------
# Security: subfolder whitelist enforced
# ---------------------------------------------------------------------------


class TestSubfolderWhitelist:
    def test_invalid_subfolder_returns_404(self, client):
        resp = client.get("/test_feature/templates/base.html")
        assert resp.status_code == 404

    def test_uploads_subfolder_not_allowed(self, client):
        resp = client.get("/test_feature/uploads/malicious.py")
        assert resp.status_code == 404

    def test_empty_subfolder_not_allowed(self, client):
        resp = client.get("/test_feature//app.js")
        # Flask normalises double slashes, result must not be 200
        assert resp.status_code != 200


# ---------------------------------------------------------------------------
# Non-existent files
# ---------------------------------------------------------------------------


class TestNonExistentFiles:
    def test_missing_file_returns_404(self, client):
        resp = client.get("/test_feature/js/nonexistent.js")
        assert resp.status_code == 404

    def test_missing_css_returns_404(self, client):
        resp = client.get("/test_feature/css/missing.css")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Build-only files stay private
# ---------------------------------------------------------------------------


class TestBuildFilesAreNotServed:
    """What a feature keeps next to its assets only to build them.

    The rehearsal of the marketplace fetched /auth/dist/auth.bundle.js.map
    and /settings/js/webpack.config.js as an anonymous visitor. A source map
    hands out the unminified source and the paths of the machine that built
    it; a bundler config says how the feature is put together. Neither is
    for the browser, so the route answers as if they were not there.
    """

    BUILD_FILES = {
        "dist/bundle.js.map": "{}",
        "css/style.css.map": "{}",
        "js/webpack.config.js": "module.exports = {};",
        "js/webpack.config.cjs": "module.exports = {};",
        "js/rollup.config.mjs": "export default {};",
        "js/vite.config.ts": "export default {};",
        "js/package.json": "{}",
        "js/package-lock.json": "{}",
        "js/tsconfig.json": "{}",
        "js/.eslintrc": "{}",
        "vendor/lib/.env": "SECRET=1",
        "vendor/node_modules/x/index.js": "// dependency",
    }

    @pytest.fixture
    def build_client(self, feature_dir, app):
        for relative, content in self.BUILD_FILES.items():
            path = feature_dir / "assets" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        return app.test_client()

    @pytest.mark.parametrize("relative", sorted(BUILD_FILES))
    def test_a_build_file_is_not_served(self, build_client, relative):
        resp = build_client.get(f"/test_feature/{relative}")
        assert resp.status_code == 404

    def test_the_bundle_next_to_its_map_is_still_served(self, build_client):
        assert build_client.get("/test_feature/dist/bundle.js").status_code == 200

    def test_a_file_whose_name_only_mentions_a_build_tool_is_served(
        self, feature_dir, client
    ):
        (feature_dir / "assets" / "js" / "webpack-runtime-helpers.js").write_text("1")
        (feature_dir / "assets" / "css" / "sitemap.css").write_text("a{}")
        assert (
            client.get("/test_feature/js/webpack-runtime-helpers.js").status_code == 200
        )
        assert client.get("/test_feature/css/sitemap.css").status_code == 200
