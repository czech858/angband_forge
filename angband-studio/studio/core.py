"""
Core data model and services for Angband Forge.

Everything here uses only the Python standard library.  The editor is
deliberately tied to a live Angband source tree: reference lists (flags,
effects, colours, tvals, ...) are read from that tree instead of being
duplicated in the editor.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

# CSI sequences (\x1b[...m) plus the charset designations make(1) emits
# for bold face (\x1b(B, \x1b)0) and single-character escapes.
ANSI_RE = re.compile(r"\x1b(?:\[[0-9;?]*[A-Za-z]|\([A-Z0-9]|\)[A-Z0-9]|[=>])")

DICE_RE = re.compile(
    r"^\s*-?(?:\d+)?(?:[dD]\d+)?(?:[Mm]\d+)?"
    r"(?:\s*[+-]\s*(?:\d+)?(?:[dD]\d+)?(?:[Mm]\d+)?)*\s*$"
)

INT_RE = re.compile(r"^\s*-?\d+\s*$")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def slugify(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-._")
    return value[:80] or "script"


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def split_lines_keep(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def dominant_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


# ---------------------------------------------------------------------------
# Comment-preserving data-file model
# ---------------------------------------------------------------------------

@dataclass
class Field:
    key: str
    value: str = ""
    raw: str = ""
    is_comment: bool = False

    def render(self) -> str:
        return self.raw


@dataclass
class Record:
    fields: list[Field] = field(default_factory=list)
    leading: list[str] = field(default_factory=list)
    trailing: list[str] = field(default_factory=list)
    kind: str = "record"
    dirty: bool = False

    # -- field access -----------------------------------------------------
    def value(self, key: str, default: str = "") -> str:
        vals = self.values(key)
        return vals[0] if vals else default

    def values(self, key: str) -> list[str]:
        return [f.value for f in self.fields if not f.is_comment and f.key == key]

    def has(self, key: str) -> bool:
        return any((not f.is_comment and f.key == key) for f in self.fields)

    def keys(self) -> list[str]:
        seen: list[str] = []
        for f in self.fields:
            if not f.is_comment and f.key not in seen:
                seen.append(f.key)
        return seen

    def set_field(self, key: str, values: Iterable[str], newline: str = "\n",
                  insert_at: Optional[int] = None) -> None:
        """Replace all non-comment fields with *key* by *values*.

        Existing lines are reused when the value is unchanged so that odd
        spacing and trailing text survive a save.
        """
        values = [str(v) for v in values]
        indices = [i for i, f in enumerate(self.fields)
                   if not f.is_comment and f.key == key]
        existing = [(i, self.fields[i]) for i in indices]
        reusable: dict[str, Field] = {}
        for _, f in existing:
            reusable.setdefault(f.value, f)

        if not values:
            for i in reversed(indices):
                del self.fields[i]
            self.dirty = True
            return

        made: list[Field] = []
        for v in values:
            old = reusable.pop(v, None)
            if old is not None:
                made.append(old)
            else:
                made.append(Field(key, v, f"{key}:{v}{newline}"))

        if existing:
            first = indices[0]
            for i in reversed(indices):
                del self.fields[i]
            self.fields[first:first] = made
        else:
            if insert_at is None:
                insert_at = self._canonical_insert_index(key)
            self.fields[insert_at:insert_at] = made
        self.dirty = True

    def replace_group(self, keys: Iterable[str], lines: Iterable[tuple[str, str]],
                      newline: str = "\n", insert_at: Optional[int] = None) -> None:
        """Replace a group of related directives with ordered (key, value) lines."""
        keys = set(keys)
        indices = [i for i, f in enumerate(self.fields)
                   if not f.is_comment and f.key in keys]
        if indices:
            first = indices[0]
            for i in reversed(indices):
                del self.fields[i]
            at = first
        else:
            at = insert_at if insert_at is not None else len(self.fields)
            # Keep desc / trailing descriptive lines at the end.
            for i, f in enumerate(self.fields):
                if not f.is_comment and f.key == "desc":
                    at = i
                    break

        made: list[Field] = []
        for key, value in lines:
            text = f"{key}:{value}" if value != "" else f"{key}:"
            made.append(Field(key, value, text + newline))
        self.fields[at:at] = made
        self.dirty = True

    def _canonical_insert_index(self, key: str) -> int:
        # New descriptive lines go before desc, everything else at the end.
        if key != "desc":
            for i, f in enumerate(self.fields):
                if not f.is_comment and f.key == "desc":
                    return i
        return len(self.fields)

    def render(self) -> str:
        out = list(self.leading)
        out.extend(f.render() for f in self.fields)
        out.extend(self.trailing)
        return "".join(out)

    def title(self, key: str = "name") -> str:
        return self.value(key) or self.value("code") or "(untitled)"

    def duplicate(self) -> "Record":
        return Record(
            fields=[Field(f.key, f.value, f.raw, f.is_comment) for f in self.fields],
            leading=list(self.leading),
            trailing=list(self.trailing),
            kind=self.kind,
        )


class DataFile:
    """A parsed Angband edit file that can be written back nearly verbatim."""

    def __init__(self, path: Path, start_keys: Iterable[str] = ("name",),
                 defaults_key: Optional[str] = None):
        self.path = Path(path)
        self.start_keys = set(start_keys)
        self.defaults_key = defaults_key
        self.preamble: list[str] = []
        self.records: list[Record] = []
        self.tail: list[str] = []
        self.newline = "\n"
        self._loaded = False

    # -- parsing ----------------------------------------------------------
    def load(self) -> "DataFile":
        text = read_text(self.path)
        self.newline = dominant_newline(text)
        self._parse(text)
        self._loaded = True
        return self

    def ensure_loaded(self) -> "DataFile":
        if not self._loaded:
            self.load()
        return self

    def _parse(self, text: str) -> None:
        self.preamble = []
        self.records = []
        self.tail = []

        current: Optional[Record] = None
        pending: list[str] = []

        def split_pending(lines: list[str]) -> tuple[list[str], list[str]]:
            """Split trailing comment/blank lines at the last blank line.

            The part through the blank line belongs to whatever came before
            (file header or the previous record); the remainder is the
            leading comment block of the next record.
            """
            idx = -1
            for i, line in enumerate(lines):
                if not line.strip():
                    idx = i
            if idx < 0:
                return [], lines
            return lines[:idx + 1], lines[idx + 1:]

        for raw in split_lines_keep(text):
            stripped = raw.strip()
            is_comment = (not stripped) or stripped.startswith("#")
            if is_comment:
                pending.append(raw)
                continue

            m = re.match(r"^\s*([A-Za-z0-9_-]+):(.*)$", raw.rstrip("\r\n"))
            if not m:
                # Unknown free text.  Preserve it in the surrounding block.
                pending.append(raw)
                continue

            key = m.group(1)
            value = m.group(2)
            starts_default = (self.defaults_key is not None and key == self.defaults_key)
            is_default_continuation = (
                starts_default and current is not None and current.kind == "defaults"
            )
            starts = (key in self.start_keys and not is_default_continuation)

            if starts:
                left, right = split_pending(pending)
                pending = []
                if current is not None:
                    current.trailing = left
                    self.records.append(current)
                elif not self.records:
                    # Everything before the first record is the file header.
                    self.preamble = left
                else:
                    self.tail.extend(left)

                kind = "defaults" if starts_default else "record"
                current = Record(leading=right, kind=kind)
                current.fields.append(Field(key, value, raw))
            elif current is not None:
                if pending:
                    for c in pending:
                        current.fields.append(Field("#", c, c, is_comment=True))
                    pending = []
                current.fields.append(Field(key, value, raw))
            else:
                pending.append(raw)

        left, right = split_pending(pending)
        if current is not None:
            current.trailing = left
            self.records.append(current)
            self.tail = right
        elif not self.records:
            self.preamble = left
            self.tail = right
        else:
            self.tail = left + right

    # -- writing ----------------------------------------------------------
    def render(self) -> str:
        out = list(self.preamble)
        for rec in self.records:
            out.append(rec.render())
        out.extend(self.tail)
        return "".join(out)

    def save(self, backup: bool = True) -> None:
        if backup and self.path.exists():
            self.backup()
        write_text(self.path, self.render())
        self._loaded = False

    def backup(self) -> Optional[Path]:
        if not self.path.exists():
            return None
        bdir = self.path.parent / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        dest = bdir / f"{self.path.name}.{now_stamp()}.bak"
        try:
            shutil.copy2(self.path, dest)
            return dest
        except OSError:
            return None

    def add_record(self, record: Record, at: Optional[int] = None) -> int:
        if at is None:
            at = len(self.records)
        self.records.insert(at, record)
        return at

    def delete_record(self, index: int) -> Optional[Record]:
        if 0 <= index < len(self.records):
            return self.records.pop(index)
        return None

    def find_by_value(self, key: str, value: str) -> list[int]:
        return [i for i, r in enumerate(self.records) if r.value(key) == value]

    def summaries(self, title_key: str = "name") -> list[dict[str, Any]]:
        out = []
        for i, r in enumerate(self.records):
            out.append({
                "index": i,
                "name": r.value(title_key) or r.value("code"),
                "kind": r.kind,
            })
        return out


# ---------------------------------------------------------------------------
# Reference data read from the Angband source tree
# ---------------------------------------------------------------------------

class ReferenceData:
    """Lists of legal names scraped from list-*.h and data files."""

    def __init__(self, root: Path):
        self.root = root
        self.src = root / "src"
        self.gamedata = root / "lib" / "gamedata"
        self.data: dict[str, list[str]] = {}
        self.colors: list[dict[str, str]] = []
        self.record_names: dict[str, list[str]] = {}
        self.object_kinds: list[dict[str, str]] = []
        self.monster_names: list[str] = []
        self.monster_bases: list[str] = []
        self.tvals: list[str] = []
        self.brand_codes: list[str] = []
        self.slay_codes: list[str] = []
        self.curse_names: list[str] = []
        self.shape_names: list[str] = []
        self.summon_names: list[str] = []
        self.room_names: list[str] = []
        self.dun_profiles: list[str] = []
        self.feats: list[str] = []
        self.class_names: list[str] = []
        self.realms: list[str] = []
        self.load()

    # -- helpers ----------------------------------------------------------
    def _header_names(self, filename: str, macro: str,
                      skip: Iterable[str] = ()) -> list[str]:
        path = self.src / filename
        if not path.exists():
            return []
        text = read_text(path)
        skip_set = set(skip)
        names = []
        for m in re.finditer(rf"\b{macro}\(\s*([A-Za-z0-9_]+)", text):
            name = m.group(1)
            if name not in skip_set:
                names.append(name)
        return _dedupe(names)

    def _string_macro_names(self, filename: str, macro: str) -> list[str]:
        path = self.src / filename
        if not path.exists():
            return []
        text = read_text(path)
        names = []
        for m in re.finditer(rf'\b{macro}\(\s*"([^"]+)"', text):
            names.append(m.group(1))
        return _dedupe(names)

    def _entry_names(self, filename: str, key: str = "name") -> list[str]:
        path = self.gamedata / filename
        if not path.exists():
            return []
        names = []
        for line in read_text(path).splitlines():
            m = re.match(rf"^{re.escape(key)}:(.*)$", line)
            if m:
                names.append(m.group(1))
        return _dedupe(names)

    def _second_string_macro_names(self, filename: str, macro: str) -> list[str]:
        """Names from macros like TV(CODE, "display name")."""
        path = self.src / filename
        if not path.exists():
            return []
        text = read_text(path)
        names = []
        for m in re.finditer(
            rf'\b{macro}\(\s*[A-Za-z0-9_]+,\s*"([^"]+)"', text):
            names.append(m.group(1))
        return _dedupe(names)

    # -- loading ----------------------------------------------------------
    def load(self) -> None:
        self.data["tvals"] = self.tvals = self._second_string_macro_names(
            "list-tvals.h", "TV")
        obj_flags = self._header_names("list-object-flags.h", "OF",
                                       skip={"NONE", "MAX"})
        kind_flags = self._header_names("list-kind-flags.h", "KF",
                                        skip={"NONE", "MAX"})
        elements = self._header_names("list-elements.h", "ELEM")
        element_flags = ([f"IGNORE_{e}" for e in elements] +
                         [f"HATES_{e}" for e in elements])
        self.data["object_flags"] = _dedupe(obj_flags + kind_flags + element_flags)
        self.data["monster_flags"] = self._header_names(
            "list-mon-race-flags.h", "RF", skip={"NONE", "MAX"})
        self.data["trap_flags"] = self._header_names(
            "list-trap-flags.h", "TRF", skip={"NONE"})
        self.data["room_flags"] = self._header_names(
            "list-room-flags.h", "ROOMF", skip={"MAX"})
        self.data["terrain_flags"] = self._header_names(
            "list-terrain-flags.h", "TF", skip={"NONE"})
        self.data["monster_spells"] = self._header_names(
            "list-mon-spells.h", "RSF", skip={"NONE", "MAX"})
        self.data["effects"] = self._header_names(
            "list-effects.h", "EFFECT", skip={"NONE", "MAX"})
        self.data["projections"] = self._header_names(
            "list-projections.h", "PROJ")
        self.data["monster_timed"] = self._header_names(
            "list-mon-timed.h", "MON_TMD", skip={"MAX"})
        self.data["player_timed"] = self._header_names(
            "list-player-timed.h", "TMD", skip={"MAX"})
        self.data["stats"] = self._header_names("list-stats.h", "STAT")
        self.data["object_modifiers"] = self._header_names(
            "list-object-modifiers.h", "OBJ_MOD")
        self.data["elements"] = self._header_names("list-elements.h", "ELEM")
        self.data["messages"] = self._header_names(
            "list-message.h", "MSG", skip={"MAX"})
        self.data["player_flags"] = self._header_names(
            "list-player-flags.h", "PF", skip={"NONE", "MAX"})
        self.data["summon_names"] = self.summon_names = self._entry_names(
            "summon.txt")
        self.data["room_names"] = self.room_names = (
            self._string_macro_names("list-rooms.h", "ROOM"))
        self.data["dun_profiles"] = self.dun_profiles = (
            self._string_macro_names("list-dun-profiles.h", "DUN"))
        self.data["feats"] = self.feats = self._header_names(
            "list-terrain.h", "FEAT")
        self.data["monster_bases"] = self.monster_bases = self._entry_names(
            "monster_base.txt")
        self.data["monster_names"] = self.monster_names = self._entry_names(
            "monster.txt")
        self.data["brands"] = self.brand_codes = self._entry_names(
            "brand.txt", "code")
        self.data["slays"] = self.slay_codes = self._entry_names(
            "slay.txt", "code")
        self.data["curses"] = self.curse_names = self._entry_names(
            "curse.txt")
        self.data["shapes"] = self.shape_names = self._entry_names("shape.txt")
        self.data["classes"] = self.class_names = self._entry_names("class.txt")
        self.data["realms"] = self.realms = self._entry_names("realm.txt")
        self.data["blow_methods"] = self._entry_names("blow_methods.txt")
        self.data["blow_effects"] = self._entry_names("blow_effects.txt")
        self.data["objects"] = self._entry_names("object.txt")
        self.data["object_bases"] = self._entry_names("object_base.txt")
        self.data["artifacts"] = self._entry_names("artifact.txt")
        self.data["ego_items"] = self._entry_names("ego_item.txt")
        self.data["traps"] = self._entry_names("trap.txt")
        self.data["vaults"] = self._entry_names("vault.txt")
        self.data["rooms"] = self._entry_names("room_template.txt")
        self.data["quests"] = self._entry_names("quest.txt")
        self.data["terrain"] = self._entry_names("terrain.txt", "code")
        self.data["activations"] = self._entry_names("activation.txt")
        self.data["monster_spell_defs"] = self._entry_names("monster_spell.txt")
        self.colors = self._load_colors()
        self.color_names = self.color_name_index()
        self.data["color_names"] = self.color_names
        self.object_kinds = self._load_object_kinds()

    def _load_colors(self) -> list[dict[str, str]]:
        path = self.src / "z-color.c"
        if not path.exists():
            return []
        text = read_text(path)
        rgb_rows = []
        # angband_color_table rows are { alpha, red, green, blue }.
        for m in re.finditer(
            r"\{\s*0x([0-9a-fA-F]{2}),\s*0x([0-9a-fA-F]{2}),\s*"
            r"0x([0-9a-fA-F]{2}),\s*0x([0-9a-fA-F]{2})\s*\}", text):
            r, g, b = (int(m.group(i), 16) for i in (2, 3, 4))
            rgb_rows.append(f"#{r:02x}{g:02x}{b:02x}")
        entries = []
        for m in re.finditer(
            r"\{'(.)',\s*\"([^\"]+)\",\s*\{\s*(\d+)", text):
            char, name, index = m.group(1), m.group(2), int(m.group(3))
            rgb = rgb_rows[index] if index < len(rgb_rows) else "#888888"
            entries.append({"char": char, "name": name, "rgb": rgb})
        return entries

    def color_name_index(self) -> list[str]:
        """Canonical colour names accepted by color_text_to_attr()."""
        return [c["name"] for c in self.colors]

    def _load_object_kinds(self) -> list[dict[str, str]]:
        path = self.gamedata / "object.txt"
        if not path.exists():
            return []
        kinds = []
        name = None
        tval = ""
        for line in read_text(path).splitlines():
            m = re.match(r"^name:(.*)$", line)
            if m:
                if name is not None:
                    kinds.append({"name": name, "tval": tval})
                name = m.group(1)
                tval = ""
                continue
            m = re.match(r"^type:(.*)$", line)
            if m and name is not None:
                tval = m.group(1)
        if name is not None:
            kinds.append({"name": name, "tval": tval})
        return kinds

    def get(self, name: str) -> list[str]:
        return self.data.get(name, [])


def _dedupe(values: Iterable[str]) -> list[str]:
    out = []
    seen = set()
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


# ---------------------------------------------------------------------------
# Script index / files
# ---------------------------------------------------------------------------

class ScriptManager:
    def __init__(self, root: Path):
        self.root = root
        self.dir = root / "lib" / "custom" / "scripts"
        self.index_path = self.dir / "index.txt"
        self.log_path = self.dir / "script.log"
        self.lock = threading.RLock()
        self.dir.mkdir(parents=True, exist_ok=True)

    def load_index(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if not self.index_path.exists():
            return entries
        seen = set()
        for line in read_text(self.index_path).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("|")
            if len(parts) < 3:
                continue
            typ, name, rel = parts[0].strip(), parts[1], parts[2].strip()
            key = (typ, name)
            if key in seen:
                continue
            seen.add(key)
            entries.append({"type": typ, "name": name, "file": rel,
                            "path": self.dir / rel})
        return entries

    def write_index(self, entries: list[dict[str, Any]]) -> None:
        lines = ["# Angband Forge script index\n",
                 "# type|name|file\n"]
        for e in sorted(entries, key=lambda x: (x["type"], x["name"].lower())):
            lines.append(f"{e['type']}|{e['name']}|{e['file']}\n")
        write_text(self.index_path, "".join(lines))

    def find(self, typ: str, name: str) -> Optional[dict[str, Any]]:
        for e in self.load_index():
            if e["type"] == typ and e["name"] == name:
                return e
        return None

    def read(self, typ: str, name: str) -> str:
        e = self.find(typ, name)
        if e and e["path"].exists():
            return read_text(e["path"])
        return ""

    def save(self, typ: str, name: str, text: str, enabled: bool = True) -> dict[str, Any]:
        with self.lock:
            entries = self.load_index()
            e = next((x for x in entries if x["type"] == typ and x["name"] == name), None)
            if e is None:
                rel = f"{typ}/{slugify(name)}.lua"
                # Avoid collisions.
                base = rel
                n = 2
                while (self.dir / rel).exists() and not (
                    e and e.get("name") == name
                ):
                    rel = base[:-4] + f"-{n}.lua"
                    n += 1
                e = {"type": typ, "name": name, "file": rel,
                     "path": self.dir / rel}
                entries.append(e)
            e["path"].parent.mkdir(parents=True, exist_ok=True)
            write_text(e["path"], text)
            if enabled:
                self.write_index(entries)
            else:
                self.write_index([x for x in entries
                                  if not (x["type"] == typ and x["name"] == name)])
            return e

    def delete(self, typ: str, name: str, remove_file: bool = True) -> None:
        with self.lock:
            entries = self.load_index()
            keep = []
            for e in entries:
                if e["type"] == typ and e["name"] == name:
                    if remove_file and e["path"].exists():
                        try:
                            e["path"].unlink()
                        except OSError:
                            pass
                else:
                    keep.append(e)
            self.write_index(keep)

    def rename(self, typ: str, old: str, new: str) -> None:
        with self.lock:
            entries = self.load_index()
            for e in entries:
                if e["type"] == typ and e["name"] == old:
                    e["name"] = new
                    # Keep the original file path; names need not match files.
            self.write_index(entries)

    def list(self) -> list[dict[str, Any]]:
        entries = self.load_index()
        out = []
        for e in entries:
            out.append({
                "type": e["type"],
                "name": e["name"],
                "file": e["file"],
                "exists": e["path"].exists(),
                "size": e["path"].stat().st_size if e["path"].exists() else 0,
            })
        return out

    def read_log(self) -> str:
        if self.log_path.exists():
            try:
                text = read_text(self.log_path)
                return text[-20000:]
            except OSError:
                return ""
        return ""

    def validate_lua(self, text: str) -> list[str]:
        """Cheap structural check.  Uses luac if available for the real thing."""
        errors: list[str] = []
        luac = shutil.which("luac5.4") or shutil.which("luac")
        if luac:
            try:
                proc = subprocess.run([luac, "-p", "-"], input=text,
                                      text=True, capture_output=True, timeout=10)
                if proc.returncode != 0:
                    errors.append(strip_ansi(proc.stderr.strip() or "Lua syntax error"))
                return errors
            except (OSError, subprocess.SubprocessError):
                pass

        # Balanced-block check that ignores comments and strings.
        depth = 0
        in_string = None
        escaped = False
        in_long_comment = False
        for line_no, line in enumerate(text.splitlines(), 1):
            i = 0
            while i < len(line):
                ch = line[i]
                if in_long_comment:
                    if line.startswith("]]", i):
                        in_long_comment = False
                        i += 2
                        continue
                    i += 1
                    continue
                if in_string:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == in_string:
                        in_string = None
                    i += 1
                    continue
                if line.startswith("--[[", i):
                    in_long_comment = True
                    i += 4
                    continue
                if line.startswith("--", i):
                    break
                if ch in ("'", '"'):
                    in_string = ch
                    i += 1
                    continue
                if ch.isalpha() or ch == "_":
                    m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", line[i:])
                    word = m.group(0) if m else ""
                    if word in ("function", "if", "for", "while", "do", "repeat"):
                        depth += 1
                    elif word == "end":
                        depth -= 1
                    elif word == "until":
                        depth -= 1
                    if depth < 0:
                        errors.append(f"line {line_no}: unexpected '{word}'")
                        depth = 0
                    i += max(1, len(word))
                    continue
                i += 1
        if depth:
            errors.append(f"unbalanced blocks: {depth} unclosed block(s)")
        return errors


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------

SCENARIO_DEFAULTS = {
    "id": "",
    "name": "",
    "description": "",
    "depth": 10,
    "quest": None,
    "maps": [],
    "monsters": [],
    "objects": [],
    "traps": [],
    "spells": [],
    "script": "",
    "deployed": False,
}


class ScenarioManager:
    def __init__(self, tree: "GameTree"):
        self.tree = tree
        self.dir = tree.root / "lib" / "custom" / "scenarios"
        self.dir.mkdir(parents=True, exist_ok=True)

    def list(self) -> list[dict[str, Any]]:
        out = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(read_text(path))
            except (OSError, json.JSONDecodeError):
                continue
            data.setdefault("id", path.stem)
            data["_path"] = str(path)
            out.append(data)
        return out

    def get(self, scenario_id: str) -> Optional[dict[str, Any]]:
        path = self.dir / f"{slugify(scenario_id)}.json"
        if not path.exists():
            return None
        try:
            data = json.loads(read_text(path))
        except (OSError, json.JSONDecodeError):
            return None
        data.setdefault("id", scenario_id)
        return data

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        data = {**SCENARIO_DEFAULTS, **data}
        sid = slugify(data.get("id") or data.get("name") or "scenario")
        data["id"] = sid
        path = self.dir / f"{sid}.json"
        write_text(path, json.dumps(data, indent=2) + "\n")
        return data

    def delete(self, scenario_id: str) -> bool:
        path = self.dir / f"{slugify(scenario_id)}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def deploy(self, data: dict[str, Any]) -> dict[str, Any]:
        """Write the scenario's quest and script into the game data."""
        data = self.save(data)
        sid = data["id"]
        notes = []

        quest = data.get("quest")
        if quest and quest.get("name"):
            if not (quest.get("race") or "").strip():
                notes.append("quest skipped: no boss monster selected")
            else:
                self._deploy_quest(quest)
                notes.append(f"quest '{quest['name']}' written")

        script = data.get("script") or ""
        if not script.strip():
            script = self._default_script(data)
        self.tree.scripts.save("scenario", sid, script, enabled=True)
        notes.append("scenario script indexed")
        return {"scenario": data, "notes": notes}

    def _default_script(self, data: dict[str, Any]) -> str:
        depth = int(data.get("depth") or 0)
        return f'''-- Scenario: {data.get("name") or data.get("id")}
-- Runs when a new level is generated.  Edit freely.
function on_level(ctx)
    if ctx.depth ~= {depth} then
        return
    end
    angband.msg("You sense the influence of {data.get("name") or data.get("id")}.")
    angband.log("scenario {data.get("id")} entered at depth " .. ctx.depth)
end
'''

    def _deploy_quest(self, quest: dict[str, Any]) -> None:
        df = self.tree.file("quest")
        name = quest.get("name", "").strip()
        if not name:
            return
        values = {
            "name": [name],
            "level": [str(quest.get("level", 1))],
            "race": [quest.get("race", "")],
            "number": [str(quest.get("number", 1))],
        }
        matches = df.find_by_value("name", name)
        if matches:
            rec = df.records[matches[0]]
            for key, vals in values.items():
                rec.set_field(key, vals, df.newline)
        else:
            rec = Record()
            for key, vals in values.items():
                for v in vals:
                    rec.fields.append(Field(key, v, f"{key}:{v}{df.newline}"))
            rec.leading = [df.newline]
            df.add_record(rec)
        df.save()
        self.tree.sync("quest")


