import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from handoffq.plan import parse
from handoffq.queue import Queue


def job(name, **options):
    return {"id": name, "prompt": f"write {name}", "criteria": "one line", **options}


class PlanTests(unittest.TestCase):
    def test_bad_graphs_and_fields(self):
        for plan in (
            {}, [], [None], [job("bad id")], [job("x", criteria=" ")],
            [job("x", lane="../other")], [job("x", command="echo")],
            [job("x", needs=["x"])], [job("x", needs=["y"]), job("y", needs=["x"])],
            [job("x", needs=["missing"])], [job("x"), job("x")],
            [job("x", needs="y")], [job("x"), job("y", needs=["x", "x"])],
            [job("x"), job("y", prompt="write x", lane="second")],
        ):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                parse(json.dumps(plan))

    def test_repeated_field_is_not_silently_overwritten(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            parse('[{"id":"a","id":"b","prompt":"z","criteria":"ok"}]')

    def test_invalid_load_creates_no_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = Queue(Path(tmp) / "empty.db")
            with self.assertRaises(ValueError):
                q.load(json.dumps([job("ok"), job("bad", needs=["absent"])]))
            self.assertFalse(q.path.exists())


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.q = Queue(Path(tmp.name) / "tasks with # and %.db")
        self.raw = json.dumps([job("end", needs=["a", "b"], lane="final"), job("a"), job("b")])
        self.plan = self.q.load(self.raw)

    def complete(self, output="answer"):
        request = self.q.claim("tester")
        name = request["task"]["id"]
        return self.q.submit(name, request["attempt"], output)

    def test_reload_does_not_repeat_work(self):
        receipt = self.complete()
        self.assertEqual(self.plan, self.q.load(self.raw))
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.q.load(json.dumps([job("new")]))
        self.assertEqual(receipt, self.q.show("a")["receipt"])
        self.assertEqual("b", self.q.claim("next")["task"]["id"])

    def test_only_accepted_dependencies_cross_lanes(self):
        a, b = self.complete("one"), self.complete("two")
        self.assertIsNone(self.q.claim("editor", "final"))
        self.q.accept("a", a)
        self.assertEqual(["b"], self.q.status()[0]["waiting"])
        self.assertIsNone(self.q.claim("editor", "final"))
        self.q.accept("b", b)
        self.assertIsNone(self.q.claim("other"))
        task = self.q.claim("editor", "final")
        self.assertEqual({"a": {"result": "one", "receipt": a},
                          "b": {"result": "two", "receipt": b}}, task["inputs"])

    def test_stale_review_and_repeated_actions_fail(self):
        first = self.complete()
        self.q.reject("a", first, "fix spelling")
        second = self.complete()
        self.assertEqual("fix spelling", self.q.show("a")["request"]["feedback"])
        self.assertNotEqual(first, second)
        for invalid in [first, second[:12], None]:
            with self.assertRaises(ValueError):
                self.q.accept("a", invalid)
        self.q.accept("a", second)
        with self.assertRaises(ValueError):
            self.q.reject("a", second, "too late")
        self.assertEqual(["running", "review", "rejected", "running", "review", "accepted"],
                         [e["state"] for e in self.q.history()])

    def test_restart_never_reclaims_a_running_or_uncertain_task(self):
        token = self.q.claim("old")["attempt"]
        q = Queue(self.q.path)
        self.assertEqual("b", q.claim("independent")["task"]["id"])
        self.assertIsNone(q.claim("new"))
        q.hold("a", token, "lost connection")
        self.assertIsNone(Queue(q.path).claim("new"))
        with self.assertRaises(ValueError):
            q.submit("a", token, "late reply")
        receipt = q.recover("a", token, "verified reply", "provider response 17")
        self.assertEqual("review", q.show("a")["state"])
        q.accept("a", receipt)

    def test_unsent_requires_attempt_and_evidence_and_preserves_feedback(self):
        self.q.reject("a", self.complete(), "shorter")
        token = self.q.claim("old")["attempt"]
        with self.assertRaises(ValueError):
            self.q.confirm_unsent("a", token, "no hold")
        self.q.hold("a", token, "lost")
        for key, evidence in [(token, " "), ("stale", "not sent")]:
            with self.assertRaises(ValueError):
                self.q.confirm_unsent("a", key, evidence)
        self.q.confirm_unsent("a", token, "operator evidence stays local")
        new = self.q.claim("new")
        self.assertNotEqual(token, new["attempt"])
        self.assertEqual("shorter", new["feedback"])
        self.assertNotIn("operator evidence", str(new))
        with self.assertRaises(ValueError):
            self.q.submit("a", token, "late reply")

    def test_corruption_stops_review_and_handoff(self):
        a, b = self.complete(), self.complete()
        self.q.accept("a", a)
        with closing(sqlite3.connect(self.q.path)) as db:
            with db:
                db.execute("UPDATE attempts SET result='altered'")
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                self.q.accept("b", b)
            with db:
                db.execute("UPDATE attempts SET result='answer' WHERE task='b'")
        self.q.accept("b", b)
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            self.q.claim("editor", "final")
        self.assertEqual("ready", self.q.status()[0]["state"])

    def test_only_direct_inputs_are_passed(self):
        q = Queue(self.q.path.with_name("chain.db"))
        q.load(json.dumps([job("one"), job("two", needs=["one"]), job("three", needs=["two"])]))
        for name in ("one", "two"):
            token = q.claim("worker")["attempt"]
            q.accept(name, q.submit(name, token, "done"))
        self.assertEqual(["two"], list(q.claim("worker")["inputs"]))
