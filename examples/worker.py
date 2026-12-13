"""Deterministic fixture. The first draft deliberately misses a fact."""

import json
import sys

request = json.load(sys.stdin.buffer)
task = request["task"]["id"]
if task == "changes":
    print("Export notes as CSV" + (" with UTC dates." if request["feedback"] else "."))
elif task == "checks":
    print("3 checks passed, 0 failed.")
elif task == "notes":
    inputs = request["inputs"]
    print(inputs["changes"]["result"].strip(), inputs["checks"]["result"].strip())
else:
    raise SystemExit("unknown example task")