# ---------------------------------------------------------------------------
# Game tree
# ---------------------------------------------------------------------------

class GameTree:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        self.gamedata = self.root / "lib" / "gamedata"
        self.src = self.root / "src"
        if not (self.src / "Makefile.src").exists():
            raise ValueError(f"{self.root} does not look like an Angband source tree")
        self.refs = ReferenceData(self.root)
        self.scripts = ScriptManager(self.root)
        self.scenarios = ScenarioManager(self)
        self._files: dict[str, DataFile] = {}
        self._mtimes: dict[str, Optional[int]] = {}
        self.lock = threading.RLock()
        self.build = BuildManager(self)

    def _mtime(self, path: Path) -> Optional[int]:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def sync(self, typ: str) -> None:
        """Record that we just wrote this file, so it is not reloaded."""
        from .schemas import SCHEMAS
        path = self.gamedata / SCHEMAS[typ]["file"]
        self._mtimes[typ] = self._mtime(path)

    def file(self, typ: str) -> DataFile:
        from .schemas import SCHEMAS
        with self.lock:
            schema = SCHEMAS[typ]
            path = self.gamedata / schema["file"]
            mtime = self._mtime(path)
            if typ in self._files and self._mtimes.get(typ) != mtime:
                # Someone edited the file outside the editor; drop the cache.
                self._files.pop(typ, None)
            if typ not in self._files:
                df = DataFile(path, schema.get("start", ["name"]),
                              schema.get("defaults_key"))
                df.load()
                self._files[typ] = df
                self._mtimes[typ] = mtime
            return self._files[typ]

    def reload(self, typ: Optional[str] = None) -> None:
        with self.lock:
            if typ is None:
                self._files.clear()
                self._mtimes.clear()
            else:
                self._files.pop(typ, None)
                self._mtimes.pop(typ, None)

    def schema(self, typ: str) -> dict[str, Any]:
        from .schemas import SCHEMAS, resolve_schema
        if typ not in SCHEMAS:
            raise KeyError(typ)
        return resolve_schema(SCHEMAS[typ], self.refs)

    def summaries(self, typ: str) -> list[dict[str, Any]]:
        from .schemas import SCHEMAS, resolve_schema
        schema = SCHEMAS[typ]
        df = self.file(typ)
        title_key = schema.get("title_key", "name")
        out = []
        for i, r in enumerate(df.records):
            name = r.value(title_key) or r.value("code")
            if not name and r.kind == "defaults":
                name = "(defaults)"
            item = {
                "index": i,
                "name": name,
                "kind": r.kind,
            }
            for extra in schema.get("summary_fields", []):
                item[extra] = r.value(extra)
            out.append(item)
        return out

    def get_record(self, typ: str, index: int) -> Record:
        df = self.file(typ)
        if index < 0 or index >= len(df.records):
            raise IndexError(index)
        return df.records[index]

    def record_payload(self, typ: str, index: int) -> dict[str, Any]:
        from .schemas import SCHEMAS
        schema = self.schema(typ)
        rec = self.get_record(typ, index)
        values: dict[str, list[str]] = {}
        for f in rec.fields:
            if f.is_comment:
                continue
            values.setdefault(f.key, []).append(f.value)
        groups = {}
        for g in schema.get("groups", []):
            if g.get("kind") == "group":
                groups[g["id"]] = self._parse_group(rec, g)
        title_key = SCHEMAS[typ].get("title_key", "name")
        name = rec.value(title_key) or rec.value("code")
        if not name and rec.kind == "defaults":
            name = "(defaults)"
        return {
            "type": typ,
            "index": index,
            "name": name,
            "kind": rec.kind,
            "values": values,
            "groups": groups,
            "fields": [
                {"key": f.key, "value": f.value, "raw": f.raw,
                 "is_comment": f.is_comment}
                for f in rec.fields
            ],
            "script": self.script_payload(typ, name),
        }

    def _parse_group(self, rec: Record, group: dict[str, Any]) -> list[dict[str, str]]:
        parse = group.get("parse")
        if parse:
            return parse(rec)
        return []

    # -- scripts ----------------------------------------------------------
    def _script_type(self, typ: str) -> str:
        return "room" if typ == "room_template" else typ

    def script_payload(self, typ: str, name: str) -> dict[str, Any]:
        if typ in ("class", "raw"):
            return {"available": False}
        hook_type = self._script_type(typ)
        text = self.scripts.read(hook_type, name)
        return {
            "available": hook_type in ("object", "monster", "trap", "vault",
                                       "room", "scenario", "global"),
            "exists": bool(text),
            "text": text,
        }

    # -- save/update ------------------------------------------------------
    def save_record(self, typ: str, index: Optional[int],
                    values: dict[str, list[str]],
                    groups: dict[str, list[dict[str, str]]],
                    create: bool = False) -> dict[str, Any]:
        from .schemas import SCHEMAS
        schema = SCHEMAS[typ]
        df = self.file(typ)
        with self.lock:
            old_name = None
            if create:
                rec = Record()
                rec.leading = [df.newline]
                index = len(df.records)
                df.add_record(rec)
            else:
                if index is None or index < 0 or index >= len(df.records):
                    raise IndexError(index)
                rec = df.records[index]
                title_key = schema.get("title_key", "name")
                old_name = rec.value(title_key) or rec.value("code")

            # Simple fields.  Skip directives whose value is unchanged so a
            # no-op save does not reflow repeated lines (e.g. monster_base
            # spreads its flags over several 'flags:' lines for readability).
            for key, vals in (values or {}).items():
                if self._same_values(typ, rec, key, vals):
                    continue
                rec.set_field(key, vals, df.newline)

            # Structured groups.
            for g in schema.get("groups", []):
                if g.get("kind") != "group":
                    continue
                gid = g["id"]
                if gid not in (groups or {}):
                    continue
                items = groups[gid]
                lines = g["serialize"](items)
                current = [f.raw.rstrip("\r\n") for f in rec.fields
                           if not f.is_comment and f.key in g["keys"]]
                if current == [f"{k}:{v}" for k, v in lines]:
                    continue
                rec.replace_group(g["keys"], lines, df.newline)

            df.save()
            self.sync(typ)

            title_key = schema.get("title_key", "name")
            new_name = rec.value(title_key) or rec.value("code")
            if not new_name and rec.kind == "defaults":
                new_name = "(defaults)"
            if old_name and new_name and old_name != new_name and not create:
                self.scripts.rename(self._script_type(typ), old_name, new_name)

            return {
                "index": index,
                "name": new_name,
                "record": self.record_payload(typ, index),
            }

    def _same_values(self, typ: str, rec: Record, key: str,
                     values: list[str]) -> bool:
        """True when new values are semantically identical to the record's."""
        current = rec.values(key)
        if current == values:
            return True
        from .schemas import SCHEMAS
        kind = None
        for f in SCHEMAS[typ].get("fields", []):
            if f.get("key") == key and f.get("kind") != "group":
                kind = f.get("kind")
                break
        if kind == "flags":
            def tokens(items: list[str]) -> set[str]:
                return {t.strip() for item in items
                        for t in item.split("|") if t.strip()}
            return tokens(current) == tokens(values)
        return False

    def delete_record(self, typ: str, index: int) -> dict[str, Any]:
        from .schemas import SCHEMAS
        schema = SCHEMAS[typ]
        df = self.file(typ)
        with self.lock:
            rec = df.records[index] if 0 <= index < len(df.records) else None
            if rec is None:
                raise IndexError(index)
            name = rec.value(schema.get("title_key", "name")) or rec.value("code")
            df.delete_record(index)
            df.save()
            self.sync(typ)
            if name:
                self.scripts.delete(self._script_type(typ), name, remove_file=False)
            return {"deleted": True, "name": name}

    def duplicate_record(self, typ: str, index: int) -> dict[str, Any]:
        from .schemas import SCHEMAS
        schema = SCHEMAS[typ]
        df = self.file(typ)
        with self.lock:
            src = df.records[index]
            rec = src.duplicate()
            # Ensure the name is unique-ish.
            title_key = schema.get("title_key", "name")
            name = rec.value(title_key)
            if name:
                n = 2
                while df.find_by_value(title_key, name):
                    if n == 2:
                        name = name + " (copy)"
                    else:
                        name = re.sub(r" \(copy(?: \d+)?\)$", "", name)
                        name = f"{name} (copy {n})"
                    n += 1
                rec.set_field(title_key, [name], df.newline)
            rec.leading = [df.newline]
            df.add_record(rec, index + 1)
            df.save()
            self.sync(typ)
            return {"index": index + 1, "name": rec.value(title_key)}

    # -- maps -------------------------------------------------------------
    def map_payload(self, typ: str, index: int) -> dict[str, Any]:
        rec = self.get_record(typ, index)
        rows = _to_int(rec.value("rows"), 0)
        cols = _to_int(rec.value("columns"), 0)
        dlines = rec.values("D")
        grid = []
        for y in range(max(rows, len(dlines))):
            line = dlines[y] if y < len(dlines) else ""
            line = line.ljust(max(cols, len(line)))[:max(cols, len(line))]
            grid.append(line)
        if rows and cols:
            grid = [(grid[y] if y < len(grid) else "").ljust(cols)[:cols]
                    for y in range(rows)]
        return {
            "rows": rows or len(grid),
            "columns": cols or (len(grid[0]) if grid else 0),
            "grid": grid,
        }

    def save_map(self, typ: str, index: int, rows: int, columns: int,
                 grid: list[str], values: dict[str, list[str]]) -> dict[str, Any]:
        df = self.file(typ)
        with self.lock:
            rec = self.get_record(typ, index)
            rec.set_field("rows", [str(rows)], df.newline)
            rec.set_field("columns", [str(columns)], df.newline)
            dlines = []
            for y in range(rows):
                line = grid[y] if y < len(grid) else ""
                dlines.append(line.ljust(columns)[:columns])
            rec.set_field("D", dlines, df.newline)
            for key, vals in (values or {}).items():
                if key in ("rows", "columns", "D"):
                    continue
                rec.set_field(key, vals, df.newline)
            df.save()
            self.sync(typ)
            return {"index": index, "map": self.map_payload(typ, index)}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class Validator:
    def __init__(self, tree: GameTree):
        self.tree = tree

    def validate_all(self) -> list[dict[str, Any]]:
        from .schemas import SCHEMAS
        out: list[dict[str, Any]] = []
        for typ in SCHEMAS:
            try:
                out.extend(self.validate_type(typ))
            except Exception as exc:  # keep the UI alive on a broken file
                out.append({
                    "severity": "error", "type": typ, "index": -1,
                    "field": "", "message": f"could not read file: {exc}",
                })
        return out

    def validate_type(self, typ: str) -> list[dict[str, Any]]:
        from .schemas import SCHEMAS, resolve_schema
        schema = resolve_schema(SCHEMAS[typ], self.tree.refs)
        df = self.tree.file(typ)
        out: list[dict[str, Any]] = []
        names: dict[str, list[int]] = {}

        for i, rec in enumerate(df.records):
            title = rec.value(schema.get("title_key", "name")) or rec.value("code")
            scope = rec.value("type") if typ == "object" else ""
            if typ == "ego_item":
                scope = "|".join(rec.values("type"))
            names.setdefault((title, scope), []).append(i)
            out.extend(self._validate_record(typ, schema, rec, i))

        for (name, scope), indices in names.items():
            if name and len(indices) > 1:
                # One warning per duplicated name; the upstream data has
                # intentional duplicates (e.g. several "Round" vaults).
                out.append({
                    "severity": "warning", "type": typ, "index": indices[0],
                    "field": schema.get("title_key", "name"),
                    "message": (f"duplicate name '{name}' ({len(indices)} records"
                                + (f" of type '{scope}'" if scope else "") + ")"),
                })
        return out

    def _validate_record(self, typ: str, schema: dict[str, Any],
                         rec: Record, index: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []

        def err(field_name: str, message: str, severity: str = "error") -> None:
            out.append({"severity": severity, "type": typ, "index": index,
                        "field": field_name, "message": message})

        known = set()
        is_defaults = rec.kind == "defaults"
        if is_defaults:
            known.add("default")
        for g in schema.get("fields", []):
            if g.get("kind") == "group":
                known.update(g.get("keys", []))
                continue
            key = g.get("key")
            if not key:
                continue
            known.add(key)
            vals = rec.values(key)
            if g.get("required") and not is_defaults and not any(v.strip() for v in vals):
                err(key, f"required field '{g.get('label', key)}' is empty")
                continue
            if not vals:
                continue
            for v in vals:
                self._validate_value(g, v, err)

        for key in rec.keys():
            if key not in known and key not in ("D",):
                err(key, f"unknown directive '{key}' for this file", "warning")

        # Type-specific checks.
        if typ in ("object", "artifact", "ego_item"):
            tval = rec.value("type") or rec.value("item").split(":")[0]
            if typ == "object" and tval:
                if tval not in self.tree.refs.tvals:
                    err("type", f"unknown tval '{tval}'")
            if typ == "object" and tval:
                melee = {"sword", "hafted", "polearm", "digger", "shot",
                         "arrow", "bolt"}
                armor = {"boots", "gloves", "helm", "crown", "shield", "cloak",
                         "soft armor", "hard armor", "dragon armor"}
                title = rec.value("name") or ""
                if tval in melee and not rec.values("attack") and not title.startswith("<"):
                    err("attack", "weapon has no attack line", "warning")
                if tval in armor and not rec.values("armor"):
                    err("armor", "armour has no armor line", "warning")

        if typ == "monster":
            base = rec.value("base")
            if base and base not in self.tree.refs.monster_bases:
                err("base", f"unknown monster base '{base}'")
            race = rec.value("name")
            if race and race.startswith("<"):
                pass
            for spell in _split_flags(" | ".join(rec.values("spells"))):
                if spell and spell not in self.tree.refs.get("monster_spells"):
                    err("spells", f"unknown monster spell '{spell}'")

        if typ == "trap":
            name = rec.value("name")
            if name.count(":") != 1:
                err("name", "trap name must be 'internal:display'")

        if typ in ("vault", "room"):
            rows = _to_int(rec.value("rows"), -1)
            cols = _to_int(rec.value("columns"), -1)
            dlines = rec.values("D")
            if rows < 0 or cols < 0:
                err("rows", "rows and columns must be non-negative integers")
            else:
                if len(dlines) != rows:
                    err("D", f"{len(dlines)} D lines but rows is {rows}")
                for n, line in enumerate(dlines, 1):
                    if len(line) != cols:
                        err("D", f"D line {n} has {len(line)} columns, expected {cols}")

        if typ == "monster_spell":
            name = rec.value("name")
            if name and name not in self.tree.refs.get("monster_spells"):
                err("name", f"monster spell '{name}' is not in list-mon-spells.h")

        if typ == "quest":
            race = rec.value("race")
            if race and race not in self.tree.refs.monster_names:
                err("race", f"unknown monster race '{race}'")

        if typ == "dungeon_profile":
            name = rec.value("name")
            if name and name not in self.tree.refs.dun_profiles:
                err("name", f"profile '{name}' is not in list-dun-profiles.h")

        # Script check.
        title = rec.value(schema.get("title_key", "name")) or rec.value("code")
        if title and typ in ("object", "monster", "trap", "vault", "room_template"):
            text = self.tree.scripts.read(self.tree._script_type(typ), title)
            if text:
                for e in self.tree.scripts.validate_lua(text):
                    err("script", f"Lua: {e}", "warning")
        return out

    def _validate_value(self, f: dict[str, Any], value: str, err) -> None:
        key = f.get("key", "")
        kind = f.get("kind", "text")
        label = f.get("label", key)
        if kind == "int" and value != "" and not INT_RE.match(value):
            err(key, f"'{label}' must be an integer, got '{value}'")
        elif kind == "dice" and value != "" and not DICE_RE.match(value):
            err(key, f"'{label}' is not a valid dice expression: '{value}'")
        elif kind == "graphics":
            # A symbol may itself be a colon (terrain uses '::W'), so split
            # from the right.  The colour may be a code character or a name.
            if ":" not in value:
                err(key, f"'{label}' must be 'symbol:colour', got '{value}'")
            else:
                symbol, colour = value.rsplit(":", 1)
                codes = {c["char"] for c in self.tree.refs.colors}
                names = {n.lower() for n in self.tree.refs.color_names}
                if len(symbol) != 1 or not colour:
                    err(key, f"'{label}' must be 'symbol:colour', got '{value}'")
                elif colour not in codes and colour.lower() not in names:
                    err(key, f"unknown colour '{colour}'")
        elif kind == "colorname":
            names = {n.lower() for n in self.tree.refs.color_names}
            if value and len(value) > 1 and value.lower() not in names:
                err(key, f"'{value}' is not a known colour name")
        elif kind == "char" and len(value) > 1:
            err(key, f"'{label}' must be a single character, got '{value}'")
        elif kind == "flags":
            allowed = set(f.get("options") or [])
            for flag in _split_flags(value):
                if flag and allowed and flag not in allowed:
                    err(key, f"unknown flag '{flag}' for '{label}'")
        elif kind == "enum":
            opts = f.get("options") or []
            if key == "tval" and value == "0":
                return  # 0 means "no treasure" in room templates
            if key == "shape":
                # The game resolves shapes with a case-insensitive substring
                # match (lookup_monster()), so 'giant' may mean 'hill giant'.
                needle = value.lower()
                if any(needle in name.lower() for name in opts):
                    return
            if opts and value not in opts:
                err(key, f"'{value}' is not a valid {label}", "warning")


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _split_flags(value: str) -> list[str]:
    return [v.strip() for v in re.split(r"[|]", value or "") if v.strip()]


# ---------------------------------------------------------------------------
# Build runner
# ---------------------------------------------------------------------------

class BuildManager:
    def __init__(self, tree: GameTree):
        self.tree = tree
        self.lock = threading.RLock()
        self.proc: Optional[subprocess.Popen] = None
        self.log: list[str] = []
        self.status = "idle"  # idle | running | success | failed
        self.started = 0.0
        self.finished = 0.0
        self.binary: Optional[str] = None
        self.error: Optional[str] = None

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "status": self.status,
                "log": "".join(self.log)[-200000:],
                "started": self.started,
                "finished": self.finished,
                "binary": self.binary,
                "error": self.error,
                "running": self.status == "running",
            }

    def start(self, jobs: Optional[int] = None, clean: bool = False) -> bool:
        with self.lock:
            if self.status == "running":
                return False
            self.log = []
            self.status = "running"
            self.started = time.time()
            self.finished = 0.0
            self.binary = None
            self.error = None
            t = threading.Thread(target=self._run, args=(jobs, clean), daemon=True)
            t.start()
            return True

    def _append(self, text: str) -> None:
        with self.lock:
            self.log.append(text)
            if len(self.log) > 20000:
                self.log = self.log[-10000:]

    def _run(self, jobs: Optional[int], clean: bool) -> None:
        try:
            root = self.tree.root
            if not (root / "Makefile").exists() or not (root / "config.status").exists():
                self._append("$ ./autogen.sh\n")
                self._exec(["./autogen.sh"], root)
                self._append("$ ./configure --with-no-install --disable-x11 --disable-sdl2 --disable-sdl\n")
                self._exec(["./configure", "--with-no-install", "--disable-x11",
                            "--disable-sdl2", "--disable-sdl"], root)

            if clean:
                self._append("$ make clean\n")
                self._exec(["make", "clean"], root)

            cmd = ["make", f"-j{jobs or os.cpu_count() or 2}"]
            self._append("$ " + " ".join(cmd) + "\n")
            self._exec(cmd, root)

            src = root / "src" / "angband"
            if not src.exists():
                raise RuntimeError("build finished but src/angband was not produced")
            dist = root / "dist"
            dist.mkdir(exist_ok=True)
            shutil.copy2(src, dist / "angband")
            shutil.copy2(src, root / "angband")
            os.chmod(dist / "angband", 0o755)
            os.chmod(root / "angband", 0o755)
            self.binary = str(dist / "angband")
            self._append(f"\nExecutable: {self.binary}\n")
            with self.lock:
                self.status = "success"
                self.finished = time.time()
        except Exception as exc:
            self.error = str(exc)
            self._append(f"\nBUILD FAILED: {exc}\n")
            with self.lock:
                self.status = "failed"
                self.finished = time.time()

    def _exec(self, cmd: list[str], cwd: Path) -> None:
        env = dict(os.environ)
        env.setdefault("TERM", "dumb")
        self.proc = subprocess.Popen(
            cmd, cwd=str(cwd), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1, env=env,
        )
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._append(strip_ansi(line))
        rc = self.proc.wait()
        self.proc = None
        if rc != 0:
            raise RuntimeError(f"command failed ({rc}): {' '.join(cmd)}")


# ---------------------------------------------------------------------------
# Raw file helpers
# ---------------------------------------------------------------------------

class RawFiles:
    def __init__(self, tree: GameTree):
        self.tree = tree
        self.dir = tree.gamedata

    def list(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.dir.glob("*.txt")):
            out.append({"name": p.name, "size": p.stat().st_size})
        return out

    def path_for(self, name: str) -> Path:
        # Only allow simple file names in lib/gamedata.
        if not re.match(r"^[A-Za-z0-9_.-]+\.txt$", name):
            raise ValueError("invalid file name")
        path = (self.dir / name).resolve()
        if path.parent != self.dir.resolve():
            raise ValueError("invalid file name")
        return path

    def read(self, name: str) -> str:
        return read_text(self.path_for(name))

    def save(self, name: str, text: str) -> None:
        path = self.path_for(name)
        if path.exists():
            bdir = path.parent / "backups"
            bdir.mkdir(exist_ok=True)
            shutil.copy2(path, bdir / f"{path.name}.{now_stamp()}.bak")
        write_text(path, text)
        self.tree.reload()
