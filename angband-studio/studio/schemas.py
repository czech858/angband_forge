"""
Editor schemas.

A schema is intentionally small and declarative.  The server resolves the
symbolic option lists (tvals, flags, effects, ...) from the live game tree and
the UI renders forms from that.  Group serializers turn structured rows into
the exact directive order Angband expects.
"""

from __future__ import annotations

import copy
from typing import Any, Callable


def field(key: str, label: str, kind: str = "text", section: str = "General",
          **kw: Any) -> dict[str, Any]:
    d = {"key": key, "label": label, "kind": kind, "section": section}
    d.update(kw)
    return d


def group(gid: str, label: str, keys: list[str],
          item_fields: list[dict[str, Any]],
          serialize: Callable[[list[dict[str, str]]], list[tuple[str, str]]],
          parse: Callable[[Any], list[dict[str, str]]],
          section: str = "General", **kw: Any) -> dict[str, Any]:
    d = {
        "key": gid,
        "id": gid,
        "label": label,
        "kind": "group",
        "keys": keys,
        "item_fields": item_fields,
        "serialize": serialize,
        "parse": parse,
        "section": section,
    }
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# Shared serializers
# ---------------------------------------------------------------------------

def _parts(value: str, n: int) -> list[str]:
    p = value.split(":")
    p += [""] * (n - len(p))
    return p[:n]


def _join_trim(parts: list[str]) -> str:
    while parts and parts[-1] == "":
        parts.pop()
    return ":".join(parts)


def serialize_triple(key: str):
    def _ser(items: list[dict[str, str]]) -> list[tuple[str, str]]:
        return [(key, _join_trim([i.get("a", ""), i.get("b", ""), i.get("c", "")]))
                for i in items if any(i.get(k, "") for k in ("a", "b", "c"))]
    return _ser


def parse_triple(key: str):
    def _parse(rec) -> list[dict[str, str]]:
        out = []
        for v in rec.values(key):
            a, b, c = _parts(v, 3)
            out.append({"a": a, "b": b, "c": c})
        return out
    return _parse


def serialize_pair(key: str):
    def _ser(items: list[dict[str, str]]) -> list[tuple[str, str]]:
        return [(key, _join_trim([i.get("a", ""), i.get("b", "")]))
                for i in items if any(i.get(k, "") for k in ("a", "b"))]
    return _ser


def parse_pair(key: str):
    def _parse(rec) -> list[dict[str, str]]:
        out = []
        for v in rec.values(key):
            a, b = _parts(v, 2)
            out.append({"a": a, "b": b})
        return out
    return _parse


TRIPLE_FIELDS = [
    field("a", "A", "text"),
    field("b", "B", "text"),
    field("c", "C", "text"),
]
PAIR_FIELDS = [field("a", "A", "text"), field("b", "B", "text")]


# -- attack / armor ---------------------------------------------------------

def serialize_attack(items):
    return [("attack", f"{i.get('dice','')}:{i.get('to_hit','0')}:{i.get('to_dam','0')}")
            for i in items]


def parse_attack(rec):
    out = []
    for v in rec.values("attack"):
        dice, to_h, to_d = _parts(v, 3)
        out.append({"dice": dice, "to_hit": to_h or "0", "to_dam": to_d or "0"})
    return out


def serialize_armor(items):
    return [("armor", f"{i.get('base','0')}:{i.get('plus','0')}") for i in items]


def parse_armor(rec):
    out = []
    for v in rec.values("armor"):
        base, plus = _parts(v, 2)
        out.append({"base": base or "0", "plus": plus or "0"})
    return out


# -- alloc ------------------------------------------------------------------

def serialize_alloc(items):
    out = []
    for i in items:
        common = i.get("commonness", "")
        lo = i.get("min", "")
        hi = i.get("max", "")
        if not common and not lo and not hi:
            continue
        out.append(("alloc", f"{common}:{lo} to {hi}"))
    return out


def parse_alloc(rec):
    out = []
    for v in rec.values("alloc"):
        m = v.split(":", 1)
        common = m[0] if m else ""
        rest = m[1] if len(m) > 1 else ""
        lo, hi = "", ""
        mm = rest.split(" to ")
        if len(mm) == 2:
            lo, hi = mm
        elif rest:
            lo = rest
        out.append({"commonness": common, "min": lo.strip(), "max": hi.strip()})
    return out


# -- effects ----------------------------------------------------------------

