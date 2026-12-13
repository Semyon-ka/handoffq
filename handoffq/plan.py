"""A plan is a small, immutable DAG. No shell commands belong in it."""

import graphlib
import hashlib
import json
import re


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(encode(obj).encode("utf-8")).hexdigest()


def label(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name):
        raise ValueError("expected a short identifier using letters, digits, dot, _ or -")
    return name


def required(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("expected non-empty text without NUL")
    return value


def unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def parse(raw):
    tasks = json.loads(raw, object_pairs_hook=unique_keys)
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 500:
        raise ValueError("expected an array of 1 to 500 tasks")
    graph = {}
    seen = set()
    for task in tasks:
        if not isinstance(task, dict) or task.keys() - {"id", "prompt", "criteria", "needs", "lane"}:
            raise ValueError("invalid task or unknown field")
        name = label(task.get("id"))
        if name in graph:
            raise ValueError(f"{name} has a duplicate ID")
        required(task.get("prompt"))
        required(task.get("criteria"))
        label(task.setdefault("lane", "default"))
        needs = task.setdefault("needs", [])
        if not isinstance(needs, list) or len({label(n) for n in needs}) != len(needs):
            raise ValueError(f"{name} needs a list of distinct dependencies")
        needs.sort()
        graph[name] = needs
        key = digest([task["prompt"], task["criteria"], needs])
        if key in seen:
            raise ValueError(f"{name} duplicates another task's work")
        seen.add(key)
    for name, needs in graph.items():
        if set(needs) - graph.keys():
            raise ValueError(f"{name} needs an unknown task")
    try:
        graphlib.TopologicalSorter(graph).prepare()
    except graphlib.CycleError as exc:
        raise ValueError("dependency cycle") from exc
    return tasks
