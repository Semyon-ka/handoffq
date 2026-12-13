"""Build the portable Python application from an explicit source list."""

import hashlib
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "LICENSE",
    "handoffq/__init__.py",
    "handoffq/__main__.py",
    "handoffq/board.py",
    "handoffq/cli.py",
    "handoffq/plan.py",
    "handoffq/queue.py",
    "handoffq/runner.py",
    "handoffq/static/index.html",
    "handoffq/static/board.js",
    "handoffq/static/board.css",
)


def add(archive, name, data):
    entry = ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    archive.writestr(entry, data)


def pack():
    output = ROOT / "dist" / "handoffq.pyz"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w") as archive:
        add(archive, "__main__.py", b"from handoffq.cli import main\nraise SystemExit(main())\n")
        for name in FILES:
            add(archive, name, (ROOT / name).read_bytes())
    print(hashlib.sha256(output.read_bytes()).hexdigest(), output.name)


if __name__ == "__main__":
    pack()
