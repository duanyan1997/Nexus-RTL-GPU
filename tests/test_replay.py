"""Offline controls for the public entry points. No servers or CUDA."""
import copy
import json
import os
from pathlib import Path
import importlib.util
import tempfile
import unittest
from unittest.mock import patch

import replay
from flow import destination, write
from plan7 import plan
from stage8 import route


class ReplayControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = replay.prepare()

    def test_unsupported_modes_stay_unsplit(self):
        p = self.p
        for opts in (dict(offline=False), dict(offline=True, instances=2)):
            candidate, report = plan(p.ll, p.rt, p.case, **opts)
            self.assertIsNone(candidate)
            self.assertEqual(report["route"], "original")

    def test_missing_cycle_is_an_error(self):
        case = copy.deepcopy(self.p.case)
        case["expected"].pop()
        with self.assertRaisesRegex(ValueError, "frame count drift"):
            route(replay.FIXTURE, case, "auto")

    def test_unknown_defined_bit_cannot_pass(self):
        case = copy.deepcopy(self.p.case)
        case["expected_pre"][7]["out0"] = "xxxxxxxx"
        with self.assertRaises(ValueError):
            route(replay.FIXTURE, case, "auto")

    def test_duplicate_intent_preserves_first(self):
        with tempfile.TemporaryDirectory() as folder:
            intent = Path(folder) / "intent.json"
            write(intent, {"job": "one"})
            with self.assertRaises(FileExistsError):
                write(intent, {"job": "two"})
            self.assertEqual(json.loads(intent.read_bytes()), {"job": "one"})

    def test_destination_is_an_alias(self):
        with patch.dict(os.environ, NEXUS_H100_HOST="my-lab"):
            self.assertEqual(destination("nexus-p3-run"), "my-lab")
        with patch.dict(os.environ, NEXUS_H100_HOST="-oProxyCommand=x"):
            with self.assertRaises(ValueError):
                destination("nexus-p3-run")

    @unittest.skipUnless(importlib.util.find_spec("llvmlite"), "install llvmlite for JIT")
    def test_jit_and_wrong_last_bit(self):
        p = copy.deepcopy(self.p)
        replay.replay(p)
        p.case["expected"][-1]["out7"] ^= 1
        with self.assertRaisesRegex(ValueError, "original vs source"):
            replay.replay(p)
