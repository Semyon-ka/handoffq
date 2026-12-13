# Using handoffq

## Plans

A plan is a JSON array with 1 to 500 tasks. The order breaks ties among ready tasks in a lane. A dependency may appear later in the file.

```json
[
  {"id":"facts","prompt":"Summarize two fixes.","criteria":"One sentence."},
  {"id":"publish-draft","prompt":"Draft a note from the summary.","criteria":"Keep both fixes.","needs":["facts"],"lane":"editor"}
]
```

IDs and lane names must start with an ASCII letter or digit. They may also contain dots, underscores or hyphens, up to 64 characters total. The default lane is `default`. The default dependency list is empty.

Loading the same plan again keeps all work. A different plan requires a different database. Repeated IDs, cycles, unknown fields, missing dependencies and duplicate work are rejected before insertion. Duplicate work means identical prompt, criteria and dependency set, even across lanes. Give independent reviewers distinct criteria.

## Worker contract

`handoffq run --lane editor --worker writer --timeout 120 -- PROGRAM ARG` selects one ready task from the editor lane. The timeout is optional and measured in seconds. Other ready lanes are left alone. An idle call exits successfully and returns `{"state":"idle","lane":"editor"}`.

A worker reads a single JSON object via stdin. The IDs and hash here are shortened for illustration.

```json
{
  "attempt": "ae12...",
  "worker": "writer",
  "task": {
    "id": "publish-draft",
    "prompt": "Draft a note from the summary.",
    "criteria": "Keep both fixes.",
    "needs": ["facts"],
    "lane": "editor"
  },
  "feedback": null,
  "inputs": {
    "facts": {"result": "Fixes A and B.", "receipt": "d415..."}
  }
}
```

Only approved direct dependencies are included. After rejection, feedback contains the latest change request. Send progress to stderr. Return nonblank UTF-8 text up to 65,536 bytes on stdout and exit zero. The exact text including any trailing newline is recorded. Do not write secrets to either stream.

The worker starts after a short SQLite write transaction commits the claim. Other workers can run concurrently. A successful response enters `review`. For automation, read `handoffq show TASK`, inspect its contents and use the exact receipt from that same response.

```sh
handoffq accept TASK RECEIPT
handoffq reject TASK RECEIPT --reason "Explain which condition failed."
```

These are alternative decisions. A rejection makes the task ready for a new explicit run. An accepted result is final in this database. Use `status --json` for current tasks and `history` for ordered UTC transitions. The receipt is SHA-256 over UTF-8 JSON of the request and result, with sorted keys, compact separators and unescaped Unicode. It detects accidental changes and stale decisions. It does not authenticate the reviewer.

## Uncertain outcomes

A timeout, nonzero process exit, launch error, blank or invalid response leaves the attempt `uncertain`. A hard crash can leave it `running`. Neither state expires. A timeout may leave a descendant process alive. First stop the old worker safely and check its logs or the provider's records. An idle queue does not prove delivery failed.

1. Find the attempt ID with `handoffq show TASK`. For an interrupted attempt still marked `running`, use `handoffq hold TASK ATTEMPT --reason "worker stopped before recording a result"`.
2. If the matching response was recovered, use `handoffq recover TASK ATTEMPT --file answer.txt --evidence "matched provider response ID"`. Review the recovered result normally.
3. Only if you established that the attempt was never delivered, use `handoffq confirm-unsent TASK ATTEMPT --evidence "verified no dispatch in transport log"`. This permits a fresh explicit run.
4. If the outcome remains unknown, leave it on hold. Independent tasks may continue.

Evidence notes record the operator's judgment. The queue does not query any provider. Avoid including private evidence in the note.

Exit codes are 0 for success or idle, 2 for invalid input or a state conflict, 3 for a worker outcome marked uncertain and 130 for an interrupted interactive prompt.