def serialize_effects(key: str = "effect", dice_key: str = "dice",
                      expr_key: str = "expr", yx_key: str = "effect-yx"):
    def _ser(items):
        out = []
        for i in items:
            name = (i.get("effect") or "").strip()
            if not name:
                continue
            parts = [name,
                     (i.get("subtype") or "").strip(),
                     (i.get("radius") or "").strip(),
                     (i.get("other") or "").strip()]
            out.append((key, _join_trim(parts)))
            y = (i.get("y") or "").strip()
            x = (i.get("x") or "").strip()
            if y or x:
                out.append((yx_key, f"{y or '0'}:{x or '0'}"))
            if (i.get("dice") or "").strip():
                out.append((dice_key, i["dice"].strip()))
            if (i.get("expr") or "").strip():
                out.append((expr_key, i["expr"].strip()))
        return out
    return _ser


def parse_effects(key: str = "effect", dice_key: str = "dice",
                  expr_key: str = "expr", yx_key: str = "effect-yx"):
    def _parse(rec):
        out = []
        current = None
        for f in rec.fields:
            if f.is_comment:
                continue
            if f.key == key:
                p = _parts(f.value, 4)
                current = {"effect": p[0], "subtype": p[1], "radius": p[2],
                           "other": p[3], "dice": "", "expr": "", "y": "", "x": ""}
                out.append(current)
            elif current is not None and f.key == dice_key:
                current["dice"] = f.value
            elif current is not None and f.key == expr_key:
                current["expr"] = f.value
            elif current is not None and f.key == yx_key:
                y, x = _parts(f.value, 2)
                current["y"], current["x"] = y, x
        return out
    return _parse


EFFECT_FIELDS = [
    field("effect", "Effect", "text"),
    field("subtype", "Subtype", "text"),
    field("radius", "Radius", "int"),
    field("other", "Other", "int"),
    field("dice", "Dice", "dice"),
    field("expr", "Expr", "text"),
    field("y", "Y", "int"),
    field("x", "X", "int"),
]


# -- blows / drops / friends ------------------------------------------------

def serialize_blows(items):
    return [("blow", _join_trim([i.get("method", ""), i.get("effect", ""),
                                 i.get("dice", "")]))
            for i in items if i.get("method")]


def parse_blows(rec):
    out = []
    for v in rec.values("blow"):
        method, effect, dice = _parts(v, 3)
        out.append({"method": method, "effect": effect, "dice": dice})
    return out


def serialize_drops(key: str = "drop"):
    def _ser(items):
        return [(key, f"{i.get('tval','')}:{i.get('name','')}:{i.get('chance','')}:"
                     f"{i.get('min','')}:{i.get('max','')}")
                for i in items if i.get("tval")]
    return _ser


def parse_drops(key: str = "drop"):
    def _parse(rec):
        out = []
        for v in rec.values(key):
            tval, name, chance, lo, hi = _parts(v, 5)
            out.append({"tval": tval, "name": name, "chance": chance,
                        "min": lo, "max": hi})
        return out
    return _parse


def serialize_drop_bases(items):
    return [("drop-base",
             f"{i.get('tval','')}:{i.get('chance','')}:{i.get('min','')}:{i.get('max','')}")
            for i in items if i.get("tval")]


def parse_drop_bases(rec):
    out = []
    for v in rec.values("drop-base"):
        tval, chance, lo, hi = _parts(v, 4)
        out.append({"tval": tval, "chance": chance, "min": lo, "max": hi})
    return out


def serialize_friends(key: str = "friends"):
    def _ser(items):
        out = []
        for i in items:
            if not i.get("name"):
                continue
            parts = [i.get("chance", ""), i.get("number", ""), i.get("name", "")]
            role = (i.get("role") or "").strip()
            if role:
                parts.append(role)
            out.append((key, ":".join(parts)))
        return out
    return _ser


def parse_friends(key: str = "friends"):
    def _parse(rec):
        out = []
        for v in rec.values(key):
            p = v.split(":")
            while len(p) < 3:
                p.append("")
            out.append({"chance": p[0], "number": p[1], "name": p[2],
                        "role": p[3] if len(p) > 3 else ""})
        return out
    return _parse


# -- values / curses / brands / slays ---------------------------------------

def serialize_values(key: str = "values"):
    def _ser(items):
        entries = []
        for i in items:
            label = (i.get("label") or "").strip()
            value = (i.get("value") or "").strip()
            if not label:
                continue
            entries.append(f"{label}[{value}]")
        return [(key, " | ".join(entries))] if entries else []
    return _ser


