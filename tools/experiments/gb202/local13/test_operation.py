"""Only temporary messages, receipts and issues. No dispatch or live operation."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
adapt = runpy.run_path(str(HERE/"operation.py"))

SEAL = "a"*64
CREATED = "2026-12-21T00:00:00Z"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(data, name):
    ns = {"__name__": "_offline", "__file__": str(HERE/name)}
    exec(compile(data, name, "exec"), ns)
    return ns


def write(p, raw):
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with p.open("xb") as f:
        f.write(raw)
    return dict(path=str(p), sha256=digest(raw))


def save(p, data):
    return write(p, peer["canonical"](data))


class Operation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = self.home = Path(tmp.name).resolve()
        self.inbox = home/"queues/sol/inbox"
        (self.inbox.parent/"processed").mkdir(parents=True)
        self.task = auth["TASK"]
        self.reply = ctrl["REPLY"]
        self.event = auth["PAIR"]+"-ACCEPT-EXAMPLE"
        self.other = "NEURO-OTHER-20261221"
        self.link = "b"*40 + ":docs/independent.md"
        self.proposal, _ = self.message(self.reply, self.task, SEAL, sender="sol",
                                        recipient="astra", parent=auth["PAIR"])
        self.accept, _ = self.message(self.event, self.task,
                "ACCEPT LOCAL13 GPU0 T-C SHA256 "+SEAL, parent=self.reply)
        for state in ("received", "started"):
            save(home/"receipts"/self.event/("sol-"+state+".json"), dict(
                schema="friday.team.peer-receipt.v1", event_id=self.event, task_id=self.task,
                attempt=1, participant="sol", state=state, created_at=CREATED, note=None))
        save(home/"state/leadership.json", dict(
            schema="friday.team.leadership-state.v1", epoch=5, active_lead="kimi"))
        self.stamp = self.accept.stat().st_mtime_ns

    def message(self, event, task, text, kind="CONTROL", sender="astra", recipient="sol",
                parent=None, epoch=5, directory="inbox"):
        payload = self.home/"briefs"/(event+".md")
        ref = write(payload, text.encode())
        m = save(self.home/"messages"/(event+".json"), dict(
            schema="friday.team.peer-message.v1", sender=sender, recipient=recipient,
            event_id=event, task_id=task, attempt=1, authority_epoch=epoch, kind=kind,
            created_at=CREATED, ref=ref, reply_to=parent))
        p = self.home/"queues"/recipient/directory/(event+".json")
        save(p, dict(schema="friday.team.peer-queue-ref.v1", event_id=event,
                     recipient=recipient, message=m))
        return p, payload

    def verify(self):
        return auth["_verify"](peer, self.home, self.event, SEAL, self.reply)

    def extra(self, kind="REVIEW", body=None, delta=1, task=None, **kw):
        task = task or self.other
        verb = "REVIEW" if kind == "REVIEW" else "WORK"
        if body is None:
            body = f"INDEPENDENT {verb} {task} R1 {self.link}\n"
        pair = self.message("ASTRA-SOL-"+task+"-R1", task, body, kind, **kw)
        os.utime(pair[0], ns=(self.stamp+delta,)*2)
        return pair

    def test_both_queues_and_ties(self):
        before = self.verify()
        for kind in ("REVIEW", "CONTROL"):
            for folder in ("inbox", "processed"):
                for delta in (0, 1000000):
                    with self.subTest(kind=kind, folder=folder, delta=delta):
                        p, q = self.extra(kind, directory=folder, delta=delta)
                        with self.assertRaises(RuntimeError):
                            old["_last"](self.home, self.event, self.accept)
                        self.assertEqual(self.verify(), before)
                        for f in (p, q, self.home/"messages"/p.name):
                            f.unlink()

    def withdrawal(self, root, body=None, delta=0, **kw):
        sha = digest((self.home/"messages"/root.name).read_bytes())
        text = f"INDEPENDENT STOP {self.other} R1 {sha}"
        p, q = self.message(root.stem+"-STOP1", self.other, text if body is None else body,
                            parent=root.stem, **kw)
        os.utime(p, ns=(self.stamp+delta,)*2)
        return p, q

    def test_scoped_withdrawal(self):
        before = self.verify()
        for kind in ("REVIEW", "CONTROL"):
            for folder in ("inbox", "processed"):
                for delta in (0, 1000000):
                    with self.subTest(kind=kind, folder=folder, delta=delta):
                        root = self.extra(kind, directory="processed", delta=-1000000)
                        stop = self.withdrawal(root[0], directory=folder, delta=delta)
                        self.assertEqual(self.verify(), before)
                        for pair in (root, stop):
                            for f in (*pair, self.home/"messages"/pair[0].name):
                                f.unlink()

    def test_stop_must_be_exact(self):
        root, _ = self.extra(delta=-1000000)
        p, q = self.withdrawal(root)
        line = q.read_text()
        for text in ("STOP", "STOP only the side request", line+"\nSTOP", line+"\n\n",
                     line.replace("R1", "R2"), line.replace(self.other, self.task),
                     line[:-64]+"0"*64):
            with self.subTest(text=text):
                for f in (p, q, self.home/"messages"/p.name):
                    f.unlink()
                p, q = self.withdrawal(root, body=text)
                with self.assertRaises(RuntimeError):
                    self.verify()

    def test_stop_checks_original(self):
        root, brief = self.extra(delta=-1000000)
        self.withdrawal(root)
        self.verify()
        brief.write_text("changed")
        with self.assertRaises(RuntimeError):
            self.verify()
        root.unlink()
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_stop_wrong_author_epoch_or_kind(self):
        root, _ = self.extra(delta=-1000000)
        for case in (dict(sender="kimi"), dict(epoch=6), dict(kind="CANCEL"), dict(kind="REVIEW")):
            with self.subTest(case=case):
                p, q = self.withdrawal(root, **case)
                with self.assertRaises(RuntimeError):
                    self.verify()
                for f in (p, q, self.home/"messages"/p.name):
                    f.unlink()

    def test_stop_cannot_reclassify_free_text(self):
        root, _ = self.extra(kind="CONTROL", body="ordinary message", delta=-1000000)
        self.withdrawal(root)
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_scoped_stop_does_not_mask_operational_stop(self):
        root, _ = self.extra(kind="CONTROL")
        self.withdrawal(root)
        self.verify()
        write(self.home/"stop-requests"/(self.task+"--1.json"), b"{}")
        with self.assertRaisesRegex(RuntimeError, "stop"):
            self.verify()

    def test_recall(self):
        for case in [dict(task=self.task), dict(parent=self.reply), dict(parent=self.event),
                     dict(epoch=6), dict(kind="CANCEL"), dict(body="STOP"),
                     dict(kind="CONTROL", body="Сол, останови LOCAL13"),
                     dict(kind="CONTROL", body="REVOKE", directory="processed", delta=0),
                     dict(body=f"INDEPENDENT REVIEW {self.other} R1 {self.link}\nSTOP"),
                     dict(body=f"INDEPENDENT REVIEW {self.other} R2 {self.link}"),
                     dict(body=f"INDEPENDENT REVIEW {self.other} R1 "+"b"*40+":docs/../x.md")]:
            with self.subTest(case=case):
                p, q = self.extra(**case)
                with self.assertRaises(RuntimeError):
                    self.verify()
                for f in (p, q, self.home/"messages"/p.name):
                    f.unlink()

    def test_bad_digest(self):
        p, q = self.extra()
        self.verify()
        q.write_text("changed")
        with self.assertRaises(RuntimeError):
            self.verify()
        p.write_text("{}")
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_explicit_stop(self):
        self.extra()
        write(self.home/"stop-requests"/(self.task+"--1.json"), b"{}")
        with self.assertRaisesRegex(RuntimeError, "stop"):
            self.verify()

    def test_epoch(self):
        (self.home/"state/leadership.json").write_text(json.dumps(dict(
            schema="friday.team.leadership-state.v1", epoch=6, active_lead="kimi")))
        with self.assertRaisesRegex(RuntimeError, "epoch"):
            self.verify()

    def test_sibling_acceptance(self):
        p, _ = self.message(self.event+"-REPLACEMENT", self.task, "ACCEPT", parent=self.reply)
        os.utime(p, ns=(self.stamp,)*2)
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_one_spend(self):
        base = self.home/"briefs"
        def take(d, key, event):
            d.mkdir()
            return ctrl["reserve"](d, d/"issue", key, event, SEAL, save,
                                   dict(ref=dict(path=str(base/"proposal.md"))))

        slot = take(base/"a", "1"*64, self.event)
        os.link(*slot)
        with self.assertRaisesRegex(AssertionError, "reconcile"):
            take(base/"b", "2"*64, self.event+"-NEXT")
        lock = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            ctrl["finish"](slot, lock)
        finally:
            os.close(lock)
        for key in ("1"*64, "2"*64):
            with self.assertRaises(FileExistsError):
                take(base/("sibling"+key[0]), key, self.event)
        with self.assertRaises(AssertionError):
            take(self.home/"c", "1"*64, self.event)
        take(base/"d", "2"*64, self.event+"-NEXT")
        self.assertFalse((base/"b/issue").exists())

    def test_generated_issuance_order(self):
        code = units["control.py"].decode()
        order = ["assert auth == received", "slot = reserve(", 'request["metrics"] =',
                 "os.link(*slot)", 'with session["window"](', 'assert session["check"](final)',
                 'save(folder/"result.json"', "finish(slot, lock)"]
        start = code.index("def run(")
        for marker in order:
            start = code.index(marker, start) + len(marker)
        for retained in ('clock()-origin < 300*NS', 'private/"CANCEL"', 'folder/"cancel-request.json"'):
            self.assertIn(retained, code)
        self.assertIn('return state[:2]', units["authority.py"].decode())

    def test_scoped_history(self):
        # Extract only read-only functions from the pinned offline archive.
        # The operator entry point, transport, wakeups and dispatch never run.
        import ast
        import stat
        from unittest.mock import patch
        src = ctrl["read"](operator, ctrl["OP"]).decode()
        wanted = {"sha", "raw", "load", "history_scope"}
        funcs = [ast.get_source_segment(src, n) for n in ast.parse(src).body
                 if isinstance(n, ast.FunctionDef) and n.name in wanted]
        directory = operator.parent
        ns = dict(D=directory, E="ASTRA-SOL-NEURO-AUTO-20261218-R1-", P=Path,
                  stat=stat, os=os, json=json, hashlib=hashlib)
        exec("\n".join(funcs), ns)
        key = digest(b"isolated-non-authority")
        args = (self.event, key)
        legacy = ns["history_scope"]
        legacy(*args)
        scoped = ctrl["scoped_history"](operator, ns)
        scoped(*args)
        real = os.listdir

        extra = self.home/"bc55-unrelated"
        extra.mkdir()
        (extra/"bundle").mkdir()

        def sibling(directory_name):
            return real(directory_name) + ([extra.name] if directory_name == directory else [])

        original = Path.__truediv__

        def redirect(base, name):
            if base == directory and name == extra.name:
                return extra
            return original(base, name)

        with patch.object(os, "listdir", sibling), patch.object(Path, "__truediv__", redirect):
            with self.assertRaises(AssertionError):
                legacy(*args)
            scoped(*args)
            save(extra/"request.json", {})
            with self.assertRaises(AssertionError):
                scoped(*args)

        exists = os.path.lexists
        for p in (directory/"CANCEL", directory/("bc55-"+key[:24])):
            with patch.object(os.path, "lexists", lambda x: x == p or exists(x)):
                with self.assertRaises(AssertionError):
                    scoped(*args)
        def changed(*args):
            raise ValueError("unverified")

        with patch.dict(scoped.__globals__, raw=changed):
            with self.assertRaisesRegex(ValueError, "unverified"):
                scoped(*args)

    def test_never_reseal(self):
        for changed in [dict(source, **{"manifest.json": b"old"}), units,
                        dict(source, **{"guest.py": b"unbound"}),
                        dict(source, **{"control.py": b"changed"})]:
            with self.assertRaises(ValueError):
                adapt["prepare"](changed)


if __name__ == "__main__":
    assert __debug__ and sys.flags.isolated and sys.flags.dont_write_bytecode
    bundle, peer_file, operator = map(Path, sys.argv[1:])
    os.umask(0o077)
    data = peer_file.read_bytes()
    assert digest(data) == "104129cc9eeb5c0aa1323c783a675868836819d3e8975543e032827f283ebca1"
    peer = load(data, "peer.py")
    source = {n:(bundle/n).read_bytes() for n in ("authority.py","control.py")}
    units = adapt["prepare"](source)
    old = load(source["authority.py"], "old.py")
    auth = load(units["authority.py"], "authority.py")
    ctrl = load(units["control.py"], "control.py")
    assert auth["CHARTER"] == digest((HERE.parents[3]/"AGENTS.md").read_bytes())
    unittest.main(argv=[sys.argv[0]])
