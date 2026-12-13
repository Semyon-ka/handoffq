import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from handoffq.board import Board, server_for
from handoffq.queue import Queue


class BoardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.real = Queue(Path(tmp.name) / "real.db")
        self.real.load('[{"id":"task","prompt":"Describe the patch","criteria":"Use one line"}]')
        self.board = Board(self.real, tmp.name)
        self.http = server_for(self.board)
        thread = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.http.shutdown)

    def call(self, path, data=None, *, auth=True, origin=None, host=None):
        headers = {"Host": host or self.http.host}
        if auth:
            headers["Authorization"] = "Bearer " + self.http.token
        if data is not None:
            headers["Origin"] = origin or ("http://" + self.http.host)
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=5)
        try:
            conn.request("GET" if data is None else "POST", path,
                         None if data is None else json.dumps(data), headers)
            response = conn.getresponse()
            body = response.read()
            self.assertEqual("no-store", response.getheader("Cache-Control"))
            if response.getheader("Content-Type").startswith("application/json"):
                body = json.loads(body)
            return response.status, body
        finally:
            conn.close()

    def test_assets_and_local_access(self):
        for path in ("/", "/board.css", "/board.js"):
            code, body = self.call(path, auth=False)
            self.assertEqual(200, code)
            self.assertNotIn(self.http.token.encode(), body)
        self.assertEqual(403, self.call("/api/board", auth=False)[0])
        self.assertEqual(403, self.call("/api/board", host="other.invalid")[0])
        self.assertEqual(403, self.call("/api/action", {"action": "reset"}, origin="https://other.invalid")[0])
        self.assertEqual(404, self.call("/not-a-file")[0])

    def test_demo_requires_new_receipt_and_does_not_touch_real_queue(self):
        first = self.call("/api/task/changes")[1]["receipt"]
        accept = dict(action="accept", task="changes", receipt=first)
        self.assertEqual(409, self.call("/api/action", dict(accept, action="reject", reason=" "))[0])
        self.assertEqual(200, self.call("/api/action", dict(accept, action="reject", reason="UTC"))[0])
        self.assertEqual(200, self.call("/api/action", dict(action="run", task="changes"))[0])
        self.assertEqual(409, self.call("/api/action", accept)[0])
        revised = self.call("/api/task/changes")[1]
        self.assertIn("UTC", revised["result"])
        self.assertEqual(200, self.call("/api/action", dict(accept, receipt=revised["receipt"]))[0])
        self.assertEqual("ready", self.call("/api/board")[1]["tasks"][-1]["state"])
        self.assertEqual(200, self.call("/api/action", dict(action="reset"))[0])
        self.assertEqual([], self.real.history())

    def test_real_board_only_reviews_existing_results(self):
        self.http.board = Board(self.real)
        self.assertFalse(self.call("/api/board")[1]["demo"])
        for action in ("reset", "run", "confirm-unsent", "shell"):
            self.assertEqual(409, self.call("/api/action", dict(action=action, task="task"))[0])
        token = self.real.claim("worker")["attempt"]
        receipt = self.real.submit("task", token, "answer")
        approve = dict(action="accept", task="task", receipt=receipt)
        self.assertEqual(200, self.call("/api/action", approve)[0])
        self.assertEqual(409, self.call("/api/action", approve)[0])
        self.assertEqual("accepted", self.real.status()[0]["state"])
