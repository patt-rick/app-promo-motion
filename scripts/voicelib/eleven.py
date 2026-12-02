# scripts/voicelib/eleven.py
"""Finds the API key and makes speech with ElevenLabs. The key is never printed or saved."""
import base64
import http.client
import json
import os
import re
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from time import sleep
from typing import Optional

from .common import VoiceError
from .config import is_number

BASE = "https://api.elevenlabs.io"
FORMAT = "mp3_44100_128"
REQUEST_VERSION = 1  # change only when the request changes: a new number makes every line cost credits again
NAME = "ELEVENLABS_API_KEY"
SKILL_ENV = "the .env next to SKILL.md"  # always say which .env: a key in the project's .env can be exposed
# JavaScript's whitespace, because that's what dotenv uses. Python's own list is different.
SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
SETS_KEY = re.compile(rf"(?:\A|(?<=[\n\u2028\u2029]))[{SPACE}]*(?:export[{SPACE}]+)?{NAME}[{SPACE}]*([=:])")
OVERRUN = 0.1
UNCLEAR = "It may have used credits, so it wasn't retried. Ask before trying again"
HINTS = {
    "missing_api_key": f"check the key in the environment or {SKILL_ENV}",
    "invalid_api_key": f"check the key in the environment or {SKILL_ENV}, or create a new one",
    "insufficient_credits": "the account or key may be out of credits",
    "voice_access_denied": "this plan or key may not be allowed to use this voice",
    "subscription_required": "this may need a paid plan",
    "voice_not_found": "check the voice ID",
    "insufficient_permissions": "the key needs Text to Speech access",
}


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)