def parse_values(key: str = "values"):
    def _parse(rec):
        out = []
        for v in rec.values(key):
            for part in v.split("|"):
                part = part.strip()
                if not part:
                    continue
                label = part
                value = ""
                if "[" in part and part.endswith("]"):
                    label, value = part[:-1].split("[", 1)
                out.append({"label": label, "value": value})
        return out
    return _parse


def serialize_curses(items):
    return [("curse", f"{i.get('name','')}:{i.get('power','')}")
            for i in items if i.get("name")]


def parse_curses(rec):
    out = []
    for v in rec.values("curse"):
        name, power = _parts(v, 2)
        out.append({"name": name, "power": power})
    return out


def serialize_single(key: str):
    def _ser(items):
        return [(key, i.get("value", "")) for i in items if i.get("value")]
    return _ser


def parse_single(key: str):
    def _parse(rec):
        return [{"value": v} for v in rec.values(key)]
    return _parse


# -- dungeon profile --------------------------------------------------------

def serialize_ints(key: str, names: list[str]):
    def _ser(items):
        out = []
        for i in items:
            vals = [i.get(n, "0") for n in names]
            out.append((key, ":".join(vals)))
        return out
    return _ser


def parse_ints(key: str, names: list[str]):
    def _parse(rec):
        out = []
        for v in rec.values(key):
            p = _parts(v, len(names))
            out.append({n: p[idx] for idx, n in enumerate(names)})
        return out
    return _parse


def serialize_rooms(items):
    out = []
    for i in items:
        if not i.get("name"):
            continue
        parts = [i.get("name", ""), i.get("rating", ""), i.get("height", ""),
                 i.get("width", ""), i.get("level", ""), i.get("pit", ""),
                 i.get("rarity", ""), i.get("cutoff", "")]
        out.append(("room", ":".join(parts)))
    return out


def parse_rooms(rec):
    out = []
    for v in rec.values("room"):
        p = _parts(v, 8)
        out.append({"name": p[0], "rating": p[1], "height": p[2], "width": p[3],
                    "level": p[4], "pit": p[5], "rarity": p[6], "cutoff": p[7]})
    return out


# -- generic flags list -----------------------------------------------------

def serialize_flags_field(key: str):
    def _ser(items):
        values = [i.get("value", "") for i in items if i.get("value")]
        return [(key, " | ".join(values))] if values else []
    return _ser


def parse_flags_field(key: str):
    def _parse(rec):
        vals = []
        for line in rec.values(key):
            for part in line.split("|"):
                part = part.strip()
                if part:
                    vals.append({"value": part})
        return vals
    return _parse


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

OBJECT_FLAGS = "object_flags"
MONSTER_FLAGS = "monster_flags"
TRAP_FLAGS = "trap_flags"
ROOM_FLAGS = "room_flags"
TERRAIN_FLAGS = "terrain_flags"
MONSTER_SPELLS = "monster_spells"

SCHEMAS: dict[str, dict[str, Any]] = {}

# -- object_base ------------------------------------------------------------
SCHEMAS["object_base"] = {
    "file": "object_base.txt",
    "label": "Object Bases",
    "singular": "Object Base",
    "title_key": "name",
    "start": ["name", "default"],
    "defaults_key": "default",
    "summary_fields": ["graphics"],
    "fields": [
        field("name", "Name (tval:display name)", "text", "Identity",
              required=True, wide=True,
              help="Format: tval:display name, e.g. 'sword:Bladed weapon~'"),
        field("graphics", "Graphics (colour name)", "colorname", "Identity"),
        field("break", "Break chance", "int", "Identity"),
        field("max-stack", "Max stack", "int", "Identity"),
        field("flags", "Default flags", "flags", "Identity",
              flag_set=OBJECT_FLAGS),
    ],
}

