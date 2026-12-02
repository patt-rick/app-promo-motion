# scripts/voicelib/common.py
"""Small helpers. All text is UTF-8, and important files are replaced in one step."""
import hashlib
import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from time import sleep
from typing import Optional


POSIX = os.name != "nt"


class VoiceError(Exception):
    """A problem to show the user without a traceback."""


def file_problem(e: OSError) -> str:
    return f"can't use {e.filename2 or e.filename or 'a file'} ({e.strerror or e})"


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise VoiceError(f"{path.name} not found; run this from the video project's folder") from None
    except ValueError as e:
        raise VoiceError(f"{path.name} can't be read: {e}") from None
    if not isinstance(data, dict):
        raise VoiceError(f"{path.name} must contain a JSON object")
    return data


def contents(path: Path) -> Optional[bytes]:
    """None if there's no file."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def replace_file(src, dst: Path, before: Optional[bytes]) -> None:
    """Retries a rename on Windows if another program briefly has either file open.

    `before` is what dst held earlier. If dst has changed or can't be read, this stops, so it never retries over someone else's change.
    """
    for wait in (0.05, 0.1, 0.25, 0.6, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            if wait is None or getattr(e, "winerror", None) not in (5, 32):
                raise
            sleep(wait)
            try:
                same = contents(dst) == before
            except OSError:
                same = False
            if not same:
                raise  # the rename error, not the read error


def sync_folder(folder: Path) -> None:
    """On POSIX, syncs a folder after something in it is added, renamed or deleted.

    Windows has no way to do this, so nothing happens there. It can't protect against every power cut on any system.
    """
    if not POSIX:
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as e:
        raise OSError(e.errno, e.strerror, str(folder)) from e  # an error from fsync doesn't name the folder


def write_atomic(path: Path, data: bytes) -> None:
    before = contents(path) if path.is_file() else None
    if before == data:
        sync_folder(path.parent)  # an earlier run may have saved this file but failed to sync its folder
        return  # unchanged, so its date still shows when it really changed
    new_folders = [folder for folder in path.parents if not folder.exists()]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        replace_file(tmp, path, before)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
    sync_folder(path.parent)
    for folder in new_folders:
        sync_folder(folder.parent)


def write_json(path: Path, obj) -> None:
    write_atomic(path, (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_json(obj) -> str:
    return sha(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def sha_file(path: Path) -> str:
    try:
        return sha(path.read_bytes())
    except OSError:
        raise VoiceError(f"can't read {path}") from None
