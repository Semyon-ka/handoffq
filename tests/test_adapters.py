import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handoffq.queue import Queue
from handoffq.runner import Uncertain, run_one

PLAN = '[{"id":"draft","prompt":"Return one line","criteria":"No markup"}]'


class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.q = Queue(Path(tmp.name) / "job.sqlite3")
        self.q.load(PLAN)

    def test_bad_provider_options_do_not_claim_work(self):
        for kwargs in (dict(ollama=True), dict(claude=True, codex=True),
                       dict(codex=True, model="--other"), dict(claude=True, model="a b")):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                run_one(self.q, [], **kwargs)
        self.assertEqual([], self.q.history())

    def test_model_recorded_in_review(self):
        def fake(command, **kwargs):
            self.assertEqual(("--model", "custom", "-"), command[-3:])
            self.assertIn(b'"model":"custom"', kwargs["input"])
            kwargs["stdout"].write(b"ok")

        with patch("handoffq.runner.subprocess.run", side_effect=fake):
            run_one(self.q, [], codex=True, model="custom")
        self.assertEqual(dict(name="codex", model="custom"), self.q.show("draft")["request"]["adapter"])

    def test_claude_extracts_only_final_answer(self):
        def fake(command, **kwargs):
            self.assertEqual(("claude", "--bare", "-p", "--tools", ""), command[:5])
            kwargs["stdout"].write(json.dumps(dict(type="result", is_error=False, subtype="success",
                                                   result="Done", session_id="private")).encode())

        with patch("handoffq.runner.subprocess.run", side_effect=fake):
            run_one(self.q, [], claude=True)
        self.assertEqual("Done", self.q.show("draft")["result"])

    def test_claude_error_blocks_handoff(self):
        def fake(command, **kwargs):
            kwargs["stdout"].write(b'{"type":"result","is_error":true,"result":"partial"}')

        with patch("handoffq.runner.subprocess.run", side_effect=fake), self.assertRaises(Uncertain):
            run_one(self.q, [], claude=True)
        self.assertEqual("uncertain", self.q.show("draft")["state"])

    def test_ollama_chat(self):
        with patch("handoffq.runner.http.client.HTTPConnection") as client:
            conn = client.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({
                "done": True, "done_reason": "stop",
                "message": {"role": "assistant", "content": "Ready"}
            }).encode()
            run_one(self.q, [], ollama=True, model="local:1", timeout=10)
            client.assert_called_once_with("127.0.0.1", 11434, timeout=10)
            method, path, body, _ = conn.request.call_args.args
            self.assertEqual(("POST", "/api/chat"), (method, path))
            self.assertFalse(json.loads(body)["stream"])
            self.assertEqual("local:1", json.loads(body)["model"])
            conn.close.assert_called_once()
            self.assertEqual("Ready", self.q.show("draft")["result"])

    def test_ollama_partial_result_is_held(self):
        with patch("handoffq.runner.http.client.HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"done":true,"done_reason":"length","message":{"role":"assistant","content":"cut"}}'
            with self.assertRaises(Uncertain):
                run_one(self.q, [], ollama=True, model="local")
            self.assertIsNone(self.q.claim("another"))