# -- object -----------------------------------------------------------------
SCHEMAS["object"] = {
    "file": "object.txt",
    "label": "Objects",
    "singular": "Object",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["type", "level", "weight", "cost"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True,
              help="& and ~ are grammar markers. Use |singular|plural| for irregular plurals."),
        field("type", "Base type", "enum", "Identity", options_key="tvals",
              required=True),
        field("graphics", "Graphics", "graphics", "Identity"),
        field("level", "Level", "int", "Identity"),
        field("weight", "Weight (1/10 lb)", "int", "Identity"),
        field("cost", "Cost", "int", "Identity"),
        field("pval", "Pval", "int", "Identity"),
        group("alloc", "Allocation", ["alloc"],
              [field("commonness", "Commonness", "int"),
               field("min", "Min depth", "int"),
               field("max", "Max depth", "int")],
              serialize_alloc, parse_alloc, "Identity"),
        group("attack", "Attack", ["attack"],
              [field("dice", "Damage dice", "dice"),
               field("to_hit", "To hit", "int"),
               field("to_dam", "To dam", "int")],
              serialize_attack, parse_attack, "Combat"),
        group("armor", "Armor", ["armor"],
              [field("base", "Base AC", "int"),
               field("plus", "Plus AC", "int")],
              serialize_armor, parse_armor, "Combat"),
        field("power", "Effect power", "int", "Combat"),
        field("charges", "Charges (dice)", "dice", "Combat"),
        field("pile", "Pile (chance:dice)", "text", "Combat"),
        field("time", "Activation time", "text", "Combat"),
        group("effects", "Effects (on use / activate)",
              ["effect", "effect-yx", "dice", "expr"],
              EFFECT_FIELDS, serialize_effects(), parse_effects(), "Effects"),
        field("msg", "Use message", "text", "Effects"),
        field("vis-msg", "Visible use message", "text", "Effects"),
        field("desc", "Description", "desc", "Effects", wide=True),
        field("flags", "Object flags", "flags", "Properties",
              flag_set=OBJECT_FLAGS),
        group("values", "Values / modifiers", ["values"],
              [field("label", "Label", "text"),
               field("value", "Value", "text")],
              serialize_values(), parse_values(), "Properties"),
        group("brands", "Brands", ["brand"],
              [field("value", "Brand code", "enum", options_key="brands")],
              serialize_single("brand"), parse_single("brand"), "Properties"),
        group("slays", "Slays", ["slay"],
              [field("value", "Slay code", "enum", options_key="slays")],
              serialize_single("slay"), parse_single("slay"), "Properties"),
        group("curses", "Curses", ["curse"],
              [field("name", "Curse", "enum", options_key="curses"),
               field("power", "Power", "int")],
              serialize_curses, parse_curses, "Properties"),
    ],
}

# -- ego item ---------------------------------------------------------------
SCHEMAS["ego_item"] = {
    "file": "ego_item.txt",
    "label": "Ego Items",
    "singular": "Ego Item",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["type"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True),
        field("info", "Info (cost:rating)", "text", "Identity"),
        field("type", "Base type", "enum", "Identity", options_key="tvals"),
        field("item", "Item (tval:sval)", "text", "Identity"),
        field("act", "Activation", "text", "Identity", options_key="activations"),
        field("time", "Activation time", "text", "Identity"),
        group("alloc", "Allocation", ["alloc"],
              [field("commonness", "Commonness", "int"),
               field("min", "Min depth", "int"),
               field("max", "Max depth", "int")],
              serialize_alloc, parse_alloc, "Identity"),
        group("combat", "Combat", ["combat"],
              [field("a", "To hit", "int"), field("b", "To dam", "int"),
               field("c", "To AC", "int")],
              serialize_triple("combat"), parse_triple("combat"), "Combat"),
        group("min_combat", "Minimum combat", ["min-combat"],
              [field("a", "To hit", "int"), field("b", "To dam", "int"),
               field("c", "To AC", "int")],
              serialize_triple("min-combat"), parse_triple("min-combat"), "Combat"),
        field("flags", "Flags", "flags", "Properties", flag_set=OBJECT_FLAGS),
        field("flags-off", "Flags off", "flags", "Properties",
              flag_set=OBJECT_FLAGS),
        group("values", "Values", ["values"],
              [field("label", "Label", "text"), field("value", "Value", "text")],
              serialize_values(), parse_values(), "Properties"),
        group("min_values", "Minimum values", ["min-values"],
              [field("label", "Label", "text"), field("value", "Value", "text")],
              serialize_values("min-values"), parse_values("min-values"),
              "Properties"),
        group("brands", "Brands", ["brand"],
              [field("value", "Brand code", "enum", options_key="brands")],
              serialize_single("brand"), parse_single("brand"), "Properties"),
        group("slays", "Slays", ["slay"],
              [field("value", "Slay code", "enum", options_key="slays")],
              serialize_single("slay"), parse_single("slay"), "Properties"),
        group("curses", "Curses", ["curse"],
              [field("name", "Curse", "enum", options_key="curses"),
               field("power", "Power", "int")],
              serialize_curses, parse_curses, "Properties"),
        field("desc", "Description", "desc", "Description", wide=True),
    ],
}

