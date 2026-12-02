# scripts/voicelib/store.py
"""Numbered takes and choices in .voice/ (git-ignored), and the tracked voice.lock.json.

.voice/run.lock                       locked by the system while a run is using the project; never deleted
.voice/sources.json                   the plan for every processed ElevenLabs WAV, in case voice.lock.json is lost
.voice/correcting-to-free             only there while --correct-to-free is unfinished
.voice/sending.json                   the request being sent. It stays if that request may have used credits without its take being saved
.voice/takes/<id>/<key>/choice-<plan>.json
.voice/takes/<id>/<key>/<n>/          raw.<ext> and meta.json. Until it's finished, a take has pending.json instead of meta.json.
                                      ElevenLabs API takes also have "undelivered" until a make that uses or replaces them is done
                                      Imports also have import.json, a second copy of their source, plan and hash
"""
import errno
import os
import re
import shutil
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Optional

from .common import VoiceError, contents, file_problem, read_json, replace_file, sha, sync_folder, write_atomic, write_json

if os.name == "nt":
    import msvcrt
else:
    import fcntl

FREE = {"source": "elevenlabs", "plan": "free"}
PAID = {"source": "elevenlabs", "plan": "paid"}
MOVING_A_TAKE = ("Moving it could lose paid audio and the record of its plan, including that it was made on Free. Moving it doesn't "
                 "approve a new request, which needs its own separate approval")


def _merge(sources: dict, found: list) -> dict:
    """Adds (hash, entry) records for ElevenLabs audio. Free always wins, so it can never become paid."""
    return {**{d: PAID for d, entry in found if entry == PAID}, **sources, **{d: FREE for d, entry in found if entry == FREE}}


def _write_new(path: Path, data: bytes) -> None:
    """Writes straight to a new file. If that fails, whatever was written is kept."""
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _subfolders(folder: Path) -> list:
    """Every folder inside this one, in order. Unlike glob(), it never skips a folder that can't be read."""
    try:
        return sorted(p for p in folder.iterdir() if p.is_dir())
    except FileNotFoundError:
        if os.path.lexists(folder):
            raise
        return []


def _read(path: Path, valid, advice: str) -> dict:
    """Reads a file in .voice/. Damage is never ignored: the error names the file and says what's safe to do."""
    try:
        data = read_json(path)
        if valid(data):
            return data
    except VoiceError:
        pass
    raise VoiceError(f"{path} is damaged. Nothing was deleted. Repair it or restore it from a backup. {advice}")


def _has_label(data: dict) -> bool:
    source, plan = data.get("source"), data.get("plan", "missing")
    known = plan in ("free", "paid") if source == "elevenlabs" else isinstance(source, str) and plan is None
    return known and isinstance(data.get("sha"), str)


def _read_meta(path: Path) -> dict:
    return _read(path, lambda m: _has_label(m) and isinstance(m.get("ext"), str),
                 f"If you can't, ask the user before moving {path.parent} out of the project. {MOVING_A_TAKE}. Never relabel "
                 "the audio")


def _read_choice(path: Path) -> dict:
    """Returns {} if there's no choice."""
    def valid(data: dict) -> bool:
        return type(data.get("take")) is int and isinstance(data.get("replaces"), list) and all(type(n) is int for n in data["replaces"])

    if not path.exists():
        return {}
    return _read(path, valid, "If you can't, ask the user before you move only this file out of the project. That loses that choice of "
                              "take, so another take may be used")


def _is_request(data: dict) -> bool:
    return (all(isinstance(data.get(k), str) and re.fullmatch("[a-z0-9-]+", data[k]) for k in ("id", "key"))
            and data.get("plan") in ("free", "paid") and all(type(data.get(k)) is int and data[k] > 0 for k in ("characters", "take")))


def _label(data: dict) -> tuple:
    return data["sha"], {"source": data["source"], "plan": data["plan"]}


def _intact(folder: Path, meta: dict) -> bool:
    raw = folder / f"raw.{meta['ext']}"
    return raw.is_file() and sha(raw.read_bytes()) == meta["sha"]


