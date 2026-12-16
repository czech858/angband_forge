"""
HTTP server for Angband Forge.

A single-file, standard-library web server that exposes the editor core
over JSON.  Bind to localhost by default; there is no authentication, so
do not expose it on a public interface.

Routes
------

    GET    /                            the editor UI
    GET    /static/<file>               UI assets

    GET    /api/meta                    tree paths, counts, versions
    GET    /api/types                   editable types with labels
    GET    /api/schema/<type>           resolved schema for one type
    GET    /api/list/<type>             record summaries
    GET    /api/record/<type>/<index>   one record (fields + script)
    POST   /api/record/<type>           create a record
    PUT    /api/record/<type>/<index>   update a record
    DELETE /api/record/<type>/<index>   delete a record
    POST   /api/duplicate/<type>/<index> copy a record

    GET    /api/map/<type>/<index>      parsed map grid
    POST   /api/map/<type>/<index>      save map grid

    GET    /api/script/<type>/<name>    script source ('' if none)
    POST   /api/script/<type>/<name>    save script
    DELETE /api/script/<type>/<name>    delete script
    GET    /api/scripts                 every script in the index
    GET    /api/scripts/log             tail of script.log
    POST   /api/script/validate         Lua syntax check

    GET    /api/scenarios               list scenario bundles
    GET    /api/scenario/<id>           read one
    POST   /api/scenario                create/update
    DELETE /api/scenario/<id>           delete
    POST   /api/scenario/<id>/deploy    write quest + script into the tree

    GET    /api/raw                     list lib/gamedata files
    GET    /api/raw/<name>              read a data file
    POST   /api/raw/<name>              write a data file

    GET    /api/validate                run the validator
    POST   /api/build                   start a build
    GET    /api/build                   build status/log
    POST   /api/reload                  drop cached data files
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .core import (
    GameTree,
    RawFiles,
    Validator,
    read_text,
    slugify,
    write_text,
)
from .schemas import SCHEMAS, resolve_schema

STATIC_DIR = Path(__file__).parent / "static"

EDITABLE_TYPES = [
    # Structured editors, in a sensible browsing order.
    ("object", "Objects"),
    ("object_base", "Object Bases"),
    ("ego_item", "Ego Items"),
    ("artifact", "Artifacts"),
    ("monster", "NPCs & Monsters"),
    ("monster_base", "Monster Bases"),
    ("monster_spell", "Monster Spells"),
    ("trap", "Traps"),
    ("vault", "Vault Maps"),
    ("room_template", "Room Templates"),
    ("dungeon_profile", "Dungeon Profiles"),
    ("quest", "Quests"),
    ("activation", "Activations"),
    ("terrain", "Terrain"),
]

SCRIPT_TYPES = ["object", "monster", "trap", "vault", "room", "scenario", "global"]


class APIError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class App:
    """Shared application state."""

    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.tree = GameTree(self.root)
        self.raw = RawFiles(self.tree)
        self.validator = Validator(self.tree)

    def meta(self) -> dict:
        refs = self.tree.refs
        counts = {}
        for typ, _ in EDITABLE_TYPES:
            try:
                counts[typ] = len(self.tree.file(typ).records)
            except Exception:
                counts[typ] = 0
        return {
            "root": str(self.root),
            "gamedata": str(self.tree.gamedata),
            "binary": str(self.root / "src" / "angband"),
            "binary_exists": (self.root / "src" / "angband").exists(),
            "configured": (self.root / "config.status").exists(),
            "types": [{"id": t, "label": l, "count": counts.get(t, 0)}
                      for t, l in EDITABLE_TYPES],
            "script_types": SCRIPT_TYPES,
            "counts": counts,
            "colors": len(refs.colors),
            "objects": len(refs.object_kinds),
            "monsters": len(refs.monster_names),
            "tvals": len(refs.tvals),
            "effects": len(refs.get("effects")),
        }

    def script_selftest(self) -> dict:
        """Run the game's test frontend once and exercise every hook.

        Temporary scripts are attached to the canonical test entities for
        the duration of the run (without disturbing any scripts the user
        has already attached) and the original index is restored afterwards.
        """
        binary = self.root / "src" / "angband"
        if not binary.exists():
            raise APIError("build the game first (src/angband is missing)", 400)

        scripts = self.tree.scripts
        # (type, name, source) for each hook the test frontend exercises.
        test_scripts = [
            ("global", "__forge_selftest", (
                "function on_init(ctx)\n"
                "    angband.log('SELFTEST on_init')\n"
                "end\n"
                "function on_level(ctx)\n"
                "    angband.log('SELFTEST on_level depth=' .. ctx.depth)\n"
                "end\n")),
            ("object", "& Ration~ of Food", (
                "function on_use(ctx)\n"
                "    angband.log('SELFTEST on_use ' .. ctx.name)\n"
                "    return false\n"
                "end\n")),
            ("monster", "filthy street urchin", (
                "function on_turn(ctx)\n"
                "    angband.log('SELFTEST on_turn ' .. ctx.name)\n"
                "    return false\n"
                "end\n")),
            ("trap", "pit:spiked pit", (
                "function on_trigger(ctx)\n"
                "    angband.log('SELFTEST on_trigger ' .. tostring(ctx.trap_desc))\n"
                "    return false\n"
                "end\n")),
            ("vault", "Round", (
                "function on_vault(ctx)\n"
                "    angband.log('SELFTEST on_vault ' .. tostring(ctx.vault_name))\n"
                "end\n")),
            ("room", "Tiny hidden room", (
                "function on_room(ctx)\n"
                "    angband.log('SELFTEST on_room ' .. tostring(ctx.vault_name))\n"
                "end\n")),
        ]

        # The test frontend's birth screens accept this fixed sequence.
        lines = ["key space", "key a", "key a", "key a",
                 "key enter", "key enter", "key enter", "key enter",
                 "script-selftest", "quit"]

        with scripts.lock:
            original_index = (read_text(scripts.index_path)
                              if scripts.index_path.exists() else "")
            entries = scripts.load_index()
            attached = {(e["type"], e["name"]) for e in entries}
            temp_dir = scripts.dir / "__selftest__"
            temp_files: list[Path] = []
            added: list[str] = []
            try:
                for typ, name, source in test_scripts:
                    if (typ, name) in attached:
                        continue
                    rel = f"__selftest__/{slugify(name)}.lua"
                    path = scripts.dir / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    write_text(path, source)
                    temp_files.append(path)
                    entries.append({"type": typ, "name": name, "file": rel,
                                    "path": path})
                    added.append(f"{typ}:{name}")
                scripts.write_index(entries)
                try:
                    scripts.log_path.unlink()
                except FileNotFoundError:
                    pass
                try:
                    proc = subprocess.run(
                        [str(binary), "-mtest"],
                        cwd=str(self.root), input="\n".join(lines) + "\n",
                        text=True, capture_output=True, timeout=90)
                except subprocess.TimeoutExpired:
                    raise APIError("the hook test timed out after 90 seconds", 504)
                except OSError as exc:
                    raise APIError(f"could not run {binary}: {exc}", 500)
                log = scripts.read_log()
            finally:
                write_text(scripts.index_path, original_index)
                for path in temp_files:
                    try:
                        path.unlink()
                    except OSError:
                        pass
                try:
                    temp_dir.rmdir()
                except OSError:
                    pass

        stdout = proc.stdout or ""
        ran = "script-selftest: done" in stdout
        if not ran and "Unknown command" in stdout:
            raise APIError(
                "this build has no script-selftest command; reconfigure "
                "with --enable-test and rebuild", 400)
        hooks = {}
        for line in stdout.splitlines():
            if line.startswith("script-") and ": " in line:
                key, _, value = line.partition(": ")
                hooks[key] = value
        return {
            "ran": ran,
            "exit_code": proc.returncode,
            "stdout": stdout[-12000:],
            "stderr": (proc.stderr or "")[-4000:],
            "log": log,
            "hooks": hooks,
            "attached": added,
            "binary": str(binary),
        }


# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "AngbandForge/1.0"
    app: App = None  # set by serve()

    # -- plumbing ---------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:
        if os.environ.get("FORGE_QUIET"):
            return
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = 400) -> None:
        self._send_json({"error": message}, status)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        text = raw.decode("utf-8")
        if "application/json" in ctype or text.lstrip().startswith(("{", "[")):
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise APIError(f"invalid JSON body: {exc}")
        return {"text": text}

    def _path_parts(self):
        parsed = urlparse(self.path)
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        return parts, parse_qs(parsed.query)

    def _serve_static(self, name: str) -> None:
        if name in ("", "/"):
            name = "index.html"
        target = (STATIC_DIR / name).resolve()
        if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
            self._send_error_json("forbidden", 403)
            return
        if not target.exists() or not target.is_file():
            self._send_error_json("not found", 404)
            return
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # -- HTTP verbs -------------------------------------------------------
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        try:
            parts, query = self._path_parts()
            if not parts or parts[0] != "api":
                name = "/".join(parts)
                if parts and parts[0] == "static":
                    name = "/".join(parts[1:])
                self._serve_static(name)
                return
            self._route_api(method, parts[1:], query)
        except APIError as exc:
            self._send_error_json(exc.message, exc.status)
        except BrokenPipeError:
            pass
        except Exception as exc:  # pragma: no cover - keep the UI alive
            traceback.print_exc()
            self._send_error_json(f"{type(exc).__name__}: {exc}", 500)

    # -- API --------------------------------------------------------------
    def _route_api(self, method: str, parts: list[str], query: dict) -> None:
        app = self.app

        if not parts:
            raise APIError("missing endpoint", 404)

        head = parts[0]

        if head == "meta" and method == "GET":
            self._send_json(app.meta())
            return

        if head == "types" and method == "GET":
            out = []
            for typ, label in EDITABLE_TYPES:
                schema = SCHEMAS[typ]
                out.append({"id": typ, "label": label,
                            "singular": schema.get("singular", label)})
            self._send_json(out)
            return

        if head == "schema" and method == "GET":
            typ = self._need(parts, 1)
            if typ not in SCHEMAS:
                raise APIError(f"unknown type '{typ}'", 404)
            schema = resolve_schema(SCHEMAS[typ], app.tree.refs)
            self._send_json(self._jsonable_schema(schema))
            return

        if head == "list" and method == "GET":
            typ = self._need(parts, 1)
            items = app.tree.summaries(typ)
            q = (query.get("q", [""])[0] or "").strip().lower()
            if q:
                items = [i for i in items if q in str(i.get("name", "")).lower()]
            self._send_json({"type": typ, "items": items})
            return

        if head == "record":
            if method == "GET":
                typ = self._need(parts, 1)
                index = self._need_int(parts, 2)
                self._send_json(app.tree.record_payload(typ, index))
                return
            if method == "POST":
                typ = self._need(parts, 1)
                body = self._read_body()
                result = app.tree.save_record(
                    typ, None, body.get("values") or {}, body.get("groups") or {},
                    create=True)
                self._send_json(result)
                return
            if method == "PUT":
                typ = self._need(parts, 1)
                index = self._need_int(parts, 2)
                body = self._read_body()
                result = app.tree.save_record(
                    typ, index, body.get("values") or {}, body.get("groups") or {})
                self._send_json(result)
                return
            if method == "DELETE":
                typ = self._need(parts, 1)
                index = self._need_int(parts, 2)
                self._send_json(app.tree.delete_record(typ, index))
                return

        if head == "duplicate" and method == "POST":
            typ = self._need(parts, 1)
            index = self._need_int(parts, 2)
            self._send_json(app.tree.duplicate_record(typ, index))
            return

        if head == "map":
            typ = self._need(parts, 1)
            index = self._need_int(parts, 2)
            if method == "GET":
                self._send_json(app.tree.map_payload(typ, index))
                return
            if method == "POST":
                body = self._read_body()
                self._send_json(app.tree.save_map(
                    typ, index,
                    int(body.get("rows") or 0),
                    int(body.get("columns") or 0),
                    body.get("grid") or [],
                    body.get("values") or {},
                ))
                return

        if head == "script":
            # /api/script/validate is a POST with no type/name.
            if len(parts) >= 2 and parts[1] == "validate" and method == "POST":
                body = self._read_body()
                self._send_json({
                    "errors": app.tree.scripts.validate_lua(body.get("text") or ""),
                })
                return
            if len(parts) >= 3:
                typ = parts[1]
                name = "/".join(parts[2:])
                if method == "GET":
                    text = app.tree.scripts.read(typ, name)
                    self._send_json({"type": typ, "name": name, "text": text,
                                     "exists": bool(text)})
                    return
                if method == "POST":
                    body = self._read_body()
                    text = body.get("text") or ""
                    entry = app.tree.scripts.save(
                        typ, name, text,
                        enabled=bool(body.get("enabled", True)))
                    self._send_json({"saved": True, "entry": self._script_entry(entry),
                                     "errors": app.tree.scripts.validate_lua(text)})
                    return
                if method == "DELETE":
                    app.tree.scripts.delete(typ, name)
                    self._send_json({"deleted": True})
                    return
            if method == "GET":
                self._send_json(app.tree.scripts.list())
                return

        if head == "scripts":
            if len(parts) >= 2 and parts[1] == "log" and method == "GET":
                self._send_json({"log": app.tree.scripts.read_log()})
                return
            if len(parts) >= 2 and parts[1] == "selftest" and method == "POST":
                self._send_json(app.script_selftest())
                return
            if method == "GET":
                self._send_json(app.tree.scripts.list())
                return

        if head == "scenarios" or head == "scenario":
            if head == "scenarios" and method == "GET":
                self._send_json(app.tree.scenarios.list())
                return
            if head == "scenario":
                if method == "GET":
                    sid = self._need(parts, 1)
                    data = app.tree.scenarios.get(sid)
                    if data is None:
                        raise APIError("scenario not found", 404)
                    self._send_json(data)
                    return
                if method == "POST":
                    body = self._read_body()
                    if len(parts) >= 3 and parts[2] == "deploy":
                        sid = parts[1]
                        data = app.tree.scenarios.get(sid) or body
                        data.update({k: v for k, v in body.items() if k != "id"})
                        self._send_json(app.tree.scenarios.deploy(data))
                        return
                    self._send_json(app.tree.scenarios.save(body))
                    return
                if method == "DELETE":
                    sid = self._need(parts, 1)
                    self._send_json({"deleted": app.tree.scenarios.delete(sid)})
                    return
                if method == "GET" and len(parts) >= 2:
                    self._send_json(app.tree.scenarios.list())
                    return

        if head == "raw":
            if method == "GET" and len(parts) == 1:
                self._send_json(app.raw.list())
                return
            if len(parts) >= 2:
                name = "/".join(parts[1:])
                if method == "GET":
                    self._send_json({"name": name, "text": app.raw.read(name)})
                    return
                if method == "POST":
                    body = self._read_body()
                    app.raw.save(name, body.get("text") or "")
                    self._send_json({"saved": True})
                    return

        if head == "validate" and method == "GET":
            self._send_json({"issues": app.validator.validate_all()})
            return

        if head == "build":
            if method == "POST":
                body = self._read_body()
                started = app.tree.build.start(
                    jobs=body.get("jobs"), clean=bool(body.get("clean")))
                self._send_json({"started": started,
                                 "status": app.tree.build.snapshot()["status"]})
                return
            if method == "GET":
                self._send_json(app.tree.build.snapshot())
                return

        if head == "reload" and method == "POST":
            app.tree.reload()
            app.tree.refs.load()
            self._send_json({"reloaded": True})
            return

        raise APIError(f"no route for {'/'.join(parts)} ({method})", 404)

    # -- helpers ----------------------------------------------------------
    def _need(self, parts: list[str], index: int) -> str:
        if len(parts) <= index:
            raise APIError("missing path component", 400)
        return parts[index]

    def _need_int(self, parts: list[str], index: int) -> int:
        value = self._need(parts, index)
        try:
            return int(value)
        except ValueError:
            raise APIError(f"expected an integer, got '{value}'", 400)

    def _script_entry(self, entry: dict) -> dict:
        return {
            "type": entry.get("type"),
            "name": entry.get("name"),
            "file": entry.get("file"),
        }

    def _jsonable_schema(self, schema: dict) -> dict:
        out = dict(schema)
        out["fields"] = [self._jsonable_field(f) for f in schema["fields"]]
        return out

    def _jsonable_field(self, f: dict) -> dict:
        g = {k: v for k, v in f.items()
             if not callable(v) and k not in ("parse", "serialize")}
        if "item_fields" in f:
            g["item_fields"] = [self._jsonable_field(x) for x in f["item_fields"]]
        return g


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def serve(root: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    app = App(root)
    Handler.app = app
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    print(f"Angband Forge {url}")
    print(f"  game tree: {app.root}")
    print(f"  gamedata:  {app.tree.gamedata}")
    print("  Ctrl+C to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        httpd.server_close()


def make_server(root: str, host: str = "127.0.0.1", port: int = 0):
    """Create a server without blocking; returns (httpd, app).  For tests."""
    app = App(root)
    Handler.app = app
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd, app


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python3 -m studio.server",
        description="Serve the Angband Forge editor.")
    parser.add_argument("root", nargs="?", default=str(Path.cwd().parent / "angband-master"),
                        help="path to the angband-master tree")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve()
    if not (root / "src" / "Makefile.src").exists():
        parser.error(f"{root} does not look like an Angband source tree")
    serve(str(root), host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
