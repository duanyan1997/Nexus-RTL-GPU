"""Small CPU checks for the exact code used by the H100 submission path."""
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import unittest

import demo
from stage8 import route
from verify4 import archive, manifest, sha


class DemoGuards(unittest.TestCase):
    def test_pin_and_input_contract(self):
        demo.preflight()

    def test_changed_payload_rejected(self):
        tag = f"{sha(b'abc')}  device.ptx\n".encode()
        self.assertEqual(manifest({"device.ptx": b"abc"}, tag), {"device.ptx"})
        with self.assertRaises(AssertionError):
            manifest({"device.ptx": b"ab"}, tag)

    def test_duplicate_member_rejected(self):
        tmp = io.BytesIO()
        with tarfile.open(fileobj=tmp, mode="w:gz") as tar:
            tar.addfile(tarfile.TarInfo("runtime.json"))
            tar.addfile(tarfile.TarInfo("runtime.json"))
        tmp.seek(0)
        with self.assertRaises(AssertionError):
            archive(tmp)

    def test_invalid_backend(self):
        with self.assertRaises(ValueError):
            route(Path("."), {}, "unknown")

    def test_resume_cannot_launch_a_second_job(self):
        result = subprocess.run(
            [sys.executable, "-B", demo.P8 / "flow8.py", "--work", "/unused",
             "--resume", "--run", "nexus-p3-invalid"],
            capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("only new submissions", result.stderr)
