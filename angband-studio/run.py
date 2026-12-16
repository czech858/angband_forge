#!/usr/bin/env python3
"""
Angband Forge - launch the editor.

Usage:
    python3 run.py                        # use ../angband-master
    python3 run.py --angband /path/to/angband-master
    python3 run.py --port 9000 --no-browser

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser
from pathlib import Path

# Make the package importable when run from any working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from studio.server import serve  # noqa: E402


def find_tree(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("ANGBAND_DIR") or os.environ.get("ANGBAND_TREE")
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve().parent
    candidates += [
        here.parent / "angband-master",
        here / "angband-master",
        Path.cwd() / "angband-master",
        Path.cwd(),
    ]
    for path in candidates:
        path = path.expanduser().resolve()
        if (path / "src" / "Makefile.src").exists():
            return path
    raise SystemExit(
        "Could not find an Angband source tree. Pass --angband /path/to/angband-master."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the Angband Forge editor for a local Angband source tree.")
    parser.add_argument("--angband", metavar="DIR",
                        help="path to the angband-master source tree")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765,
                        help="port (default: 8765; 0 picks a free port)")
    parser.add_argument("--no-browser", action="store_true",
                        help="do not open a browser window")
    args = parser.parse_args(argv)

    tree = find_tree(args.angband)
    if not (tree / "lib" / "gamedata").exists():
        raise SystemExit(f"{tree} has no lib/gamedata directory")

    if not args.no_browser:
        def open_later() -> None:
            import time
            time.sleep(0.8)
            webbrowser.open(f"http://{args.host}:{args.port}/")
        threading.Thread(target=open_later, daemon=True).start()

    try:
        serve(str(tree), host=args.host, port=args.port)
    except OSError as exc:
        raise SystemExit(f"Could not start the server on {args.host}:{args.port}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