# -- artifact ---------------------------------------------------------------
SCHEMAS["artifact"] = {
    "file": "artifact.txt",
    "label": "Artifacts",
    "singular": "Artifact",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["base-object", "level"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True),
        field("base-object", "Base object (tval:name)", "text", "Identity",
              wide=True,
              help="Format: tval:object name, e.g. 'sword:Dagger'."),
        field("graphics", "Graphics", "graphics", "Identity"),
        field("level", "Level", "int", "Identity"),
        field("weight", "Weight", "int", "Identity"),
        field("cost", "Cost", "int", "Identity"),
        field("act", "Activation", "enum", "Identity", options_key="activations"),
        field("time", "Activation time", "text", "Identity"),
        group("alloc", "Allocation", ["alloc"],
              [field("commonness", "Commonness", "int"),
               field("min", "Min depth", "int"),
               field("max", "Max depth", "int")],
              serialize_alloc, parse_alloc, "Identity"),
        group("attack", "Attack", ["attack"],
              [field("dice", "Damage dice", "dice"),
               field("to_hit", "To hit", "int"),
               field("to_dam", "To dam", "int")],
              serialize_attack, parse_attack, "Combat"),
        group("armor", "Armor", ["armor"],
              [field("base", "Base AC", "int"), field("plus", "Plus AC", "int")],
              serialize_armor, parse_armor, "Combat"),
        field("msg", "Message", "text", "Effects"),
        field("flags", "Flags", "flags", "Properties", flag_set=OBJECT_FLAGS),
        group("values", "Values", ["values"],
              [field("label", "Label", "text"), field("value", "Value", "text")],
              serialize_values(), parse_values(), "Properties"),
        group("brands", "Brands", ["brand"],
              [field("value", "Brand code", "enum", options_key="brands")],
              serialize_single("brand"), parse_single("brand"), "Properties"),
        group("slays", "Slays", ["slay"],
              [field("value", "Slay code", "enum", options_key="slays")],
              serialize_single("slay"), parse_single("slay"), "Properties"),
        group("curses", "Curses", ["curse"],
              [field("name", "Curse", "enum", options_key="curses"),
               field("power", "Power", "int")],
              serialize_curses, parse_curses, "Properties"),
        field("desc", "Description", "desc", "Description", wide=True),
    ],
}

# -- monster_base -----------------------------------------------------------
SCHEMAS["monster_base"] = {
    "file": "monster_base.txt",
    "label": "Monster Bases",
    "singular": "Monster Base",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["pain"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True),
        field("glyph", "Glyph (one character)", "char", "Identity"),
        field("pain", "Pain index", "int", "Identity"),
        field("flags", "Base flags", "flags", "Identity",
              flag_set=MONSTER_FLAGS),
        field("desc", "Description", "desc", "Identity", wide=True),
    ],
}

