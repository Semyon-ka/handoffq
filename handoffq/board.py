"""A loopback review UI. Real workers run only through the separate CLI."""

import json
import secrets
import sqlite3
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from .queue import Queue

ASSETS = files("handoffq").joinpath("static")
STATIC = {"/": ("index.html", "text/html"), "/board.js": ("board.js", "text/javascript"),
          "/board.css": ("board.css", "text/css")}
DEMO = [
    dict(id="changes", lane="writer", prompt="Summarize the CSV export and the change to UTC dates.",
         criteria="Mention both the CSV format and UTC dates. Keep it to one sentence."),
    dict(id="checks", lane="qa", prompt="Summarize the export test run.",
         criteria="Include both pass and failure counts."),
    dict(id="release-notes", lane="editor", needs=["changes", "checks"],
         prompt="Combine the accepted summaries into one release note.",
         criteria="Include the export details and test counts. Use only accepted facts."),
]


def fixture(queue, lane):
    request = queue.claim("offline-example", lane)
    if not request:
        raise ValueError("No demo task is ready in that lane.")
    if lane == "writer":
        result = "Export notes as CSV with UTC dates." if request["feedback"] else "Export notes as CSV."
    elif lane == "qa":
        result = "3 checks passed, 0 failed."
    else:
        result = " ".join(request["inputs"][key]["result"] for key in ("changes", "checks"))
    return queue.submit(request["task"]["id"], request["attempt"], result)


class Board:
    def __init__(self, queue, demo_dir=None):
        self.queue = queue
        self.demo_dir = demo_dir
        self.lock = threading.Lock()
        if demo_dir:
            self.reset()
        else:
            queue.status()

    def reset(self):
        if not self.demo_dir:
            raise ValueError("Only the demo can be reset.")
        queue = Queue(Path(self.demo_dir) / (secrets.token_hex(12) + ".db"))
        queue.load(json.dumps(DEMO))
        queue.accept("checks", fixture(queue, "qa"))
        fixture(queue, "writer")
        self.queue = queue

    def snapshot(self):
        return dict(demo=bool(self.demo_dir), name="Release notes" if self.demo_dir else self.queue.path.name,
                    tasks=self.queue.status(details=True), events=self.queue.history()[-30:])

    def change(self, data):
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        action = data.get("action")
        task = data.get("task")
        receipt = data.get("receipt")
        if action == "accept":
            self.queue.accept(task, receipt)
        elif action == "reject":
            self.queue.reject(task, receipt, data.get("reason"))
        elif self.demo_dir and action == "run":
            lane = next((t["lane"] for t in DEMO if t["id"] == task), None)
            if not lane:
                raise ValueError("Unknown demo task.")
            fixture(self.queue, lane)
        elif self.demo_dir and action == "reset":
            self.reset()
        else:
            raise ValueError("Unsupported action.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self, write):
        if self.headers.get("Host") != self.server.host:
            return self.respond(403, {"error": "Invalid host."})
        path = urlsplit(self.path).path
        if not write and path in STATIC:
            file, mime = STATIC[path]
            return self.respond(200, (ASSETS / file).read_bytes(), mime)
        token = self.headers.get("Authorization", "").encode("latin-1")
        if not secrets.compare_digest(token, b"Bearer " + self.server.token.encode()):
            return self.respond(403, {"error": "Open the full URL printed by handoffq."})
        if write:
            if (self.headers.get("Origin") != "http://" + self.server.host
                    or self.headers.get_content_type() != "application/json"):
                return self.respond(403, {"error": "Local JSON requests only."})
            if path != "/api/action":
                return self.respond(404, {"error": "Unknown route."})
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                return self.respond(413, {"error": "Use a shorter message."})
            data = json.loads(self.rfile.read(size).decode("utf-8"))
        board = self.server.board
        with board.lock:
            if write:
                board.change(data)
                result = {"ok": True}
            elif path == "/api/board":
                result = board.snapshot()
            elif path.startswith("/api/task/"):
                result = board.queue.show(path[len("/api/task/"):])
            else:
                return self.respond(404, {"error": "Unknown route."})
        self.respond(200, result)

    def handle_api(self):
        try:
            self.dispatch(self.command == "POST")
        except (ValueError, sqlite3.Error):
            self.respond(409, {"error": "The task changed or the request was invalid. Refresh and check again."})

    do_GET = do_POST = handle_api


def server_for(board, port=0):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.host = f"127.0.0.1:{http.server_port}"
    http.token = secrets.token_urlsafe(32)
    http.board = board
    return http


def serve(queue, port=0, *, demo=False):
    with tempfile.TemporaryDirectory() as tmp:
        with server_for(Board(queue, tmp if demo else None), port) as http:
            print(f"http://{http.host}/#{http.token}", flush=True)
            print("Keep this URL private. Press Ctrl+C to stop.", flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
