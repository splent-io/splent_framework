"""Where each feature keeps its files: a folder of its own under the
product's storage, one volume in production.

    storage/
    ├── media/
    │   ├── public/     served at /files/media/...
    │   └── private/    never served; the feature sends a file after its check
    ├── hubfile/
    │   ├── private/
    │   ├── state/      what the feature keeps for itself (a lock, a cursor)
    │   └── tmp/        scratch, swept
    └── ...

A feature asks for its own with ``feature_storage(__name__)``, which names
it from its module (``splent_io.splent_feature_media.services`` is
``media``)::

    files = feature_storage(__name__)
    path = files.path("photos", name)                 # private
    url = files.url("logo.png")                       # public, an address
    with files.temp() as folder: ...                  # scratch, removed after
    with files.lock("reindex"): ...                   # one process at a time

The root is SPLENT_STORAGE_DIR (the production compose mounts one volume
there), else the app's instance folder's ``storage``. Nothing is created
until a writer asks (``ensure``), so an unmounted volume never looks like an
empty folder.

Before this, a product had two shared drawers, ``static/uploads`` and
``protected_uploads``, where each feature built its own path. A feature
says where its files were with ``register_storage_move``, and
``flask storage migrate`` (``splent storage:migrate``, which a product runs at start) moves them once into its folder.
"""

from __future__ import annotations

import fcntl
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass

from flask import Blueprint, abort, current_app, has_app_context

from splent_framework.services.file_access import send_public_file

PUBLIC = "public"
PRIVATE = "private"
STATE = "state"
TMP = "tmp"

_FEATURE = re.compile(r"splent_feature_([a-z0-9_]+)")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_]*$")

BLUEPRINT = "splent_files"


def storage_root(app=None) -> str:
    """The product's storage: SPLENT_STORAGE_DIR, else <instance>/storage."""
    app = app or (current_app if has_app_context() else None)
    configured = (app.config.get("SPLENT_STORAGE_DIR") if app else None) or os.getenv(
        "SPLENT_STORAGE_DIR"
    )
    if configured:
        return configured
    if app is None:
        raise RuntimeError(
            "SPLENT_STORAGE_DIR is not set and there is no app to take the "
            "instance folder from."
        )
    return os.path.join(app.instance_path, "storage")


def feature_name(name_or_module: str) -> str:
    """``media`` for ``media``, ``splent_feature_media`` or any module of
    it."""
    found = _FEATURE.search(name_or_module)
    name = found.group(1) if found else name_or_module
    if not _NAME.match(name):
        raise ValueError(f"Not a feature's name: {name_or_module!r}.")
    return name


def _inside(base: str, *parts) -> str:
    """``parts`` joined under ``base``, refusing a path that leaves it."""
    base = os.path.abspath(base)
    path = os.path.abspath(os.path.join(base, *[str(p) for p in parts]))
    if path != base and not path.startswith(base + os.sep):
        raise ValueError("A path outside the feature's storage.")
    return path


@dataclass(frozen=True)
class FeatureStorage:
    feature: str

    @property
    def root(self) -> str:
        return os.path.join(storage_root(), self.feature)

    def folder(self, kind: str = PRIVATE) -> str:
        return os.path.join(self.root, kind)

    @property
    def public_dir(self) -> str:
        return self.folder(PUBLIC)

    @property
    def private_dir(self) -> str:
        return self.folder(PRIVATE)

    @property
    def state_dir(self) -> str:
        return self.folder(STATE)

    def path(self, *parts, public: bool = False) -> str:
        """A path in the feature's private (or public) folder."""
        return _inside(self.folder(PUBLIC if public else PRIVATE), *parts)

    def ensure(self, *parts, public: bool = False) -> str:
        """The folder ``parts`` names, created if it is not there."""
        folder = self.path(*parts, public=public)
        os.makedirs(folder, exist_ok=True)
        return folder

    def url(self, *parts) -> str:
        """The address of a public file."""
        from flask import url_for

        from flask import has_request_context

        relative = "/".join(str(p).strip("/") for p in parts if str(p).strip("/"))
        _inside(self.public_dir, relative)
        if not has_request_context():
            # A command or a task: the path the rule answers, from the root.
            return f"/files/{self.feature}/{relative}"
        return url_for(f"{BLUEPRINT}.serve", feature=self.feature, filename=relative)

    @contextmanager
    def temp(self, prefix: str = ""):
        """A scratch folder of the feature's, removed when the block ends,
        whatever happens in it. On the same volume as its files, so moving
        a file out of it into them is a rename."""
        base = self.folder(TMP)
        os.makedirs(base, exist_ok=True)
        folder = tempfile.mkdtemp(prefix=f"{int(time.time())}-{prefix}", dir=base)
        try:
            yield folder
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def sweep_temporaries(self, older_than: float) -> int:
        """Remove the scratch folders older than ``older_than`` seconds, the
        ones a process that died left behind. Answers how many went."""
        base = self.folder(TMP)
        if not os.path.isdir(base):
            return 0
        swept = 0
        cutoff = time.time() - older_than
        for entry in os.scandir(base):
            if entry.stat().st_mtime < cutoff:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
                swept += 1
        return swept

    @contextmanager
    def lock(self, name: str, blocking: bool = True):
        """Hold the lock ``name`` while the block runs, across the workers
        and containers that share the storage. Without ``blocking``, raises
        BlockingIOError when another holds it."""
        if not _NAME.match(name):
            raise ValueError(f"Not a lock's name: {name!r}.")
        os.makedirs(self.state_dir, exist_ok=True)
        with open(os.path.join(self.state_dir, f"{name}.lock"), "w") as handle:
            flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
            fcntl.flock(handle, flags)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def feature_storage(name_or_module: str) -> FeatureStorage:
    """The storage of the feature ``name_or_module`` names (pass __name__)."""
    return FeatureStorage(feature_name(name_or_module))