# -- monster ----------------------------------------------------------------
SCHEMAS["monster"] = {
    "file": "monster.txt",
    "label": "NPCs & Monsters",
    "singular": "NPC / Monster",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["base", "depth", "hit-points", "speed"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True),
        field("plural", "Plural", "text", "Identity"),
        field("base", "Base template", "enum", "Identity",
              options_key="monster_bases", required=True),
        field("glyph", "Glyph (inherited from base)", "char", "Identity",
              readonly=True, hidden=True),
        field("color", "Colour", "color", "Identity"),
        field("shape", "Shape", "enum", "Identity", options_key="monster_names"),
        field("color-cycle", "Colour cycle", "text", "Identity"),
        field("mimic", "Mimic (tval:sval)", "text", "Identity"),
        field("speed", "Speed", "int", "Stats"),
        field("hit-points", "Hit points", "int", "Stats"),
        field("light", "Light", "int", "Stats"),
        field("hearing", "Hearing", "int", "Stats"),
        field("smell", "Smell", "int", "Stats"),
        field("armor-class", "Armor class", "int", "Stats"),
        field("sleepiness", "Sleepiness", "int", "Stats"),
        field("depth", "Depth", "int", "Stats"),
        field("rarity", "Rarity", "int", "Stats"),
        field("experience", "Experience", "int", "Stats"),
        field("spell-power", "Spell power", "int", "Stats"),
        field("spell-freq", "Spell frequency", "int", "Stats"),
        field("innate-freq", "Innate frequency", "int", "Stats"),
        group("blows", "Melee blows", ["blow"],
              [field("method", "Method", "enum", options_key="blow_methods"),
               field("effect", "Effect", "enum", options_key="blow_effects"),
               field("dice", "Dice", "dice")],
              serialize_blows, parse_blows, "Combat"),
        field("flags", "Flags", "flags", "Combat", flag_set=MONSTER_FLAGS),
        field("flags-off", "Flags off", "flags", "Combat",
              flag_set=MONSTER_FLAGS),
        field("spells", "Spells", "flags", "Combat", flag_set=MONSTER_SPELLS),
        field("message-vis", "Visible messages (spell:message)",
              "desc", "Combat", wide=True),
        field("message-invis", "Invisible messages (spell:message)",
              "desc", "Combat", wide=True),
        field("message-miss", "Miss messages (spell:message)",
              "desc", "Combat", wide=True),
        group("drops", "Drops", ["drop"],
              [field("tval", "Tval", "enum", options_key="tvals"),
               field("name", "Item name", "text"),
               field("chance", "Chance", "int"),
               field("min", "Min", "int"),
               field("max", "Max", "int")],
              serialize_drops(), parse_drops(), "Drops"),
        group("drop_bases", "Base drops", ["drop-base"],
              [field("tval", "Tval", "enum", options_key="tvals"),
               field("chance", "Chance", "int"),
               field("min", "Min", "int"),
               field("max", "Max", "int")],
              serialize_drops("drop-base"), parse_drops("drop-base"), "Drops"),
        group("friends", "Friends", ["friends"],
              [field("chance", "Chance", "int"),
               field("number", "Number", "text"),
               field("name", "Monster", "text"),
               field("role", "Role", "text")],
              serialize_friends(), parse_friends(), "Drops"),
        group("friends_bases", "Base friends", ["friends-base"],
              [field("chance", "Chance", "int"),
               field("number", "Number", "text"),
               field("name", "Base", "text"),
               field("role", "Role", "text")],
              serialize_friends("friends-base"),
              parse_friends("friends-base"), "Drops"),
        field("desc", "Description", "desc", "Description", wide=True),
    ],
}

# -- monster_spell ----------------------------------------------------------
SCHEMAS["monster_spell"] = {
    "file": "monster_spell.txt",
    "label": "Spells",
    "singular": "Monster Spell",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["hit"],
    "fields": [
        field("name", "Spell type", "enum", "Identity",
              options_key="monster_spells", required=True,
              help="Must match an RSF() name in src/list-mon-spells.h."),
        field("msgt", "Message type", "enum", "Identity",
              options_key="messages"),
        field("hit", "Base hit chance", "int", "Identity"),
        group("effects", "Effects", ["effect", "effect-yx", "dice", "expr"],
              EFFECT_FIELDS, serialize_effects(), parse_effects(), "Effects"),
        field("power-cutoff", "Power cutoff", "int", "Lore & Messages"),
        field("lore", "Lore", "desc", "Lore & Messages", wide=True),
        field("lore-color-base", "Base colour", "color", "Lore & Messages"),
        field("lore-color-resist", "Resist colour", "color", "Lore & Messages"),
        field("lore-color-immune", "Immune colour", "color", "Lore & Messages"),
        field("message-save", "Save messages", "desc", "Lore & Messages",
              wide=True),
        field("message-vis", "Visible messages", "desc", "Lore & Messages",
              wide=True),
        field("message-invis", "Invisible messages", "desc", "Lore & Messages",
              wide=True),
        field("message-miss", "Miss messages", "desc", "Lore & Messages",
              wide=True),
    ],
}

# -- trap -------------------------------------------------------------------
SCHEMAS["trap"] = {
    "file": "trap.txt",
    "label": "Traps",
    "singular": "Trap / Rune",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["graphics"],
    "fields": [
        field("name", "Name (internal:display)", "text", "Identity",
              required=True, wide=True,
              help="Example: 'pit:spiked pit'. The first part is the internal name."),
        field("graphics", "Graphics", "graphics", "Identity"),
        field("appear", "Appear (rarity:min depth:max number)", "text",
              "Identity"),
        field("visibility", "Visibility", "dice", "Identity"),
        field("flags", "Trap flags", "flags", "Identity", flag_set=TRAP_FLAGS),
        field("save", "Saving flags", "flags", "Identity",
              flag_set=OBJECT_FLAGS),
        field("desc", "Description", "desc", "Identity", wide=True),
        group("effects", "Effects", ["effect", "effect-yx", "dice", "expr"],
              EFFECT_FIELDS, serialize_effects(), parse_effects(), "Effects"),
        group("effects_xtra", "Extra effects (50%)",
              ["effect-xtra", "effect-yx-xtra", "dice-xtra", "expr-xtra"],
              EFFECT_FIELDS,
              serialize_effects("effect-xtra", "dice-xtra", "expr-xtra",
                                "effect-yx-xtra"),
              parse_effects("effect-xtra", "dice-xtra", "expr-xtra",
                            "effect-yx-xtra"), "Effects"),
        field("msg", "Trigger message", "text", "Messages"),
        field("msg-good", "Saved message", "text", "Messages"),
        field("msg-bad", "Failed save message", "text", "Messages"),
        field("msg-xtra", "Extra effect message", "text", "Messages"),
    ],
}