class Store:
    def __init__(self, root: Path):
        self.lock_path = root / "voice.lock.json"
        self.dir = root / ".voice" / "takes"
        self.sources_path = root / ".voice" / "sources.json"
        self.correcting = root / ".voice" / "correcting-to-free"
        self.sending = root / ".voice" / "sending.json"
        self.waiting_for = None  # the line id for this run's request, until end_request()
        self.unclear = ""  # what to say if that request's audio isn't saved
        self.leftover = ""  # set if sending.json couldn't be deleted
        self.received = {}  # line id -> its new take from the API in this run, or None if its audio wasn't fully saved

    @contextmanager
    def run_lock(self):
        """One run at a time. The system releases the lock if a run crashes, so a leftover file means nothing."""
        self.dir.parent.mkdir(parents=True, exist_ok=True)
        sync_folder(self.lock_path.parent)  # .voice itself, before anything relies on it. Also repeats a sync that failed earlier
        fd = os.open(self.dir.parent / "run.lock", os.O_RDWR | os.O_CREAT)
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            os.close(fd)
            if e.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise VoiceError("voice.py make is already running for this project, so nothing was sent or changed. Wait for it to finish") from None
            raise
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            os.close(fd)

    # --- voice.lock.json
    def lock(self) -> dict:
        lock = read_json(self.lock_path) if self.lock_path.exists() else {"version": 1, "sources": {}}
        if not isinstance(lock.get("sources"), dict):
            raise VoiceError("voice.lock.json is damaged: its source records are missing. Restore it from Git; don't delete it")
        return lock

    def _add(self, sources: dict, digest: str, source: str, plan: Optional[str], for_take: bool = False) -> None:
        """ElevenLabs audio can only be corrected to a stricter label."""
        entry, known = {"source": source, "plan": plan}, sources.get(digest)
        if known is None or entry == FREE:
            if source == "elevenlabs":  # other sources have no limits to remember, so a wrong label can still be fixed
                sources[digest] = entry
        elif known != entry and not (for_take and entry == PAID):  # takes() won't use a paid take that's recorded as Free
            was = " ".join(x for x in (known["source"], known["plan"]) if x)
            now = " ".join(x for x in (source, plan) if x)
            raise VoiceError(f"this audio is already recorded as {was}, so it can't be changed to {now}. Make new audio instead")

    def check_source(self, data: bytes, source: str, plan: Optional[str], sources: Optional[dict] = None) -> None:
        self._add(dict(self.lock()["sources"] if sources is None else sources), sha(data), source, plan)

    def record_hashes(self, digests, source: str, plan: Optional[str], for_take: bool = False) -> None:
        lock = self.lock()
        for digest in digests:
            self._add(lock["sources"], digest, source, plan, for_take)
        write_json(self.lock_path, lock)

    def record_source(self, data: bytes, source: str, plan: Optional[str]) -> None:
        self.record_hashes([sha(data)], source, plan)

    def _saved_sources(self) -> dict:
        if not self.sources_path.exists():
            return {}
        return _read(self.sources_path, lambda data: all(entry in (FREE, PAID) for entry in data.values()),
                     "If you can't, stop and ask the user. Never delete it, move it or edit its labels: it may hold the only record "
                     "that some audio was made on Free")

    def known_sources(self, lock: dict) -> dict:
        """The source records in this lock, every take and sources.json. Free always wins. Changes nothing.

        Stops if a record exists but can't be read. preflight() and verify both use this, so they always agree.
        """
        _subfolders(self.dir.parent)  # stops if .voice itself can't be read
        found = list(self._saved_sources().items())
        for folder in self._folders():
            found += self._labels(folder)
        return _merge(lock["sources"], found)

    def _labels(self, folder: Path) -> list:
        """One take's labels, as (hash, entry). If it isn't finished, only Free counts, because its audio can't be in use."""
        records = self._records(folder)
        labels = [_label(data) for data in records.values()]
        unfinished = "pending.json" in records and not (folder / "meta.json").exists()
        return [(digest, entry) for digest, entry in labels if entry == FREE] if unfinished else labels

    def _records(self, folder: Path) -> dict:
        """Every file in this take's folder with a label, except a damaged one that _details() can skip."""
        found = {name: self._details(folder, name) for name in ("meta.json", "pending.json")}
        return {name: data for name, data in {"import.json": self._marker(folder), **found}.items() if data}

    def stop_if_correcting(self) -> None:
        if self.correcting.exists():
            raise VoiceError("an earlier make --correct-to-free didn't finish, so nothing was sent or changed. Close any file that's in "
                             'use. In narration.json, use the same ElevenLabs settings as then, with "plan": "free" and '
                             '"use": "personal", then run make --correct-to-free again. Don\'t run plain make, change "plan" to paid, '
                             f"or delete {self.correcting}")

    def record_outputs(self, digests, plan: Optional[str]) -> None:
        """Processed ElevenLabs WAVs have the same limits as the audio they came from."""
        write_json(self.sources_path, _merge(self._saved_sources(), [(d, {"source": "elevenlabs", "plan": plan}) for d in digests]))
        self.record_hashes(digests, "elevenlabs", plan)

    def finish(self, result: dict) -> None:
        """Replaces everything in the lock except the source records."""
        write_json(self.lock_path, {"version": 1, "sources": self.lock()["sources"], **result})

    # --- before anything costs credits
    def preflight(self) -> None:
        """Proves the lock and .voice/ can be read and written, finishes interrupted takes, then rebuilds lost source records."""
        before = contents(self.lock_path)  # read before the lock, so a retry can notice any change made since
        lock = self.lock()
        probe = self.lock_path.with_name("voice.lock.json.check")
        write_json(probe, lock)
        replace_file(probe, self.lock_path, before)
        probe = self.dir / "write-check"
        write_atomic(probe, b"ok")
        probe.unlink()
        self.recover()
        lock = self.lock()
        lock["sources"] = self.known_sources(lock)
        write_json(self.lock_path, lock)
        if os.path.lexists(self.sending) and not self.request_problem():
            self.end_request(saved=True)

    def check_paths(self, takes: list, choices: list) -> None:
        """Proves that this run's longest paths work. Takes (id, key, ext) for each new take and (id, key) for each line.

        Never creates a real take, or anything that looks like an unfinished request.
        """
        # These have the same lengths as "takes" and "sending.json", so every path is the same length as the real one.
        check, sending = self.dir.with_name("check"), self.sending.with_name("sending.test")
        try:
            write_atomic(sending, b"ok")
            for id_, key in choices:
                write_atomic(check / id_ / key / "choice-free.json", b"ok")
                write_atomic(check / f"{id_}.wav", b"ok")  # the output's path is shorter, but its name can be the longest
            for id_, key, ext in takes:
                for name in ("pending.json", f"raw.{ext}"):
                    write_atomic(check / id_ / key / str(self._next(id_, key)) / name, b"ok")
        except OSError as e:
            raise VoiceError(f"{file_problem(e)}, so nothing was sent. If the path is too long, move the project to a shorter one") from None
        finally:
            shutil.rmtree(check, ignore_errors=True)
            sending.unlink(missing_ok=True)

    # --- requests
    def request_problem(self) -> str:
        """Why nothing new can be sent, or "" if there's no earlier request or its take is fully saved. Changes nothing."""
        if not os.path.lexists(self.sending):
            return ""
        try:
            sent = read_json(self.sending)
        except (VoiceError, OSError):
            sent = {}
        if not _is_request(sent):
            return self._unclear(f"{self.sending} is damaged or can't be read, so an earlier request")
        for folder, meta in self._metas(sent["id"], sent["key"]):
            # --correct-to-free may have changed a paid take to Free since then. Nothing ever changes Free to paid.
            if folder.name == str(sent["take"]) and meta["source"] == "elevenlabs" and not meta.get("imported") \
                    and meta["plan"] in (sent["plan"], "free") and _intact(folder, meta):
                return ""
        return self._not_saved(sent)

    def _not_saved(self, sent: dict) -> str:
        return self._unclear(f'{self.sending} shows that take {sent["take"]} of "{sent["id"]}" was never fully saved, so its request '
                             f'({sent["characters"]} characters)')

    def _unclear(self, request: str) -> str:
        return (f"{request} may have used credits. Claude must ask the user, who can check their ElevenLabs usage or history. Only after "
                f"they approve a new request, move this one file out of the project: {self.sending}. Never delete or move it before that. "
                "Until then, runs that need new audio stop before sending anything")

    def begin_request(self, id_: str, key: str, plan: str, characters: int) -> int:
        """Saves a record of a request just before it's sent. Returns the number its take must use. If this fails, send nothing."""
        problem, n = self.request_problem(), self._next(id_, key)
        if problem:
            raise VoiceError(f"nothing new was sent. {problem}")
        folder = self.dir / id_ / key / str(n)
        if os.path.lexists(folder):
            raise VoiceError(f'{folder} already exists, so nothing was sent for "{id_}". Nothing was changed. Ask the user to check that folder')
        sent = {"id": id_, "key": key, "plan": plan, "characters": characters, "take": n}
        try:
            write_json(self.sending, sent)  # this also syncs .voice, and nothing has been sent yet
        except OSError:
            with suppress(VoiceError, OSError):
                if read_json(self.sending) == sent:  # saved but not synced. Only ever deletes this run's own record
                    self.end_request(saved=False)
            raise
        self.waiting_for, self.unclear = id_, self._not_saved(sent)
        return n

    def end_request(self, saved: bool) -> None:
        """Only for use once the take is fully saved, or if the request can't have used credits.

        If the record can't be deleted, it stays. A later run deletes it if its take is saved, and otherwise stops before sending anything.
        """
        self.waiting_for, self.leftover = None, ""
        try:
            self.sending.unlink(missing_ok=True)
        except OSError as e:
            self.leftover = f"{self.sending} couldn't be deleted ({e.strerror or e}), so it was kept. " + (
                "Its take is fully saved, so the next run will delete it. Don't move it" if saved else
                "That request used no credits, but the next run that needs new audio will stop. Don't delete or move the file "
                "unless the user approves a new request")
            return
        try:
            sync_folder(self.sending.parent)
        except OSError as e:
            self.leftover = f"{self.sending} was deleted, but its folder couldn't be synced ({e.strerror or e}), so a power cut could " + (
                "bring it back. Its take is fully saved, so the next run would delete it again" if saved else
                "bring it back. That request used no credits, but if the file comes back, the next run that needs new audio will stop")

    def unfinished(self) -> tuple:
        """Returns ([(folder, details)] for takes that can be finished without a request, the first problem or None). Changes nothing."""
        ready, problem = [], None
        for folder in self._folders():
            api = (folder / "undelivered").exists()
            try:
                meta, finished = self._details(folder, "pending.json"), (folder / "meta.json").exists()
                if finished and not self._details(folder, "meta.json"):
                    continue  # a damaged import: its audio is never used again
                if meta and folder.name.isdigit() and _intact(folder, meta):
                    ready.append((folder, meta))
                elif meta and (api or not meta.get("imported")) or api and not meta and not finished:
                    raise self._incomplete(folder)
            except VoiceError as e:
                problem = problem or e
        return ready, problem

    def recover(self) -> None:
        ready, problem = self.unfinished()
        for folder, meta in ready:
            try:
                self._finish_take(folder)
            except VoiceError:
                if (folder / "undelivered").exists() or not meta.get("imported"):
                    raise
                # It's an import, which is free to do again.
        if problem:
            raise problem

    def _incomplete(self, folder: Path) -> VoiceError:
        return VoiceError(f"the take in {folder} is incomplete, so it may have used credits without saving all of its audio. Nothing was sent "
                          f"or deleted. Ask the user before moving that one folder out of the project. {MOVING_A_TAKE}. "
                          "Never import that audio under another label")

    def _finish_take(self, folder: Path) -> None:
        meta = _read_meta(folder / "pending.json")
        if not _intact(folder, meta):
            raise self._incomplete(folder)
        # The audio, its marker and every folder above them, before pending.json or sending.json can be deleted. Recovery does this too.
        for path in (folder, *folder.parents):
            sync_folder(path)
            if path == self.lock_path.parent:
                break
        self.record_hashes([meta["sha"]], meta["source"], meta["plan"], True)
        self.select(folder.parts[-3], folder.parts[-2], int(folder.name), meta["plan"])
        write_json(folder / "meta.json", meta)
        (folder / "pending.json").unlink()
        sync_folder(folder)

    # --- takes
    def _key_folders(self, id_: str = "", key: str = "") -> list:
        ids = [self.dir / id_] if id_ else _subfolders(self.dir)
        return [folder for i in ids for folder in ([i / key] if key else _subfolders(i))]

    def _folders(self, id_: str = "", key: str = "") -> list:
        return [folder for k in self._key_folders(id_, key) for folder in _subfolders(k)]

    def _marker(self, folder: Path) -> Optional[dict]:
        """An import's backup label. None if there isn't one."""
        path = folder / "import.json"
        if not path.exists():
            return None
        return _read(path, _has_label, "If you can't, ask the user before moving it out of the project. That loses a backup record of "
                                       "where this audio came from. Never relabel the audio")

    def _details(self, folder: Path, name: str) -> Optional[dict]:
        """Reads meta.json or pending.json. None if it doesn't exist, or it's damaged but belongs to an import with a good marker.

        Imports are free to make again, and the marker keeps the label. Any other damage stops the run.
        """
        path = folder / name
        if not path.exists():
            return None
        try:
            return _read_meta(path)
        except VoiceError:
            try:
                can_skip = self._marker(folder) and not (folder / "undelivered").exists()
            except VoiceError:
                can_skip = False
            if not can_skip:
                raise
            return None

    def _metas(self, id_: str = "", key: str = "") -> list:
        """Every finished take, as (folder, meta)."""
        metas = [(folder, self._details(folder, "meta.json")) for folder in self._folders(id_, key) if folder.name.isdigit()]
        return [(folder, meta) for folder, meta in metas if meta]

    def takes(self, id_: str, key: str, plan: Optional[str]) -> list:
        """Takes made on this plan, in order. Paid projects never see Free takes, and the other way round."""
        sources = self.lock()["sources"]
        return sorted(int(folder.name) for folder, m in self._metas(id_, key) if m["plan"] == plan
                      and (plan == "free" or sources.get(m["sha"]) != FREE)
                      and (not m.get("imported") or _intact(folder, m)))  # a changed import can be imported again for free

    def api_plans(self) -> set:
        """The plans of every usable take from the ElevenLabs API."""
        return {m["plan"] for folder, m in self._metas() if m["source"] == "elevenlabs" and not m.get("imported") and _intact(folder, m)}

    def older_takes(self, id_: str, key: str, plan: Optional[str], n: int) -> list:
        """Takes to offer instead of take n, whose audio can't be used. Leaves out newer takes, or two bad takes could
        suggest each other, and copies of the same audio."""
        metas = {int(folder.name): (folder, meta) for folder, meta in self._metas(id_, key)}
        return [m for m in self.takes(id_, key, plan) if m < n and metas[m][1]["sha"] != metas[n][1]["sha"] and _intact(*metas[m])]

    def has_paid(self, id_: str, key: str) -> bool:
        return any(m["plan"] == "paid" for _, m in self._metas(id_, key))

    def _next(self, id_: str, key: str) -> int:
        return max((int(p.name) for p in (self.dir / id_ / key).glob("*") if p.name.isdigit()), default=0) + 1

    def add_take(self, id_: str, key: str, data: bytes, ext: str, meta: dict, source: str, plan: Optional[str],
                 imported: bool = False, n: Optional[int] = None) -> int:
        """Audio from a request must use the number from begin_request()."""
        if not imported:
            self.received[id_] = None
        n = n or self._next(id_, key)
        folder = self.dir / id_ / key / str(n)
        folder.mkdir(parents=True, exist_ok=False)
        meta = {**meta, "ext": ext, "sha": sha(data), "source": source, "plan": plan, "imported": imported}
        try:
            if imported:
                write_json(folder / "import.json", {k: meta[k] for k in ("source", "plan", "sha")})
            else:
                _write_new(folder / "undelivered", b"")
            write_json(folder / "pending.json", meta)
        finally:  # if that failed, still try to keep the audio. sending.json stops new requests until the user approves one
            _write_new(folder / f"raw.{ext}", data)
        if not imported:
            self.received[id_] = n
        self._finish_take(folder)
        return n

    def take(self, id_: str, key: str, n: int, plan: Optional[str]):
        """Returns (audio path, meta)."""
        saved = self.takes(id_, key, plan)
        if n not in saved:
            raise VoiceError(f'take {n} of "{id_}" isn\'t saved for the current text, voice and plan; saved: {saved or "none"}')
        folder = self.dir / id_ / key / str(n)
        meta = _read_meta(folder / "meta.json")
        raw = folder / f"raw.{meta['ext']}"
        if not _intact(folder, meta):
            raise VoiceError(f"{raw} is missing or has changed, so it wasn't used. Put it back, or choose another take with --take. "
                             "--redo makes a new one, but uses more characters")
        return raw, meta

    # --- choices
    def _choice_path(self, id_: str, key: str, plan: Optional[str]) -> Path:
        return self.dir / id_ / key / f"choice-{plan or 'none'}.json"

    def choice(self, id_: str, key: str, plan: Optional[str]) -> dict:
        """The saved choice, or {}. Stops if it's damaged."""
        return _read_choice(self._choice_path(id_, key, plan))

    def _marked(self, id_: str, key: str, plan: Optional[str]) -> list:
        return [n for n in self.takes(id_, key, plan) if (self.dir / id_ / key / str(n) / "undelivered").exists()]

    def undelivered(self, id_: str, key: str, plan: Optional[str]) -> list:
        """Usable API takes that no finished make has used or replaced yet."""
        folder = self.dir / id_ / key
        return [n for n in self._marked(id_, key, plan) if _intact(folder / str(n), _read_meta(folder / str(n) / "meta.json"))]

    def select(self, id_: str, key: str, n: int, plan: Optional[str]) -> None:
        """Also saves which waiting takes this one replaces, so the choice still counts if this run fails."""
        self.choice(id_, key, plan)  # never writes over a damaged choice
        replaces = [m for m in self._marked(id_, key, plan) if m != n]
        write_json(self._choice_path(id_, key, plan), {"take": n, "replaces": replaces})

    def current(self, id_: str, key: str, plan: Optional[str]) -> int:
        """The take to use: a waiting one, unless another was chosen instead; then the chosen one; then the newest."""
        choice, saved = self.choice(id_, key, plan), self.takes(id_, key, plan)
        if not saved:
            raise VoiceError(f'"{id_}" has no usable audio for this plan')
        waiting = [n for n in self.undelivered(id_, key, plan) if n not in choice.get("replaces", [])]
        return waiting[-1] if waiting else choice["take"] if choice.get("take") in saved else saved[-1]

    def deliver(self, id_: str, key: str, n: int, plan: Optional[str]) -> None:
        """Only for use after every output and the lock have been updated with take n."""
        if n in self._marked(id_, key, plan):
            self.select(id_, key, n, plan)
        for done in (n, *self.choice(id_, key, plan).get("replaces", [])):
            take = self.dir / id_ / key / str(done)
            (take / "undelivered").unlink(missing_ok=True)
            if take.is_dir():  # a replaced take may have been moved out
                sync_folder(take)

    def correct_to_free(self) -> int:
        """Marks all ElevenLabs audio in this project as made on Free. Sends nothing, and can't be undone. Returns how many takes changed.

        If it's interrupted, make and verify stop until it's run again. Takes are only relabelled once every record and choice is saved.
        """
        write_atomic(self.correcting, b"")
        records = [(folder / name, data) for folder in self._folders() for name, data in self._records(folder).items()
                   if data["source"] == "elevenlabs"]
        lock, saved = self.lock(), self._saved_sources()
        digests = {d for d, entry in self.known_sources(lock).items() if entry in (FREE, PAID)} | {data["sha"] for _, data in records}
        found = [(d, FREE) for d in digests]
        write_json(self.sources_path, _merge(saved, found))
        lock["sources"] = _merge(lock["sources"], found)
        write_json(self.lock_path, lock)
        for folder in self._key_folders():
            self._correct_choice(folder)
        wrong = [(path, data) for path, data in records if data["plan"] == "paid"]
        for path, data in wrong:
            write_json(path, {**data, "plan": "free"})
        self.correcting.unlink()
        sync_folder(self.correcting.parent)
        return len({path.parent for path, _ in wrong})

    def _correct_choice(self, folder: Path) -> None:
        """Keeps a Free choice, even over paid takes that are about to become Free. Without one, copies the paid choice."""
        free, paid = _read_choice(folder / "choice-free.json"), _read_choice(folder / "choice-paid.json")
        if not free and paid:
            write_json(folder / "choice-free.json", paid)
        elif free and free != paid:  # if they're the same, an interrupted correction has already copied it
            waiting = [int(take.name) for take in _subfolders(folder) if take.name.isdigit() and (take / "undelivered").exists()
                       and (self._details(take, "meta.json") or {}).get("plan") == "paid"]
            replaces = {*free["replaces"], *paid.get("replaces", []), *waiting} - {free["take"]}
            write_json(folder / "choice-free.json", {**free, "replaces": sorted(replaces)})


class Preview(Store):
    """What make would see once preflight() has finished interrupted takes and rebuilt the source records. Changes nothing."""

    def __init__(self, root: Path):
        super().__init__(root)
        self.ready, self.problem = self.unfinished()

    def lock(self) -> dict:
        lock = super().lock()
        return {**lock, "sources": self.known_sources(lock)}

    def _metas(self, id_: str = "", key: str = "") -> list:
        ready = {folder: meta for folder, meta in self.ready if id_ in ("", folder.parts[-3]) and key in ("", folder.parts[-2])}
        return sorted({**dict(super()._metas(id_, key)), **ready}.items())

    def recovers(self, id_: str, key: str, plan: Optional[str]) -> list:
        """The interrupted takes that make will finish and can use for this line."""
        ready = {folder for folder, _ in self.ready}
        return [n for n in self.takes(id_, key, plan) if self.dir / id_ / key / str(n) in ready]
