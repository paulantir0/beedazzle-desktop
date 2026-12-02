import hashlib
import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path

from platformdirs import user_data_path

from . import shortcuts
from .analysis import Artifact
from .catalog import demo

MAX_SIZE = 128 * 1024 * 1024
COLUMNS = "id, name, format, size, parent, added"


class Library:
    """Immutable, content-addressed snapshots shared by the desktop and stdio processes."""

    def __init__(self, directory=None):
        self.path = Path(
            directory
            or os.environ.get("BEEDAZZLE_LIBRARY")
            or user_data_path("BeeDazzle Desktop", appauthor=False)
        )
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL, size INTEGER NOT NULL,
                parent TEXT, added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, runnable INTEGER NOT NULL,
                data BLOB NOT NULL)""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path / "library.sqlite3", timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add(self, name, data, parent=None, runnable=False):
        if len(data) > MAX_SIZE:
            raise ValueError("Files can be up to 128 MiB.")
        if len(name) > 255 or not name:
            raise ValueError("Invalid artifact name.")
        kind = Artifact(data).format
        digest = hashlib.sha256(data).hexdigest()
        with self.connect() as db:
            db.execute(
                """INSERT INTO artifacts(id,name,format,size,parent,runnable,data)
                       VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
                (digest, name, kind, len(data), parent, int(runnable), data),
            )
            return dict(db.execute(f"SELECT {COLUMNS} FROM artifacts WHERE id=?", (digest,)).fetchone())

    def import_file(self, path):
        path = Path(path)
        if not path.is_file():
            raise ValueError("Select a regular file.")
        with path.open("rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SIZE:
                raise ValueError("Select a regular file up to 128 MiB.")
            data = source.read(MAX_SIZE + 1)
        return self.add(path.name, data, runnable=bool(info.st_mode & 0o111))

    def add_demo(self):
        return self.add("field-notes.mo", demo())

    def list(self, offset=0, limit=100):
        if offset < 0 or not 1 <= limit <= 250:
            raise ValueError("Use a nonnegative offset and a limit of 1–250.")
        with self.connect() as db:
            rows = db.execute(
                f"SELECT {COLUMNS} FROM artifacts ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit + 1, offset)
            ).fetchall()
        return {
            "items": [dict(row) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None,
        }

    def get(self, artifact_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
            if row is None:
                raise ValueError("Unknown snapshot. Open the file in BeeDazzle Desktop first.")
            return dict(row)

    def artifact(self, artifact_id):
        return Artifact(self.get(artifact_id)["data"])

    def change(self, artifact_id, resource_id, value, *, save, binding=False):
        source = self.get(artifact_id)
        image = Artifact(source["data"])
        if binding:
            entry = next((r for r in image.bindings() if r["id"] == resource_id), None)
            if entry is None:
                raise ValueError("No such keyboard binding in this snapshot.")
            proposed = shortcuts.remap(image.native, resource_id, value)
            old = entry["value"]
            value = shortcuts.chord(*shortcuts.parse_chord(value))
        else:
            proposed = image.edit(resource_id, value)
            old = next(r["value"] for r in image.resources() if r["id"] == resource_id)
        result = {
            "source": artifact_id,
            "resource_id": resource_id,
            "before": old,
            "after": value,
            "sha256": hashlib.sha256(proposed).hexdigest(),
            "size_delta": len(proposed) - source["size"],
        }
        if binding:
            result.update(
                command_id=entry["command_id"], menu_paths=entry["menu_paths"], table=entry["table"]
            )
        if image.native and image.native.detail.get("certificate_table"):
            result["signature_notice"] = "Editing this image invalidates its existing Authenticode signature."
        if save:
            path = Path(source["name"])
            name = path.name if path.stem.endswith(".edited") else f"{path.stem}.edited{path.suffix}"
            result["artifact"] = self.add(name, proposed, artifact_id, source["runnable"])
        return result

    def export(self, artifact_id, destination):
        record = self.get(artifact_id)
        path = Path(destination)
        with path.open("xb") as output:
            try:
                output.write(record["data"])
                output.flush()
                if os.name == "posix" and record["runnable"]:
                    os.fchmod(output.fileno(), os.fstat(output.fileno()).st_mode | stat.S_IXUSR)
            except BaseException:
                output.close()
                path.unlink(missing_ok=True)
                raise
