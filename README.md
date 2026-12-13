# handoffq

[![Tests](https://github.com/Semyon-ka/handoffq/actions/workflows/test.yml/badge.svg)](https://github.com/Semyon-ka/handoffq/actions/workflows/test.yml)

**Decide which answer the next agent gets.** Run CLI workers against a local SQLite queue. A dependent task can start only after you approve each input. A timeout leaves the task on hold until you establish what happened.

For example, one worker summarizes changes and another summarizes tests. Both finish, but the first summary misses a timezone change. Return that draft with feedback. The editor receives only the revised summary and the approved test report.

## Try the review board

Download `handoffq.pyz` from the [latest release](https://github.com/Semyon-ka/handoffq/releases/latest). With Python 3.10+ and SQLite, run

```sh
python handoffq.pyz board --demo
```

Open the full local URL from the terminal. The demo uses a temporary database and deterministic answers. It needs no installation, API key or model. Choose **Request changes**, ask for UTC, run the offline worker and approve the revised draft. The editor can now use it.

![Review board showing a draft that omits UTC and a blocked editor](docs/review-board.png)

**Did the handoff make sense?** [Share what worked or where you got stuck](https://github.com/Semyon-ka/handoffq/issues/1). A short comment with your OS and Python version is enough.

## Try it offline

Python 3.10+ with SQLite. The queue has no third-party runtime dependencies. From a checkout, run

```sh
git clone https://github.com/Semyon-ka/handoffq.git
cd handoffq
python -m examples.demo
```

The example launches deterministic local subprocesses, checks their answers and removes its temporary database. It needs no API key. The last two lines should read

```text
5. Export notes as CSV with UTC dates. 3 checks passed, 0 failed.
changes=accepted  checks=accepted  notes=accepted
```

## Review the drafts yourself

Use a fresh directory or pass `--db FILE` before each subcommand. The default is `handoffq.sqlite3` in the current directory. Each `run` takes at most one task. The first two calls can run in separate terminals.

```sh
python -m handoffq load examples/release.json
python -m handoffq run -- python examples/worker.py
python -m handoffq run -- python examples/worker.py
python -m handoffq status
```

```text
TASK                 LANE           STATE       WAITING FOR
changes              default        review
checks               default        review
notes                editor         blocked     changes, checks
```

Run `python -m handoffq review changes`. Choose **r** and enter `Mention UTC`. Then run the commands below. Choose **a** after checking each result. Enter leaves a review pending.

```sh
python -m handoffq run -- python examples/worker.py
python -m handoffq review changes
python -m handoffq review checks
python -m handoffq run --lane editor -- python examples/worker.py
python -m handoffq review notes
python -m handoffq history
```

For a shorter command, install the checkout in a virtual environment with `python -m pip install .`. Replace `python -m handoffq` with `handoffq`. See [the CLI and recovery guide](docs/usage.md) for automation.

Run `python -m handoffq board` to review your own queue in a browser. Use **Refresh** for new results. Keep the printed URL private. Anyone with local access and that URL can see results, approve them and request changes. The board listens on 127.0.0.1. Use Ctrl+C to stop it. Only the temporary demo can run fixture workers or reset its database. Use the CLI to start real workers and resolve uncertain outcomes.

## Use Codex or your own worker

In a trusted Git checkout with an authenticated [Codex CLI](https://developers.openai.com/codex/noninteractive/) that supports the flags below, try one task in a separate database.

```sh
python -m handoffq --db trial.sqlite3 load examples/release.json
python -m handoffq --db trial.sqlite3 run --codex
python -m handoffq --db trial.sqlite3 show changes
```

This opt-in path sends the task to Codex and can consume your account's usage. It invokes `codex exec --sandbox read-only --ephemeral --ignore-user-config -`. The current checkout can be read by the agent. Review the environment, project configuration and data before using it.

For [Claude Code](https://code.claude.com/docs/en/headless) or [Ollama](https://docs.ollama.com/api/chat), select one alternative per run. See [adapter requirements and limitations](docs/usage.md#built-in-adapters).

```sh
python -m handoffq run --claude
python -m handoffq run --ollama --model YOUR_LOCAL_MODEL
```

For other tools, pass a trusted command after `--`. It reads one UTF-8 JSON request from stdin and writes plain text to stdout. See the [example worker](examples/worker.py) and [request format](docs/usage.md#worker-contract).

## Operating boundaries

- Use one local database per plan. Several local processes can claim independent work. There is no daemon, hosted service or automatic retry.
- A receipt ties the result to the complete request and its unique attempt. A stale approval fails even when a new attempt produces identical text.
- The database stores plaintext requests, results and feedback. Keep it outside shared or published trees. Anyone who can write it can change its contents.
- Workers inherit the current environment and directory. Use trusted commands and keep sensitive data out of prompts and feedback. Lanes route tasks without providing access control.
- The queue cannot guarantee exactly-once external effects. [Resolve ambiguous outcomes](docs/usage.md#uncertain-outcomes) before releasing a task.

## Contribute

Run `python -m unittest -v` and `python -m examples.demo` from the checkout. For a bug report include Python version, OS, a synthetic plan and the smallest command sequence that reproduces it. Remove prompts, credentials and private results from logs before sharing.

[MIT license](LICENSE)