# ── The public files ────────────────────────────────────────────────────


def _serve(feature, filename):
    """A public file of a feature, with what its type may do in a browser
    (send_public_file). A front that served the folder itself would have to
    send the same headers."""
    try:
        storage = feature_storage(feature)
        folder = storage.public_dir
        _inside(folder, filename)
    except ValueError:
        abort(404)
    return send_public_file(folder, filename)


# ── Where the files were ────────────────────────────────────────────────

_moves: list[dict] = []


def register_storage_move(
    feature: str, source, *, public: bool = False, into: str = "", only=None
):
    """Say where a feature's files were before this storage: ``source`` is
    a path, or ``(app) -> path``, whose contents go to the feature's public
    or private folder (``into`` a subfolder of it). ``only(name)`` picks the
    entries of the source that are the feature's, where several shared it.
    From init_feature; ``migrate_storage`` does the moving."""
    _moves.append(
        {
            "feature": feature_name(feature),
            "source": source,
            "public": public,
            "into": into,
            "only": only,
        }
    )


def registered_moves() -> list[dict]:
    return list(_moves)


def clear_storage_moves() -> None:
    _moves.clear()


class StorageNotKept(RuntimeError):
    """Moving the files would take them out of a volume and leave them on
    the container's own disk, which goes with the container."""


def _mount_of(path) -> str:
    """The mount point ``path`` is on, or will be once it is created."""
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def _root_is_thrown_away() -> bool:
    """Whether / is a container's own disk, an overlay on its image."""
    try:
        with open("/proc/self/mounts", encoding="utf-8") as mounts:
            fields = [line.split() for line in mounts]
    except OSError:
        return False
    return any(f[1] == "/" and f[2] == "overlay" for f in fields if len(f) > 2)


def _refuse_to_lose(source, target) -> None:
    """Raise StorageNotKept when ``source`` is on a volume and ``target``
    is not."""
    root = os.path.abspath(os.sep)
    if _mount_of(source) == root or _mount_of(target) != root:
        return
    if _root_is_thrown_away():
        raise StorageNotKept(
            f"The files in {source} are on a volume, and the storage, "
            f"{storage_root()}, is not. Moved there, they would be lost with "
            "this container. Nothing was moved. Mount a volume at "
            f"{storage_root()} and start again."
        )


def _what_moves(move) -> tuple:
    """Where a registered move takes from, where to, and which entries."""
    source = move["source"]
    if callable(source):
        source = source(current_app._get_current_object())
    storage = FeatureStorage(move["feature"])
    if move["into"]:
        target = storage.path(move["into"], public=move["public"])
    else:
        target = storage.public_dir if move["public"] else storage.private_dir
    entries = []
    if (
        source
        and os.path.isdir(source)
        and os.path.abspath(source) != os.path.abspath(target)
    ):
        only = move["only"]
        entries = [e for e in os.listdir(source) if not only or only(e)]
    return source, target, entries, move


def migrate_storage(app, dry_run: bool = False) -> list[dict]:
    """Move every registered source's entries into their feature's folder,
    once: what is moved is gone from the source, so a second run finds
    nothing to do. An entry already in the target is left where it was and
    reported, never overwritten. Answers a report per move.

    Raises StorageNotKept, before anything moves, when files would go from a
    volume to the container's own disk."""
    reports = []
    with app.app_context():
        for source, target, entries, _move in map(_what_moves, _moves):
            if entries:
                _refuse_to_lose(source, target)
        # Listed again, one at a time: two moves may share a source.
        for source, target, entries, move in map(_what_moves, _moves):
            report = {
                "feature": move["feature"],
                "source": source,
                "target": target,
                "moved": 0,
                "kept": [],
            }
            reports.append(report)
            if entries and not dry_run:
                os.makedirs(target, exist_ok=True)
            for entry in entries:
                destination = os.path.join(target, entry)
                if os.path.exists(destination):
                    report["kept"].append(entry)
                    continue
                if not dry_run:
                    shutil.move(os.path.join(source, entry), destination)
                report["moved"] += 1
    return reports


def init_app(app) -> None:
    """The route of the public files and the ``flask storage`` commands."""
    import click

    if BLUEPRINT not in app.blueprints:
        blueprint = Blueprint(BLUEPRINT, __name__)
        blueprint.add_url_rule(
            "/files/<feature>/<path:filename>", "serve", _serve, methods=["GET"]
        )
        app.register_blueprint(blueprint)

    if "storage" not in app.cli.commands:
        group = click.Group("storage", help="The features' storage.")

        @group.command("migrate")
        @click.option(
            "--dry-run", is_flag=True, help="Say what would move, move nothing."
        )
        def migrate(dry_run):
            """Move the files of before into each feature's folder, once."""
            for report in migrate_storage(app, dry_run=dry_run):
                if report["moved"] or report["kept"]:
                    click.echo(
                        f"  {report['feature']:16} {report['moved']} moved from "
                        f"{report['source']}"
                        + (
                            f", {len(report['kept'])} already there"
                            if report["kept"]
                            else ""
                        )
                    )
            click.echo("Storage in step.")

        @group.command("where")
        def where():
            """Where the storage is, and each feature's folder in it."""
            root = storage_root(app)
            click.echo(root)
            if os.path.isdir(root):
                for name in sorted(os.listdir(root)):
                    click.echo(f"  {name}")

        app.cli.add_command(group)
