# tests/test_project_key.py
"""Remotion can expose everything in a project's .env or .env.local, so a key there must stop everything.

Every key here is fake, and both folders are always temporary.
"""
import contextlib
import io
import os
import subprocess
import sys
import traceback
import unittest
from pathlib import Path
from unittest import mock

from test_make import MakeCase
from voicelib import eleven, mastering
from voicelib.common import VoiceError
from voicelib.config import load_config
from voicelib.verify import verify

REAL_FIND = eleven.find_key
NAME = "ELEVENLABS_API_KEY"
ENV_KEY, PROJECT_KEY = "sk_fake_environment_key", "sk_fake_project_key"
FILES = (".env", ".env.local")
ADVICE = ("Remotion can expose every value in this file. Move the key to the `.env` next to `SKILL.md`. "
          "If Studio or a render has run with it there, create a new key and revoke the old one.")
FORMS = {
    "=": f"{NAME}={PROJECT_KEY}\n".encode(),
    ":": f"{NAME}: {PROJECT_KEY}\n".encode(),
    "export": f"export {NAME}={PROJECT_KEY}\n".encode(),
    "double quotes": f'{NAME}="{PROJECT_KEY}"\n'.encode(),
    "single quotes": f"{NAME}='{PROJECT_KEY}'".encode(),
    "byte order mark": b"\xef\xbb\xbf" + f"{NAME}={PROJECT_KEY}\n".encode(),
    "spaces, a comment and Windows line endings": f"# note\r\n  export  {NAME} =  {PROJECT_KEY}  # note\r\n".encode(),
    "after a blank one": f"{NAME}=\nOTHER=1\n{NAME}={PROJECT_KEY}\n".encode(),
    "not all UTF-8": b"OTHER=\xff\xfe\n" + f"{NAME}={PROJECT_KEY}\n".encode(),
    "quotes over two lines": f'{NAME}="\n{PROJECT_KEY}"\n'.encode(),
}
# Remotion's dotenv loads all of these too, even though the value isn't always on the same line as the name.
FORMS.update({name: text.encode("utf-8") for name, text in {
    **{f"{label} on {where}": f"{NAME}={gap}{quote}{PROJECT_KEY}{quote}\n"
       for label, quote in (("double quotes", '"'), ("single quotes", "'"), ("backticks", "`"))
       for where, gap in (("the next line", "\n"), ("a later line, after blank ones", "\n\n \n"))},
    "colon, then a value on the next line": f"{NAME}:\n{PROJECT_KEY}\n",
    "colon, then quotes on the next line": f'{NAME}:\n"{PROJECT_KEY}"\n',
    "colon, then another setting": f"{NAME}:\nOTHER=1\n",
    "= on the next line": f"{NAME}\n={PROJECT_KEY}\n",
    "= after a blank line": f"{NAME}\n\n={PROJECT_KEY}\n",
    "two byte order marks": f"\ufeff\ufeff{NAME}={PROJECT_KEY}\n",
    "a byte order mark before a later line": f"OTHER=1\n\ufeff{NAME}={PROJECT_KEY}\n",
    "a byte order mark before =": f"{NAME}\ufeff={PROJECT_KEY}\n",
    "a byte order mark after export": f"export\ufeff{NAME}={PROJECT_KEY}\n",
    "a form feed before =": f"{NAME}\f={PROJECT_KEY}\n",
    "a form feed after =": f"{NAME}=\f{PROJECT_KEY}\n",
    "a vertical tab after =": f"{NAME}=\v{PROJECT_KEY}\n",
    "U+2028 after =": f"{NAME}=\u2028{PROJECT_KEY}\n",
    "U+0085 after =": f"{NAME}=\x85{PROJECT_KEY}\n",
    "U+001C after =": f"{NAME}=\x1c{PROJECT_KEY}\n",
}.items()})
HARMLESS = [f"{NAME}=", f"{NAME}:", f"export {NAME}=  ", f"{NAME}=''", f'{NAME}=""', f"{NAME}= '' # note", f"{NAME}= # {PROJECT_KEY}",
            f"# {NAME}={PROJECT_KEY}", f"  #export {NAME}={PROJECT_KEY}", f"MY_{NAME}={PROJECT_KEY}", f"{NAME}_OLD={PROJECT_KEY}",
            f"{NAME}S={PROJECT_KEY}", f"OTHER={NAME}", "",
            f"{NAME}=\nOTHER=1", f"{NAME}=''\nOTHER=1", f'{NAME}=""\nOTHER=1', f"{NAME}=``\nOTHER=1", f"{NAME}='' # note\nOTHER=1",
            f"{NAME}= # note\nOTHER=1", f"{NAME}:\n\nOTHER=1"]
