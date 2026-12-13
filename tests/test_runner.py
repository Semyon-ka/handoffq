import json
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from handoffq.queue import Queue
from handoffq.runner import Uncertain, run_one

PLAN = '[{"id":"task","prompt":"Describe the patch","criteria":"Use one line"}]'


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.q = Queue(Path(tmp.name) / "job.sqlite3")
        self.q.load(PLAN)

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "handoffq", "--db", str(self.q.path), *args],
            capture_output=True, text=True, timeout=30,
        )

    def test_six_cli_processes_one_invocation(self):
        log = self.q.path.with_name("calls.txt")
        script = (
            "import sys, time; time.sleep(0.1); "
            "open(sys.argv[1],'a').write('called\\n'); print('result')"
        )
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = [pool.submit(self.cli, "run", "--worker", f"w{i}", "--",
                                sys.executable, "-c", script, str(log)) for i in range(6)]
        outputs = [j.result() for j in jobs]
        for output in outputs:
            self.assertEqual(0, output.returncode, output.stderr)
        states = [json.loads(o.stdout)["state"] for o in outputs]
        self.assertEqual(1, states.count("review"))
        self.assertEqual(5, states.count("idle"))
        self.assertEqual(["called"], log.read_text().splitlines())

    def test_failure_after_side_effect_is_not_replayed(self):
        log = self.q.path.with_name("side-effect.txt")
        command = [sys.executable, "-c",
                   "import sys; open(sys.argv[1],'a').write('x'); sys.exit(7)", str(log)]
        first = self.cli("run", "--", *command)
        self.assertEqual(3, first.returncode)
        self.assertIn("uncertain", first.stderr)
        retry = self.cli("run", "--", *command)
        self.assertEqual("idle", json.loads(retry.stdout)["state"])
        self.assertEqual("x", log.read_text())
        token = self.q.show("task")["id"]
        recovered = self.cli("recover", "task", token, "--file", str(log),
                             "--evidence", "matched attempt")
        self.assertEqual(0, recovered.returncode, recovered.stderr)
        review = json.loads(recovered.stdout)
        self.assertEqual("review", review["state"])
        accepted = self.cli("accept", "task", review["receipt"])
        self.assertEqual("accepted", json.loads(accepted.stdout)["state"])

    def test_timeout_does_not_unlock_task(self):
        with self.assertRaises(Uncertain):
            run_one(self.q, [sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.1)
        self.assertEqual("uncertain", self.q.show("task")["state"])
        self.assertIsNone(self.q.claim("another"))

    def test_invalid_output_held_for_inspection(self):
        for i, body in enumerate(("pass", "print('   ')", "print('z'*65537)",
                                  "import sys;sys.stdout.buffer.write(bytes([255]))")):
            with self.subTest(body=body):
                q = Queue(self.q.path.with_name(f"bad{i}.db"))
                q.load(PLAN)
                with self.assertRaises(Uncertain):
                    run_one(q, [sys.executable, "-c", body])
                self.assertEqual("uncertain", q.show("task")["state"])

    def test_bad_arguments_leave_task_ready(self):
        for argv in [("run",), ("run", "--timeout", "0", "--", "python"),
                     ("run", "--codex", "--", "python")]:
            self.assertEqual(2, self.cli(*argv).returncode)
        self.assertEqual("ready", self.q.status()[0]["state"])

    def test_utf8_through_process(self):
        code = ("import json,sys; req=json.load(sys.stdin.buffer); "
                "sys.stdout.buffer.write(('ok '+req['task']['id']+' '+chr(9731)).encode())")
        run_one(self.q, [sys.executable, "-c", code])
        self.assertEqual("ok task \u2603", self.q.show("task")["result"])

    def test_codex_contract_without_network(self):
        def fake(command, **kwargs):
            self.assertEqual(["codex", "exec", "--sandbox", "read-only", "--ephemeral",
                              "--ignore-user-config", "-"], list(command))
            self.assertFalse(kwargs["shell"])
            self.assertIn(b'"prompt":"Describe the patch"', kwargs["input"])
            kwargs["stdout"].write(b"A mock answer")

        with patch("handoffq.runner.subprocess.run", side_effect=fake):
            run_one(self.q, [], worker="codex", codex=True)
        self.assertEqual("A mock answer", self.q.show("task")["result"])

    def test_cli_inspect_reject_and_history(self):
        cmd = ("run", "--", sys.executable, "-c", "print('draft')")
        self.assertEqual(0, self.cli(*cmd).returncode)
        info = json.loads(self.cli("show", "task").stdout)
        self.assertEqual("draft", info["result"].strip())
        self.assertEqual(2, self.cli("accept", "task", "stale").returncode)
        reject = self.cli("reject", "task", info["receipt"], "--reason", "revise")
        self.assertEqual("ready", json.loads(reject.stdout)["state"])
        self.assertEqual("rejected", json.loads(self.cli("history").stdout)[-1]["state"])

    def test_interactive_review_defaults_to_pending(self):
        token = self.q.claim("tester")["attempt"]
        self.q.submit("task", token, "check me")
        command = [sys.executable, "-m", "handoffq", "--db", str(self.q.path), "review", "task"]
        for answer, expected in [("\n", "review"), ("a\n", "accepted")]:
            output = subprocess.run(command, input=answer, text=True, capture_output=True, timeout=15)
            self.assertEqual(0, output.returncode, output.stderr)
            self.assertIn("check me", output.stdout)
            self.assertEqual(expected, self.q.show("task")["state"])