def _check_git(folder: Path) -> None:
    try:
        inside = _git(folder, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
    except FileNotFoundError:
        if any((p / ".git").exists() for p in (folder, *folder.parents)):
            raise VoiceError(f"Git isn't available, so there's no way to check that it ignores {folder / '.env'}") from None
        return
    if not inside:
        if any((p / ".git").exists() for p in (folder, *folder.parents)):
            raise VoiceError(f"couldn't check whether Git ignores {folder / '.env'}")
        return
    if _git(folder, "ls-files", "--", ".env").stdout.strip():
        raise VoiceError(f"Git tracks {folder / '.env'}; remove it from Git and replace the key")
    if _git(folder, "check-ignore", "-q", ".env").returncode != 0:
        raise VoiceError(f"Git doesn't ignore {folder / '.env'}; add .env to {folder / '.gitignore'} first")


def _clean(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if value and not re.fullmatch(r"[\x21-\x7e]+", value):
        raise VoiceError(f"{NAME} contains spaces or unusual characters; copy the key again")
    return value


def sets_key(text: str) -> bool:
    """Whether dotenv could load a value for the key. A value can start on a later line. Never keeps or shows it."""
    for m in SETS_KEY.finditer(text):
        rest = text[m.end():]
        if m[1] == ":" and rest.startswith("\n"):
            rest = rest[1:]  # after a colon, dotenv can use the next line
        value = rest.lstrip(SPACE)
        if value[:1] in ("'", '"', "`"):  # dotenv can find a quoted value after blank lines
            body, closed, value = value[1:].partition(value[0])
            if not closed or body.strip(SPACE):
                return True
            rest = value
        line = rest.partition("\n")[0].strip(SPACE)
        if line and not line.startswith("#"):
            return True
    return False


def check_project(root: Path, skill: Path) -> None:
    """Stops if the project could expose the key. Remotion loads .env (or .env.local), and gives every value to its pages.

    Only checks whether the key is set, and never keeps or shows its value. This can't stop someone running Remotion directly.
    """
    try:
        same = os.path.samefile(root, skill)  # compares the real folders. This comes before any file is read
    except OSError:
        raise VoiceError("couldn't check that the project isn't the skill folder, so nothing was sent. Use a separate project, such as "
                         "one made with new_project.sh") from None
    if same:
        raise VoiceError("the project can't be the skill folder, because Remotion could expose the skill's key. Use a separate project")
    for path in (root / ".env", root / ".env.local"):
        try:
            found = sets_key(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError as e:
            if isinstance(e, FileNotFoundError) and not os.path.lexists(path):
                continue
            raise VoiceError(f"{path} can't be read, so there's no way to check that it doesn't hold {NAME}. Nothing was sent") from None
        if found:
            raise VoiceError(f"{path} has {NAME}, so nothing was sent. Remotion can expose every value in this file. Move the key to the "
                             "`.env` next to `SKILL.md`. If Studio or a render has run with it there, create a new key and revoke the "
                             "old one.")


def find_key(root: Path, skill: Path):
    """Returns (key, where it was found). Never uses a key from the project, and stops if there is one."""
    check_project(root, skill)
    key = _clean(os.environ.get(NAME, ""))
    if key:
        return key, "the environment"
    path, where = skill / ".env", "the skill's .env"
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise VoiceError(f"{where} must be saved as UTF-8") from None
        except OSError:
            raise VoiceError(f"{where} can't be read") from None
        for line in text.splitlines():
            m = re.match(rf"\s*{NAME}\s*=(.*)$", line)
            key = _clean(m.group(1)) if m else ""
            if key:
                _check_git(skill)
                return key, where
    raise VoiceError(f"{NAME} isn't set; add it to {SKILL_ENV} in an editor, never in chat")


class NotCharged(VoiceError):
    """This request can't have used credits: it was never sent, or it got a complete 4xx reply other than 408.

    Every other error means it may have used credits. That includes 408 and every 5xx, because a server or gateway
    can send those after the work has been done and charged for.
    """


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _describe(status: int, raw: bytes, key: str) -> str:
    code, message = "", ""
    try:
        body = json.loads(raw)
        detail = body.get("detail", "") if isinstance(body, dict) else ""
    except ValueError:
        detail = ""
    if isinstance(detail, dict):
        code, message = str(detail.get("code") or ""), str(detail.get("message") or "")
    elif isinstance(detail, list):
        message = "; ".join(str(d.get("msg")) for d in detail if isinstance(d, dict))
    else:
        message = str(detail)
    code, message = (x.replace(key, "[key hidden]") for x in (code, message))  # before cutting, or part of it could show
    parts = [f"ElevenLabs returned HTTP {status}", code[:100], message[:300], HINTS.get(code, "")]
    return ": ".join(p for p in parts if p)


def _can_tell_if_complete(headers) -> bool:
    """Without one of these, a reply that's been cut off looks the same as a whole one."""
    return headers.get("Transfer-Encoding", "").lower() == "chunked" or headers.get("Content-Length", "").isdigit()


def synthesize(key: str, voice: str, model: str, text: str, previous: str, following: str, timeout: float = 120):
    """Returns (mp3 bytes, alignment or None). Retries only a 429. Raises NotCharged only if no credits could have been used."""
    body = {"text": text, "model_id": model}
    if model == "eleven_multilingual_v2":
        if previous:
            body["previous_text"] = previous
        if following:
            body["next_text"] = following
    url = f"{BASE}/v1/text-to-speech/{urllib.parse.quote(voice, safe='')}/with-timestamps?output_format={FORMAT}"
    headers = {"xi-api-key": key, "Content-Type": "application/json", "User-Agent": "python-client/1.0"}
    opener = urllib.request.build_opener(_NoRedirect)
    for wait in (2, 4, 8, None):
        req = urllib.request.Request(url, json.dumps(body).encode("utf-8"), headers, method="POST")
        problem, error = "", VoiceError
        try:
            with opener.open(req, timeout=timeout) as res:
                data = json.loads(res.read())
                audio = base64.b64decode(data["audio_base64"], validate=True)
                if not audio:
                    raise ValueError("no audio")
                return audio, data.get("alignment")
        except urllib.error.HTTPError as e:
            try:
                with e:
                    raw = e.read()
                if not 400 <= e.code <= 499 or e.code == 408 or not _can_tell_if_complete(e.headers):
                    problem = f"{_describe(e.code, raw, key)}. {UNCLEAR}"
                elif e.code != 429 or wait is None:
                    problem, error = _describe(e.code, raw, key), NotCharged
            except (OSError, http.client.HTTPException) as cut:
                problem = f"ElevenLabs returned HTTP {e.code}, but the rest of its reply couldn't be read ({type(cut).__name__}). {UNCLEAR}"
        except (OSError, http.client.HTTPException) as e:
            # urllib only uses URLError for problems before a reply. These two can only happen while connecting.
            if isinstance(e, urllib.error.URLError) and isinstance(e.reason, (socket.gaierror, ConnectionRefusedError)):
                problem, error = f"couldn't connect to ElevenLabs ({type(e.reason).__name__}), so nothing was sent", NotCharged
            else:
                problem = f"the connection failed ({type(e).__name__}). {UNCLEAR}"
        except (ValueError, KeyError, TypeError):
            problem = f"ElevenLabs sent a reply that couldn't be used. {UNCLEAR}"
        if problem:
            raise error(problem.replace(key, "[key hidden]"))
        sleep(wait)


def group_words(alignment: Optional[dict], text: str, duration: float):
    """Groups character times into words. Returns (words, warning); never guesses a time."""
    try:
        chars = alignment["characters"]
        starts = alignment["character_start_times_seconds"]
        ends = alignment["character_end_times_seconds"]
        ok = "".join(chars) == text and len(chars) == len(starts) == len(ends) and all(map(is_number, starts + ends))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        return [], "no word times: they're missing or don't match the script"
    words, current = [], None
    for c, a, b in zip(chars, starts, ends):
        if c.isspace():
            current = None
        elif current is None:
            current = {"word": c, "start": float(a), "end": float(b)}
            words.append(current)
        else:
            current["word"] += c
            current["end"] = float(b)
    return check_words(words, duration)


def check_words(words: list, duration: float):
    """Checks every word against the untrimmed audio. Returns (words, warning); only a tiny overrun is moved back."""
    out, last = [], 0.0
    for w in words:
        if not last <= w["start"] <= w["end"] or w["start"] >= duration or w["end"] > duration + OVERRUN + 1e-6:
            return [], "no word times: some are out of order or outside the audio"
        out.append({**w, "end": min(w["end"], duration)})
        last = w["start"]
    return out, ""
