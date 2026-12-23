# SPDX-License-Identifier: MIT
"""In-memory receipts only. No deployment, guest execution or file changes."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline_package as pkg


def digest(raw):
    return sha256(raw).hexdigest()


def example(race=None):
    frames = {"template": b"i"*1413, "first": b"d"*221, "second": b"d"*221}
    if race:
        frames[race] = b"r"*1413
        if race == "first":
            frames["second"] = frames["template"]
    kit = {"burst137": b"binary", "parent.py": b"parent", "verify.py": b"validator"}
    items = {}

    def add(key, mode, owner, links=1, raw=None):
        items[key] = [9, 100 + len(items), mode, owner, 58421, links,
                      len(raw or b""), 50, 60, digest(raw) if raw is not None else None]

    add(".", 0o40710, 0, 4)
    add("worker25", 0o40550, 0, 2)
    add("w25data", 0o40700, 58421, 3)
    add("w25data/pair", 0o40700, 58421, 2)
    for name, raw in kit.items():
        add("worker25/" + name, 0o100550 if name == "burst137" else 0o100440, 0, raw=raw)
    for name, raw in frames.items():
        add("w25data/pair/" + name, 0o100600, 58421, raw=raw)
        if name != "second" or race != "first":
            add("w25data/pair/" + name + ".lock", 0o100600, 58421, raw=b"")
    proof = dict(rc=3 if race else 0, operation="example", generation="a"*32, binding="b"*64,
                 evidence="c"*64, restored=True, clear=True, gone=True,
                 group_empty=True, slot_released=True,
                 frames={name: digest(raw) for name, raw in frames.items()})
    sent = dict(parent=[9, 1], root=items["."][:9], kit=items["worker25"][:9],
                data=items["w25data"][:5]+[2, 0, 20, 30],
                inventory={name: items["worker25/"+name][:9] for name in kit})
    return items, dict(spec={name: [len(raw), digest(raw)] for name, raw in kit.items()},
                       sent=sent, proof=proof)


class OfflinePackage(unittest.TestCase):
    def test_exact_inventory(self):
        items, seal = example()
        self.assertEqual(pkg._proof(seal["proof"]), seal["proof"])
        self.assertEqual(pkg._validate(items, seal), 1855)
        for name, row in items.items():
            self.assertEqual(pkg._owned(name, seal["spec"]), row[9] is not None)
        pkg._content("w25data/pair/first", b"d"*221, seal)
        pkg._content("w25data/pair/second.lock", b"", seal)
        for name in ("first", "template.lock"):
            with self.assertRaises(ValueError):
                pkg._content("w25data/pair/"+name, b"wrong", seal)

    def test_confirmed_race_exit(self):
        for arm, length in (("first", 4239), ("second", 3047)):
            items, seal = example(arm)
            self.assertEqual(pkg._proof(seal["proof"]), seal["proof"])
            self.assertEqual(pkg._validate(items, seal), length)
            with self.assertRaises(ValueError):
                pkg._proof(dict(seal["proof"], rc=0))
            lock = "w25data/pair/second.lock"
            if arm == "first":
                items[lock] = items["w25data/pair/first.lock"].copy()
                items[lock][1] += 100
            else:
                del items[lock]
            with self.assertRaises(ValueError):
                pkg._validate(items, seal)

    def test_unknown_or_partial(self):
        items, seal = example()
        for name in items:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                pkg._validate({k: v for k, v in items.items() if k != name}, seal)
        for name in ("result.json", "STOP", "worker25/other", "w25data1",
                     "w25data/pair/../outside", "w25data/template"):
            self.assertFalse(pkg._owned(name, seal["spec"]))
            with self.subTest(extra=name), self.assertRaises(ValueError):
                pkg._validate(dict(items, **{name: items["worker25"]}), seal)

    def test_changed_metadata(self):
        items, seal = example()
        for name, index, changed in (
            (".", 1, 200), ("worker25", 2, 0o40750), ("worker25/parent.py", 2, 0o100640),
            ("worker25/burst137", 9, "a"*64), ("w25data", 5, 2), ("w25data/pair", 3, 0),
            ("w25data/pair/first", 1, items["w25data/pair/second"][1]),
            ("w25data/pair/first", 2, 0o120777), ("w25data/pair/second", 6, 4097),
            ("w25data/pair/second", 6, 0), ("w25data/pair/first", 9, "f"*64),
            ("w25data/pair/first.lock", 5, 2), ("w25data/pair/first.lock", 6, 1),
            ("w25data/pair/template.lock", 9, "f"*64)):
            data = deepcopy(items)
            data[name][index] = changed
            with self.subTest(name=name, index=index), self.assertRaises(ValueError):
                pkg._validate(data, seal)

    def test_no_unknown_disposition(self):
        proof = example()[1]["proof"]
        for key in ("restored", "gone", "clear", "group_empty", "slot_released"):
            for value in (False, None, 1):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    pkg._proof(dict(proof, **{key: value}))
        for invalid in (dict(rc=3), dict(rc=False), dict(rc=1), dict(rc=None),
                        dict(evidence=None), dict(frames=None), dict(frames={}),
                        dict(frames=dict(proof["frames"], template=""))):
            with self.assertRaises(ValueError):
                pkg._proof(dict(proof, **invalid))

    def test_reject_stale_sources(self):
        for adapt in (pkg.adapt_delivery, pkg.adapt_retire):
            with self.assertRaises(ValueError):
                adapt("unknown version")


if __name__ == "__main__":
    unittest.main()