# After a bare colon, the next line can be its value, so that setting must come last.
JOINED = "\n".join([text for text in HARMLESS if text != f"{NAME}:"] + [f"{NAME}:"])
FIND_KEY = """
import sys
from pathlib import Path
scripts, root, skill = sys.argv[1:]
sys.path.insert(0, scripts)
from voicelib import eleven
from voicelib.common import VoiceError
try:
    eleven.find_key(Path(root), Path(skill))
except VoiceError as e:
    print(e)
    sys.exit(3)
"""


class ProjectKeyCase(MakeCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.dict(os.environ, {NAME: ENV_KEY}), mock.patch.object(eleven, "find_key", REAL_FIND)):
            patch.start()
            self.addCleanup(patch.stop)

    def all_stop(self, *expected):
        """find_key, make, verify and master all stop. Nothing is sent, and no key is shown or saved."""
        sent, out = len(self.sent), self.root / "out.mp4"
        cfg = load_config(self.root)
        actions = {
            "find_key": lambda: eleven.find_key(self.root, self.skill),
            "make": lambda: self.make(redo=["tap-add"], max_chars=8),
            "verify": lambda: verify(cfg, self.skill),
            "master": lambda: mastering.master(cfg, self.skill, self.root / "in.mp4", out),
        }
        for name, action in actions.items():
            with self.subTest(action=name):
                shown = io.StringIO()
                with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown), self.assertRaises(VoiceError) as e:
                    action()
                for text in expected:
                    self.assertIn(text, str(e.exception))
                everything = shown.getvalue() + str(e.exception) + "".join(traceback.format_exception(None, e.exception, None))
                for key in (PROJECT_KEY, ENV_KEY):
                    self.assertNotIn(key, everything)
                self.assertEqual(len(self.sent), sent)
                self.assertFalse((self.root / ".voice/sending.json").exists())
                self.assertFalse(out.exists())
        for path in self.root.rglob("*"):
            if path.is_file() and path.name not in FILES:
                for key in (PROJECT_KEY, ENV_KEY):
                    self.assertNotIn(key.encode(), path.read_bytes())