# -- vault ------------------------------------------------------------------
SCHEMAS["vault"] = {
    "file": "vault.txt",
    "label": "Maps",
    "singular": "Vault Map",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["type", "rating", "rows", "columns", "min-depth"],
    "fields": [
        field("name", "Name", "text", "Map", required=True, wide=True),
        field("type", "Vault type", "enum", "Map", options_key="room_names"),
        field("rating", "Rating", "int", "Map"),
        field("rows", "Rows", "int", "Map"),
        field("columns", "Columns", "int", "Map"),
        field("min-depth", "Min depth", "int", "Map"),
        field("max-depth", "Max depth", "int", "Map"),
        field("flags", "Room flags", "flags", "Map", flag_set=ROOM_FLAGS),
        field("D", "Layout", "map", "Map"),
    ],
}

# -- room_template ----------------------------------------------------------
SCHEMAS["room_template"] = {
    "file": "room_template.txt",
    "label": "Room Templates",
    "singular": "Room Template",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["type", "rating", "rows", "columns"],
    "fields": [
        field("name", "Name", "text", "Map", required=True, wide=True),
        field("type", "Room type", "int", "Map"),
        field("rating", "Rating", "int", "Map"),
        field("rows", "Rows", "int", "Map"),
        field("columns", "Columns", "int", "Map"),
        field("doors", "Doors", "int", "Map"),
        field("tval", "Treasure tval", "enum", "Map", options_key="tvals"),
        field("flags", "Room flags", "flags", "Map", flag_set=ROOM_FLAGS),
        field("D", "Layout", "map", "Map"),
    ],
}

# -- dungeon_profile --------------------------------------------------------
SCHEMAS["dungeon_profile"] = {
    "file": "dungeon_profile.txt",
    "label": "Dungeon Profiles",
    "singular": "Dungeon Profile",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["alloc", "min-level"],
    "fields": [
        field("name", "Profile", "enum", "Identity", options_key="dun_profiles",
              required=True),
        field("alloc", "Allocation", "int", "Identity"),
        field("min-level", "Minimum level", "int", "Identity"),
        group("params", "Params (block size : rooms : unusual : rarity)",
              ["params"],
              [field("a", "Block size", "int"), field("b", "Rooms", "int"),
               field("c", "Unusual", "int"), field("d", "Rarity", "int")],
              serialize_ints("params", ["a", "b", "c", "d"]),
              parse_ints("params", ["a", "b", "c", "d"]), "Generation"),
        group("tunnel", "Tunnel (rnd : chg : con : pen : jct)", ["tunnel"],
              [field("a", "Random", "int"), field("b", "Change", "int"),
               field("c", "Continue", "int"), field("d", "Penetrate", "int"),
               field("e", "Junction", "int")],
              serialize_ints("tunnel", ["a", "b", "c", "d", "e"]),
              parse_ints("tunnel", ["a", "b", "c", "d", "e"]), "Generation"),
        group("streamer", "Streamer (den : rng : mag : mc : qua : qc)",
              ["streamer"],
              [field("a", "Density", "int"), field("b", "Range", "int"),
               field("c", "Magma", "int"), field("d", "Magma chance", "int"),
               field("e", "Quartz", "int"), field("f", "Quartz chance", "int")],
              serialize_ints("streamer", ["a", "b", "c", "d", "e", "f"]),
              parse_ints("streamer", ["a", "b", "c", "d", "e", "f"]),
              "Generation"),
        group("rooms", "Rooms", ["room"],
              [field("name", "Room", "enum", options_key="room_names"),
               field("rating", "Rating", "int"),
               field("height", "Height", "int"),
               field("width", "Width", "int"),
               field("level", "Level", "int"),
               field("pit", "Pit", "int"),
               field("rarity", "Rarity", "int"),
               field("cutoff", "Cutoff", "int")],
              serialize_rooms, parse_rooms, "Rooms"),
    ],
}

