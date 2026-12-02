# tests/test_common.py
import os
import unittest
from unittest import mock

from helpers import ProjectCase
from voicelib import common


class HalfWriter:
    """A file that fails after half of the data has been written."""

    def __init__(self, f):
        self.f = f

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.f.close()

    def write(self, data):
        self.f.write(data[: len(data) // 2])
        self.f.flush()
        raise OSError(28, "disk full")


class WriteTests(ProjectCase):
    def test_the_old_contents_survive_if_a_replacement_fails_partway(self):
        path, real = self.root / "voice.ts", os.fdopen
        failures = {
            "while writing": mock.patch.object(common.os, "fdopen", lambda *args: HalfWriter(real(*args))),
            "before it's on the disk": mock.patch.object(common.os, "fsync", side_effect=OSError(5, "disk error")),
            "when replacing": mock.patch.object(common.os, "replace", side_effect=PermissionError(13, "in use")),
        }
        for when, failure in failures.items():
            with self.subTest(when=when):
                path.write_bytes(b"the old contents")
                before = sorted(self.root.iterdir())
                with failure, self.assertRaises(OSError):
                    common.write_atomic(path, b"new contents, which are longer")
                self.assertEqual(path.read_bytes(), b"the old contents")
                self.assertEqual(sorted(self.root.iterdir()), before)


if __name__ == "__main__":
    unittest.main()
