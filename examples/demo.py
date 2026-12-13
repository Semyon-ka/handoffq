"""Exercise real subprocesses and a temporary SQLite database without API access."""

import sys
import tempfile
from pathlib import Path

from handoffq.queue import Queue
from handoffq.runner import run_one

HERE = Path(__file__).parent


def demo(db):
    queue = Queue(db)
    queue.load((HERE / "release.json").read_text(encoding="utf-8"))
    worker = [sys.executable, str(HERE / "worker.py")]

    def run(lane="default"):
        return run_one(queue, worker, lane=lane, worker="fixture")

    def snapshot():
        print("  ".join(f"{r['id']}={r['state']}" for r in queue.status()))

    print("1. Two summaries can start independently.")
    snapshot()
    first, checks = run(), run()
    print("2. Both workers returned. The editor still has no work.")
    if run("editor")["state"] != "idle":
        raise RuntimeError("an unreviewed result escaped")
    snapshot()
    print("3. The first draft missed UTC. Request a revision and accept the tests.")
    if "UTC" in queue.show("changes")["result"]:
        raise RuntimeError("expected an incomplete fixture")
    queue.reject("changes", first["receipt"], "Specify the timezone.")
    queue.accept("checks", checks["receipt"])
    snapshot()
    revision = run()
    if "UTC" not in queue.show("changes")["result"]:
        raise RuntimeError("revision is incomplete")
    queue.accept("changes", revision["receipt"])
    print("4. The revised receipt unlocks the editor.")
    snapshot()
    final = run("editor")
    note = queue.show("notes")["result"].strip()
    if note != "Export notes as CSV with UTC dates. 3 checks passed, 0 failed.":
        raise RuntimeError("unexpected final result")
    queue.accept("notes", final["receipt"])
    print("5.", note)
    snapshot()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        demo(Path(tmp) / "demo.sqlite3")
