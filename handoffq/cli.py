"""Terminal and JSON interface."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .queue import Queue
from .runner import Uncertain, run_one


def parser():
    root = argparse.ArgumentParser(prog="handoffq", description="Review results before dependent work runs.")
    root.add_argument("--db", default="handoffq.sqlite3", help="local database (one plan per file)")
    commands = root.add_subparsers(dest="action", required=True)
    board = commands.add_parser("board", help="start a local review board")
    board.add_argument("--demo", action="store_true", help="try a temporary queue with offline fixtures")
    board.add_argument("--port", type=int, default=0, help="loopback port (default: auto-select)")
    load = commands.add_parser("load", help="validate and import a JSON plan")
    load.add_argument("plan", type=Path)
    status = commands.add_parser("status", help="show current states and blockers")
    status.add_argument("--json", action="store_true")
    commands.add_parser("history", help="print the transition log as JSON")
    run = commands.add_parser("run", help="claim at most one ready task and invoke a CLI")
    run.add_argument("--worker", help="worker label for the audit log")
    run.add_argument("--lane", default="default", help="only run tasks assigned to this lane")
    run.add_argument("--timeout", type=int, help="seconds before marking the outcome uncertain")
    adapters = run.add_mutually_exclusive_group()
    adapters.add_argument("--codex", action="store_true", help="use Codex CLI in read-only mode")
    adapters.add_argument("--claude", action="store_true", help="use Claude Code in bare print mode")
    adapters.add_argument("--ollama", action="store_true", help="use the loopback Ollama chat API")
    run.add_argument("--model", help="model ID for a built-in adapter (required for Ollama)")
    run.add_argument("command", nargs=argparse.REMAINDER, help="-- PROGRAM [ARGS...]")
    for action, help_text in (
        ("show", "inspect the latest request and result"),
        ("review", "interactively review the exact result shown"),
        ("accept", "approve the current receipt"),
        ("reject", "return a result for changes"),
        ("hold", "mark an interrupted running attempt uncertain"),
        ("recover", "submit a verified response recovered from an uncertain attempt"),
        ("confirm-unsent", "release a task only after verifying it was never delivered"),
    ):
        cmd = commands.add_parser(action, help=help_text)
        cmd.add_argument("task")
        if action in ("accept", "reject"):
            cmd.add_argument("receipt", help="full SHA-256 from show")
        if action in ("hold", "recover", "confirm-unsent"):
            cmd.add_argument("attempt", help="current attempt ID from show")
        if action in ("hold", "reject"):
            cmd.add_argument("--reason", required=True)
        if action in ("recover", "confirm-unsent"):
            cmd.add_argument("--evidence", required=True, help="how you verified the outcome")
        if action == "recover":
            cmd.add_argument("--file", type=Path, required=True, help="recovered UTF-8 output")
    return root


def dispatch(args):
    q = Queue(args.db)
    action = args.action
    if action == "board":
        from .board import serve
        serve(q, args.port, demo=args.demo)
        return None
    if action == "load":
        return {"plan_sha256": q.load(args.plan.read_text(encoding="utf-8-sig"))}
    if action == "status":
        rows = q.status()
        if args.json:
            return rows
        print(f"{'TASK':<20} {'LANE':<14} {'STATE':<11} WAITING FOR")
        for r in rows:
            print(f"{r['id']:<20} {r['lane']:<14} {r['state']:<11} {', '.join(r['waiting'])}")
        return None
    if action == "history":
        return q.history()
    if action == "run":
        argv = args.command
        if argv[:1] == ["--"]:
            argv = argv[1:]
        return run_one(q, argv, worker=args.worker, lane=args.lane, timeout=args.timeout,
                       codex=args.codex, claude=args.claude, ollama=args.ollama, model=args.model)
    if action == "show":
        return q.show(args.task)
    if action == "review":
        row = q.show(args.task)
        if row["state"] != "review":
            raise ValueError("this task has no pending review")
        print(json.dumps(row, indent=2, ensure_ascii=False))
        decision = input("Accept [a], request changes [r], or leave pending [Enter]? ").strip()
        if decision == "a":
            q.accept(args.task, row["receipt"])
        elif decision == "r":
            q.reject(args.task, row["receipt"], input("Feedback for next worker: "))
    elif action == "accept":
        q.accept(args.task, args.receipt)
    elif action == "reject":
        q.reject(args.task, args.receipt, args.reason)
    elif action == "hold":
        q.hold(args.task, args.attempt, args.reason)
    elif action == "confirm-unsent":
        q.confirm_unsent(args.task, args.attempt, args.evidence)
    elif action == "recover":
        q.recover(args.task, args.attempt, args.file.read_bytes().decode("utf-8"), args.evidence)
    return next(row for row in q.status() if row["id"] == args.task)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        data = dispatch(args)
        if data is not None:
            print(json.dumps(data, indent=2, ensure_ascii=not sys.stdout.isatty()))
    except (EOFError, KeyboardInterrupt):
        return 130
    except Uncertain as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"handoffq: {exc}", file=sys.stderr)
        return 2
    return 0
