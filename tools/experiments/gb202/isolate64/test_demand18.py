"""Run with python3 -IBS test_demand18.py. Uses only the redacted trace."""

import json
import runpy
import unittest
from pathlib import Path

module = runpy.run_path(str(Path(__file__).with_name("demand18.py")))
replay = module["replay"]


def load():
    return json.loads(module["TRACE"].read_text())


class TestDemand18(unittest.TestCase):
    def test_control(self):
        self.assertEqual(replay(load()), {
            "interim_to_body_ns": 115589945,
            "body_to_first_ns": 1056751015,
            "body_to_done_ns": 1639549447,
            "body_to_eof_ns": 1657217922,
            "freeze_samples_from_first_ns": [83329556, 133669481],
            "thaw_samples_from_eof_ns": [5215028268, 5265376821],
            "max_sample_spacing_ns": 53244490,
        })

    def test_gateway(self):
        for name, changes in (
            ("accepted", dict(interval=[1, 9000000000])),
            ("delivered", dict(active=1, completed=0)),
            ("end_gate", dict(admitted=2, completed=2)),
            ("after", dict(unknown=1, completed=0)),
            ("after", dict(pending=1)),
            ("after", dict(revision=1)),
        ):
            with self.subTest(name=name, changes=changes), self.assertRaises(ValueError):
                data = load()
                data["gateway"][name].update(changes)
                replay(data)

    def test_delivery(self):
        for key, value in (("http_status", 503), ("digest_match", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = load()
                data["client"][key] = value
                replay(data)
        for key in ("interim", "done", "eof"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = load()
                data["client_ns"][key] = 0
                replay(data)

    def test_recovery(self):
        for key, value in (("same_generation", False), ("busy", True),
                           ("complete", False), ("clients", 1), ("frozen", 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = load()
                data["engine"]["final"][key] = value
                replay(data)
        for key in ("process", "end_stock", "group"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = load()
                data["identity"][key] = False
                replay(data)

    def test_series(self):
        for index, col, value in ((26, 3, 0), (12, 1, 0), (30, 0, 0)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                data = load()
                data["samples"][index][col] = value
                replay(data)
        with self.assertRaises(ValueError):
            data = load()
            data["samples"].pop()
            replay(data)


if __name__ == "__main__":
    unittest.main()