# -- quest ------------------------------------------------------------------
SCHEMAS["quest"] = {
    "file": "quest.txt",
    "label": "Quests",
    "singular": "Quest",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["level", "race"],
    "fields": [
        field("name", "Quest name", "text", "Identity", required=True, wide=True),
        field("level", "Level", "int", "Identity"),
        field("race", "Boss monster", "enum", "Identity",
              options_key="monster_names"),
        field("number", "Number", "int", "Identity"),
    ],
}

# -- terrain ----------------------------------------------------------------
SCHEMAS["terrain"] = {
    "file": "terrain.txt",
    "label": "Terrain",
    "singular": "Terrain Feature",
    "title_key": "code",
    "start": ["code"],
    "summary_fields": ["name"],
    "fields": [
        field("code", "Feature code", "enum", "Identity", options_key="feats",
              required=True),
        field("name", "Display name", "text", "Identity", required=True),
        field("graphics", "Graphics", "graphics", "Identity"),
        field("mimic", "Mimic", "enum", "Identity", options_key="feats"),
        field("priority", "Minimap priority", "int", "Identity"),
        field("flags", "Terrain flags", "flags", "Identity",
              flag_set=TERRAIN_FLAGS),
        field("digging", "Digging difficulty", "int", "Identity"),
        field("resist-flag", "Monster resist flag", "enum", "Identity",
              options_key="monster_flags"),
        field("walk-msg", "Walk message", "text", "Messages"),
        field("run-msg", "Run message", "text", "Messages"),
        field("hurt-msg", "Hurt message", "text", "Messages"),
        field("die-msg", "Death message", "text", "Messages"),
        field("confused-msg", "Confused monster message", "text", "Messages"),
        field("look-prefix", "Look prefix", "text", "Messages"),
        field("look-in-preposition", "Look preposition", "text", "Messages"),
        field("desc", "Description", "desc", "Description", wide=True),
    ],
}

# -- activation -------------------------------------------------------------
SCHEMAS["activation"] = {
    "file": "activation.txt",
    "label": "Activations",
    "singular": "Activation",
    "title_key": "name",
    "start": ["name"],
    "summary_fields": ["level", "power"],
    "fields": [
        field("name", "Name", "text", "Identity", required=True, wide=True),
        field("level", "Level", "int", "Identity"),
        field("power", "Power", "int", "Identity"),
        field("msg", "Message", "text", "Identity"),
        field("aim", "Aim", "text", "Identity"),
        group("effects", "Effects", ["effect", "effect-yx", "dice", "expr"],
              EFFECT_FIELDS, serialize_effects(), parse_effects(), "Effects"),
        field("desc", "Description", "desc", "Description", wide=True),
    ],
}

# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def resolve_schema(schema: dict[str, Any], refs) -> dict[str, Any]:
    """Return a copy of *schema* with symbolic option lists resolved."""
    out = dict(schema)
    resolved_fields = []
    for f in schema["fields"]:
        g = dict(f)
        if g.get("kind") == "group":
            g["item_fields"] = [_resolve_field(x, refs)
                                for x in g.get("item_fields", [])]
            resolved_fields.append(g)
        else:
            resolved_fields.append(_resolve_field(g, refs))
    out["fields"] = resolved_fields
    out["colors"] = list(refs.colors)
    out["options"] = {k: list(v) for k, v in refs.data.items()}
    # Sections in declaration order.
    sections = []
    for f in resolved_fields:
        if f.get("section") not in sections:
            sections.append(f.get("section"))
    out["sections"] = sections
    return out


def _resolve_field(f: dict[str, Any], refs) -> dict[str, Any]:
    g = dict(f)
    if "options_key" in g:
        g["options"] = list(refs.get(g["options_key"]))
    if "flag_set" in g:
        g["options"] = list(refs.get(g["flag_set"]))
    if g.get("kind") == "color":
        g["options"] = [c["char"] for c in refs.colors]
        g["color_names"] = {c["char"]: c["name"] for c in refs.colors}
        g["color_rgb"] = {c["char"]: c["rgb"] for c in refs.colors}
    if g.get("kind") == "colorname":
        g["options"] = list(refs.color_names)
    return g