class ProjectKeyTests(ProjectKeyCase):
    def test_a_project_key_stops_everything_even_with_a_key_in_the_environment(self):
        self.make()
        verify(load_config(self.root), self.skill)  # only the key stops it below
        for file in FILES:
            for form, data in FORMS.items():
                with self.subTest(file=file, form=form):
                    path = self.root / file
                    path.write_bytes(data)
                    self.all_stop(str(path), ADVICE)
                    path.unlink()

    def test_a_project_key_in_either_file_is_found_when_the_other_is_harmless(self):
        self.make()
        for file, other in (FILES, FILES[::-1]):
            with self.subTest(file=file):
                (self.root / other).write_text("OTHER=1\n", encoding="utf-8")
                (self.root / file).write_bytes(FORMS["="])
                self.all_stop(str(self.root / file), ADVICE)

    def test_a_project_key_is_never_used(self):
        (self.root / ".env").write_bytes(FORMS["="])
        for value in ("", "  ", None):
            with self.subTest(value=value), mock.patch.dict(os.environ):
                os.environ.pop(NAME)
                if value is not None:
                    os.environ[NAME] = value
                with self.assertRaises(VoiceError) as e:
                    eleven.find_key(self.root, self.skill)
                self.assertIn(ADVICE, str(e.exception))

    def test_a_project_file_that_cannot_be_read_stops_everything(self):
        self.make()
        for file in FILES:
            with self.subTest(file=file):
                path = self.root / file
                path.mkdir()  # it exists, but can't be read as a file
                self.all_stop(str(path), "can't be read")
                path.rmdir()

    def test_a_file_whose_details_cannot_be_read_is_not_treated_as_missing(self):
        denied, real = PermissionError(13, "Access is denied"), Path.open
        for file in FILES:
            def blocked(path, *args, **kw):
                if path == self.root / file:
                    raise denied
                return real(path, *args, **kw)

            with self.subTest(file=file), mock.patch.object(os, "lstat", side_effect=denied), mock.patch.object(Path, "open", blocked),                     self.assertRaisesRegex(VoiceError, "can't be read"):
                eleven.find_key(self.root, self.skill)

    def test_blank_values_comments_and_similar_names_are_fine(self):
        self.make()
        for file in FILES:
            for text in (*HARMLESS, JOINED):
                with self.subTest(file=file, text=text):
                    path = self.root / file
                    path.write_text(text + "\n", encoding="utf-8")
                    self.assertEqual(eleven.find_key(self.root, self.skill), (ENV_KEY, "the environment"))
                    verify(load_config(self.root), self.skill)
                    path.unlink()

    def test_every_kind_of_line_ending_gives_the_same_result(self):
        path = self.root / ".env"
        for ending in (b"\n", b"\r\n", b"\r"):
            for form, data in FORMS.items():
                with self.subTest(ending=ending, form=form):
                    path.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\n", ending))
                    with self.assertRaises(VoiceError) as e:
                        eleven.find_key(self.root, self.skill)
                    self.assertIn(ADVICE, str(e.exception))
                    self.assertNotIn(PROJECT_KEY, str(e.exception))
            for text in (*HARMLESS, JOINED):
                with self.subTest(ending=ending, text=text):
                    path.write_bytes((text + "\n").encode("utf-8").replace(b"\n", ending))
                    self.assertEqual(eleven.find_key(self.root, self.skill), (ENV_KEY, "the environment"))

    def test_a_long_gap_before_the_key_is_checked_quickly(self):
        """It runs in its own process, so a slow check can be stopped."""
        for file in FILES:
            with self.subTest(file=file):
                path = self.root / file
                path.write_text(f"{NAME}={' ' * 2000}{PROJECT_KEY}\n", encoding="utf-8")
                try:
                    r = subprocess.run([sys.executable, "-c", FIND_KEY, str(self.scripts()), str(self.root), str(self.skill)],
                                       capture_output=True, text=True, encoding="utf-8", timeout=10)
                except subprocess.TimeoutExpired:
                    self.fail("the check took more than 10 seconds")
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn(str(path), r.stdout)
                self.assertIn(ADVICE, r.stdout)
                for key in (PROJECT_KEY, ENV_KEY):
                    self.assertNotIn(key, r.stdout + r.stderr)
                path.unlink(missing_ok=True)


class SameFolderTests(ProjectKeyCase):
    def alias(self):
        """The same real folder under another name, without needing administrator rights on Windows."""
        path = self.skill / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.root), str(path))
            self.addCleanup(os.rmdir, path)  # removes only the link
        else:
            path.symlink_to(self.root, target_is_directory=True)
            self.addCleanup(path.unlink)
        return path

    def test_the_skill_folder_cannot_be_the_project_and_no_file_is_read(self):
        self.make()
        (self.root / ".env").write_bytes(FORMS["="])
        cfg, sent = load_config(self.root), len(self.sent)
        out = self.root / "out.mp4"
        for name, skill in (("same", self.root), ("another path", self.root / "src" / ".."), ("link", self.alias())):
            actions = {
                "find_key": lambda: eleven.find_key(self.root, skill),
                "verify": lambda: verify(cfg, skill),
                "master": lambda: mastering.master(cfg, skill, self.root / "in.mp4", out),
            }
            for action, run in actions.items():
                with self.subTest(folder=name, action=action):
                    error = AssertionError("a file was read")
                    with mock.patch.object(Path, "open", side_effect=error), mock.patch("builtins.open", side_effect=error), \
                            self.assertRaises(VoiceError) as e:
                        run()
                    self.assertIn("separate project", str(e.exception))
                    self.assertNotIn(PROJECT_KEY, str(e.exception))
        self.assertEqual((len(self.sent), out.exists()), (sent, False))

    def test_it_stops_if_the_folders_cannot_be_compared(self):
        with self.assertRaisesRegex(VoiceError, "separate project"):
            eleven.find_key(self.root, self.root / "missing")


if __name__ == "__main__":
    unittest.main()
