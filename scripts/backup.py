"""Save or bring back everything the app knows: PDFs, search index, chats, accounts.

Close the app first, then:
    .\\.venv\\Scripts\\python.exe -m scripts.backup save [folder]
    .\\.venv\\Scripts\\python.exe -m scripts.backup restore <file.zip>

Backups go to C:\\verity-backups unless a folder is given. Restoring never deletes:
the data in use is moved to a dated folder beside it. A backup holds your PDFs and
questions unencrypted, so keep it somewhere private.
"""

import hashlib
import json
import shutil
import sqlite3
import sys
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import portalocker

from src.config import Settings, get_settings

FOLDER = Path("C:/verity-backups")
_DATABASES = ("jobs.db", "history.db", "verity.db", "accounts.db")
_FOLDERS = ("uploads", "processed", "qdrant", "models")
_MANIFEST = "manifest.json"


class BackupError(RuntimeError):
    """Nothing was changed; the message says what to do."""


def _check_closed(settings: Settings) -> None:
    """The running app holds a lock on its search index."""
    lock = settings.qdrant_path / ".lock"
    if not lock.exists():
        return
    try:
        with lock.open("r+") as handle:
            portalocker.lock(handle, portalocker.LOCK_EX | portalocker.LOCK_NB)
            portalocker.unlock(handle)
    except (portalocker.LockException, OSError) as error:
        raise BackupError("Close the app first, then run this again.") from error


def _digest(handle) -> str:
    return hashlib.file_digest(handle, "sha256").hexdigest()


def save(settings: Settings, folder: Path = FOLDER) -> Path:
    _check_closed(settings)
    data = settings.data_dir
    if not (data / "jobs.db").is_file():
        raise BackupError(f"There is nothing to back up in {data}.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"verity-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    partial = target.with_suffix(".part")
    checks: dict[str, str] = {}

    def add(archive: zipfile.ZipFile, path: Path, name: str) -> None:
        with path.open("rb") as handle:
            checks[name] = _digest(handle)
        archive.write(path, name)

    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for name in _DATABASES:
                if (data / name).is_file():
                    copy = folder / f".{target.stem}-{name}"
                    try:  # SQLite's own copy includes anything still in its journal
                        with closing(sqlite3.connect(data / name)) as source, \
                                closing(sqlite3.connect(copy)) as out:
                            source.backup(out)
                        add(archive, copy, name)
                    finally:
                        copy.unlink(missing_ok=True)
            for name in _FOLDERS:
                for path in sorted((data / name).rglob("*")):
                    if path.is_file() and path.name != ".lock":
                        add(archive, path, path.relative_to(data).as_posix())
            # PDFs used from elsewhere, such as the project's samples, go along as uploads.
            with closing(sqlite3.connect(data / "jobs.db")) as db:
                jobs = db.execute("SELECT document_id, path FROM jobs").fetchall()
            for document_id, path in jobs:
                name = f"uploads/{document_id}.pdf"
                if name not in checks and Path(path).is_file():
                    add(archive, Path(path), name)
            archive.writestr(_MANIFEST, json.dumps({"version": 1, "files": checks}, indent=1))
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def _verified(archive: zipfile.ZipFile, room: Path) -> None:
    """Every file is listed, unchanged, and stays inside the folder it is unpacked to."""
    try:
        checks = json.loads(archive.read(_MANIFEST))["files"]
    except (KeyError, ValueError) as error:
        raise BackupError("This is not a Verity backup.") from error
    if set(archive.namelist()) != {*checks, _MANIFEST}:
        raise BackupError("The backup is incomplete or has been altered.")
    for name, expected in checks.items():
        if not (room / name).resolve().is_relative_to(room.resolve()):
            raise BackupError("The backup has been altered.")
        with archive.open(name) as handle:
            if _digest(handle) != expected:
                raise BackupError(f"The backup is damaged ({name}).")


def restore(settings: Settings, file: Path) -> Path | None:
    """Returns where the previous data was moved to, if there was any."""
    _check_closed(settings)
    data = settings.data_dir
    stamp = f"{datetime.now():%Y-%m-%d-%H%M%S}"
    room = data.with_name(f"{data.name}.restoring-{stamp}")
    try:
        with zipfile.ZipFile(file) as archive:
            _verified(archive, room)
            archive.extractall(room)
        (room / _MANIFEST).unlink()
        with closing(sqlite3.connect(room / "jobs.db")) as db, db:
            for (document_id,) in db.execute("SELECT document_id FROM jobs").fetchall():
                if (room / "uploads" / f"{document_id}.pdf").is_file():
                    db.execute("UPDATE jobs SET path = ? WHERE document_id = ?",
                               (str(data / "uploads" / f"{document_id}.pdf"), document_id))
        aside = None
        if data.exists() and any(data.iterdir()):
            aside = data.with_name(f"{data.name}.before-restore-{stamp}")
            data.rename(aside)
        elif data.exists():
            data.rmdir()
        room.rename(data)
        return aside
    except (zipfile.BadZipFile, OSError) as error:
        raise BackupError(f"The backup could not be restored: {error}") from error
    finally:
        if room.exists():
            shutil.rmtree(room)


def main() -> int:
    settings = get_settings()
    try:
        match sys.argv[1:]:
            case ["save", *rest] if len(rest) < 2:
                file = save(settings, Path(rest[0]) if rest else FOLDER)
                print(f"Saved {file} ({file.stat().st_size / 1048576:.0f} MB).")
            case ["restore", file]:
                aside = restore(settings, Path(file))
                print(f"Restored into {settings.data_dir}.")
                if aside:
                    print(f"Your previous data is in {aside}. Delete it once you are happy.")
            case _:
                print(__doc__)
                return 2
    except BackupError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
