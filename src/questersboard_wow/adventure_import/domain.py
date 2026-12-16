"""Adventure Chronicler imports ([adventure_import]).

A member pastes or uploads the text the Adventure Chronicler add-on exports ("ACX1:<length>:<crc32>:<json>").
The site checks it strictly and keeps the parts the member chose as a private log beside one of their stories:
a new solo story draft, or an event story they are already writing. The log is reference material for the
writer. It is never published by itself and never grants attendance, clears, achievements or XP.

Safety, in order:
1. Size is checked on the raw bytes before anything is decoded ([adventure_import] max_bytes).
2. Strict UTF-8; a leading byte-order mark and surrounding white space are dropped.
3. Envelope: the stated length and CRC-32 must match the body. This only catches damage while copying;
   anyone can recompute it, so it proves nothing about where the file came from.
4. JSON is parsed as data only (no code is ever run or evaluated): duplicate keys, NaN/Infinity and deep
   nesting are refused.
5. Every field is checked against the published v1 or v2 schema (v2 adds quests accepted, objective progress
   and the quest log at Start): unknown fields, unknown observation types, wrong
   types and over-long text are refused.
6. Text is normalised (NFC) and cleaned: game colour/link/texture codes and hidden control or text-direction
   characters are removed. Pages print it through the template's HTML escaping, never as markup.
A SHA-256 of the body identifies a repeat import: the same session and hash is the same import.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain import audit
from questersboard.domain.actor import Actor
from questersboard.domain.errors import Invalid, NotFound, PermissionDenied
from questersboard.domain.permissions import require_member
from questersboard.domain.roster import ensure_member
from questersboard.domain.timeutil import now, zone
from questersboard.models import AdventureImport, ChronicleCoauthor, ChronicleEntry, Event, Member

FORMAT = "adventure-chronicler.session"
ENVELOPE = re.compile(r"\AACX1:(\d{1,7}):([0-9a-f]{8}):", re.ASCII)
SESSION_ID = re.compile(r"\As-[0-9a-f]{8}-[0-9a-f]{12}\Z", re.ASCII)
MAX_DEPTH = 12
MAX_STRING = 8000
LIMITS = {"observations": 2000, "notes": 200, "segments": 2000, "note_chars": 4000, "title_chars": 120,
          "label_chars": 200, "list_items": 64}
TIME_MIN, TIME_MAX = 946684800, 4102444800   # 2000-01-01 .. 2100-01-01
CERTAINTY = {"confirmed": "", "seen": "seen", "inferred": "probably", "uncertain": "uncertain"}
STATES = {"recording", "paused", "stopped"}
SEGMENT_KINDS = {"recording", "paused", "gap"}
SEGMENT_REASONS = {None, "player", "reload", "offline", "unknown", "auto_after_gap"}
V2_TYPES = {"quest.accepted", "quest.progress", "quest.snapshot"}
CONSENT_KEYS = {1: ("character_identity", "class_and_level", "personal_loot"),
                2: ("character_identity", "class_and_level", "personal_loot", "quest_text")}
QUEST_LIMITS = {"objectives": 16, "snapshot_quests": 40, "summary_chars": 1000, "text_chars": 4000}

# What the member can choose to keep, in the order the form lists them.
CATEGORIES = (("places", "Places"), ("quests", "Quests and rewards"), ("bosses", "Bosses and encounters"),
              ("pvp", "Battlegrounds"), ("deaths", "Deaths"), ("loot", "Loot windows"), ("notes", "Notes"),
              ("bookmarks", "Bookmarks and screenshots"))
CATEGORY_KEYS = tuple(k for k, _ in CATEGORIES)
TYPE_CATEGORY = {
    "zone.enter": "places", "instance.enter": "places", "instance.leave": "places",
    "quest.rewards_offered": "quests", "quest.reward_selected": "quests", "quest.turned_in": "quests",
    "item.received": "quests", "quest.accepted": "quests", "quest.progress": "quests", "quest.snapshot": "quests",
    "encounter.start": "bosses", "encounter.end": "bosses",
    "pvp.battleground_enter": "pvp", "pvp.battleground_leave": "pvp", "pvp.battleground_result": "pvp",
    "player.death": "deaths", "loot.seen": "loot",
    "marker.bookmark": "bookmarks", "marker.screenshot": "bookmarks",
}


class Refused(Invalid):
    """The export was refused. The message is safe to show the member."""


def _bad(msg: str):
    raise Refused(msg)


# ------------------------------------------------------------------ parsing

def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            _bad("The export has a repeated field, so it was not accepted.")
        out[k] = v
    return out


def _no_constants(_name):
    _bad("The export contains a value that isn't allowed (NaN or Infinity).")


def _depth(v, d=0):
    if d > MAX_DEPTH:
        _bad("The export is nested too deeply, so it was not accepted.")
    if isinstance(v, dict):
        for x in v.values():
            _depth(x, d + 1)
    elif isinstance(v, list):
        for x in v:
            _depth(x, d + 1)


def unwrap(raw: bytes | str, max_bytes: int) -> tuple[str, str, dict]:
    """Size, envelope, length and CRC, then strict JSON. Returns (body, crc32, document)."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8", "surrogatepass")
    if len(raw) > max_bytes:
        _bad(f"The export is larger than {max_bytes // 1024} KB, so it was not accepted.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _bad("The export isn't valid UTF-8 text. Copy it from the add-on again.")
    text = text.lstrip("\ufeff").strip()
    if not text:
        _bad("Paste the export text or choose the file you saved.")
    m = ENVELOPE.match(text)
    if not m:
        _bad("This isn't an Adventure Chronicler import code. Use the Import code tab in the add-on's "
             "export window (it starts with ACX1:).")
    body = text[m.end():]
    body_bytes = body.encode("utf-8")
    if int(m.group(1)) != len(body_bytes):
        _bad("The export is incomplete or was changed (its length doesn't match). Copy it again.")
    crc = f"{zlib.crc32(body_bytes) & 0xFFFFFFFF:08x}"
    if crc != m.group(2):
        _bad("The export was damaged while copying (its checksum doesn't match). Copy it again.")
    try:
        doc = json.loads(body, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except Refused:
        raise
    except (ValueError, RecursionError):
        _bad("The export's contents aren't valid. Copy it from the add-on again.")
    _depth(doc)
    return body, crc, doc


# ------------------------------------------------------------------ field checks

def _obj(v, where, required, optional=()):
    if not isinstance(v, dict):
        _bad(f"{where} must be an object.")
    extra = sorted(set(v) - set(required) - set(optional))
    if extra:
        _bad(f"{where} has a field this site doesn't know: {extra[0][:40]}.")
    missing = [k for k in required if k not in v]
    if missing:
        _bad(f"{where} is missing {missing[0]}.")
    return v


def _int(v, where, lo=None, hi=None, nullable=False):
    if v is None and nullable:
        return
    if isinstance(v, bool) or not isinstance(v, int):
        _bad(f"{where} must be a whole number.")
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        _bad(f"{where} is out of range.")


def _str(v, where, max_chars=MAX_STRING, nullable=False, choices=None):
    if v is None and nullable:
        return
    if not isinstance(v, str):
        _bad(f"{where} must be text.")
    if len(v) > max_chars:
        _bad(f"{where} is longer than {max_chars} characters.")
    if "\x00" in v:
        _bad(f"{where} contains a null character.")
    if choices is not None and v not in choices:
        _bad(f"{where} has an unexpected value.")


def _bool(v, where, nullable=False):
    if v is None and nullable:
        return
    if not isinstance(v, bool):
        _bad(f"{where} must be true or false.")


def _list(v, where, limit):
    if not isinstance(v, list):
        _bad(f"{where} must be a list.")
    if len(v) > limit:
        _bad(f"{where} has more than {limit} entries.")
    return v


def _item(v, where, with_index):
    _obj(v, where, ("item_id",), ("name", "count", "name_pending") + (("index",) if with_index else ()))
    _int(v["item_id"], where + ".item_id", 1, 10**9, nullable=True)
    _str(v.get("name"), where + ".name", 200, nullable=True)
    _int(v.get("count", 1), where + ".count", 0, 10**6)
    _bool(v.get("name_pending", False), where + ".name_pending")
    if with_index:
        _int(v.get("index", 1), where + ".index", 1, 64)


def _items(v, where, with_index=True):
    for i, it in enumerate(_list(v, where, LIMITS["list_items"])):
        _item(it, f"{where}[{i}]", with_index)


def _instance(v, where):
    _obj(v, where, (), ("id", "name", "type", "difficulty_id", "difficulty", "max_players"))
    _int(v.get("id"), where + ".id", 0, 10**9, nullable=True)
    _str(v.get("name"), where + ".name", 200, nullable=True)
    _str(v.get("type"), where + ".type", 20, nullable=True)
    _int(v.get("difficulty_id"), where + ".difficulty_id", 0, 10**6, nullable=True)
    _str(v.get("difficulty"), where + ".difficulty", 100, nullable=True)
    _int(v.get("max_players"), where + ".max_players", 0, 1000, nullable=True)


def _id(v, w):
    _int(v, w, 0, 10**9, nullable=True)


def _name(v, w):
    _str(v, w, 200, nullable=True)


def _count(v, w):
    _int(v, w, 0, 10**6, nullable=True)


def _level(v, w):
    _int(v, w, 0, 1000, nullable=True)


def _objective(v, where):
    _obj(v, where, ("index",), ("text", "type", "fulfilled", "required", "finished"))
    _int(v["index"], where + ".index", 1, 64)
    _str(v.get("text"), where + ".text", 200, nullable=True)
    _str(v.get("type"), where + ".type", 40, nullable=True)
    _count(v.get("fulfilled"), where + ".fulfilled")
    _count(v.get("required"), where + ".required")
    _bool(v.get("finished", False), where + ".finished")


def _objectives(v, where):
    for i, o in enumerate(_list(v, where, QUEST_LIMITS["objectives"])):
        _objective(o, f"{where}[{i}]")


def _snapshot_quests(v, where):
    for i, q in enumerate(_list(v, where, QUEST_LIMITS["snapshot_quests"])):
        w = f"{where}[{i}]"
        _obj(q, w, ("quest_id",), ("title", "level", "complete", "objectives"))
        _id(q["quest_id"], w + ".quest_id")
        _name(q.get("title"), w + ".title")
        _level(q.get("level"), w + ".level")
        _bool(q.get("complete", False), w + ".complete")
        if "objectives" in q:
            _objectives(q["objectives"], w + ".objectives")


OBS_DATA = {
    "zone.enter": {"map_id": _id, "map": _name, "zone": _name},
    "instance.enter": {"instance": _instance},
    "instance.leave": {"instance": _instance},
    "encounter.start": {"encounter_id": _id, "name": _name, "difficulty_id": _id, "group_size": _id,
                        "restricted_values": _bool},
    "encounter.end": {"encounter_id": _id, "name": _name, "difficulty_id": _id, "group_size": _id,
                      "result": lambda v, w: _str(v, w, choices={"success", "wipe_or_reset", "unknown"}),
                      "duration": lambda v, w: _int(v, w, 0, 86400 * 7), "restricted_values": _bool},
    "quest.rewards_offered": {"quest_id": _id, "title": _name, "choices": _items, "guaranteed": _items},
    "quest.reward_selected": {"quest_id": _id, "choice_index": lambda v, w: _int(v, w, 0, 64),
                              "item_id": _id, "name": _name},
    "quest.turned_in": {"quest_id": _id, "title": _name, "xp": lambda v, w: _int(v, w, 0, 10**9),
                        "money_copper": lambda v, w: _int(v, w, 0, 10**12)},
    "quest.accepted": {"quest_id": _id, "title": _name, "level": _level, "objectives": _objectives,
                       "summary": lambda v, w: _str(v, w, QUEST_LIMITS["summary_chars"], nullable=True),
                       "description": lambda v, w: _str(v, w, QUEST_LIMITS["text_chars"], nullable=True),
                       "text_cut": _bool},
    "quest.progress": {"quest_id": _id, "title": _name, "index": lambda v, w: _int(v, w, 1, 64),
                       "text": lambda v, w: _str(v, w, 200, nullable=True), "fulfilled": _count,
                       "required": _count, "finished": _bool,
                       "updates": lambda v, w: _int(v, w, 0, 10**6),
                       "last_t": lambda v, w: _int(v, w, TIME_MIN, TIME_MAX)},
    "quest.snapshot": {"quests": _snapshot_quests, "listed": lambda v, w: _int(v, w, 0, 10**4),
                       "kept": lambda v, w: _int(v, w, 0, 10**4)},
    "item.received": {"quest_id": _id, "item_id": _id, "name": _name,
                      "count_delta": lambda v, w: _int(v, w, 1, 10**6),
                      "basis": lambda v, w: _str(v, w, choices={"bag_count_increase_after_turn_in"})},
    "loot.seen": {"items": lambda v, w: _items(v, w, with_index=False)},
    "pvp.battleground_enter": {"instance_id": _id, "name": _name},
    "pvp.battleground_leave": {"instance_id": _id, "name": _name, "result_recorded": _bool},
    "pvp.battleground_result": {"instance_id": _id, "name": _name,
                                "winner": lambda v, w: _str(v, w, choices={"Horde", "Alliance", "unknown"}),
                                "player_faction": lambda v, w: _str(v, w, 40, nullable=True),
                                "outcome": lambda v, w: _str(v, w, choices={"won", "lost", "unknown"})},
    "player.death": {"context": lambda v, w: _str(v, w, 40), "zone": _name},
    "marker.bookmark": {"note_id": lambda v, w: _int(v, w, 1, 10**6)},
    "marker.screenshot": {"preset": lambda v, w: _str(v, w, choices={"as_seen", "clean_scene"}),
                          "status": lambda v, w: _str(v, w, choices={"succeeded", "failed", "unconfirmed"})},
}
assert set(OBS_DATA) == set(TYPE_CATEGORY)


def _observation(o, where, version=2):
    _obj(o, where, ("seq", "t", "type", "certainty", "data", "repeats", "clock_note"))
    _int(o["seq"], where + ".seq", 1, 10**7)
    _int(o["t"], where + ".t", TIME_MIN, TIME_MAX)
    if not isinstance(o["type"], str) or o["type"] not in OBS_DATA or (version < 2 and o["type"] in V2_TYPES):
        _bad(f"{where} is a kind of entry this site doesn't know.")
    _str(o["certainty"], where + ".certainty", choices=set(CERTAINTY))
    _int(o["repeats"], where + ".repeats", 0, 10**6)
    _str(o["clock_note"], where + ".clock_note", nullable=True, choices={"earlier_than_previous"})
    fields = OBS_DATA[o["type"]]
    for k, v in _obj(o["data"], where + ".data", (), tuple(fields)).items():
        fields[k](v, f"{where}.data.{k}")


def validate_document(doc, schema_versions) -> dict:
    _obj(doc, "The export", ("format", "schema_version", "recorder", "game", "consent", "character", "session",
                             "observations", "author", "integrity"))
    if doc["format"] != FORMAT:
        _bad("This isn't an Adventure Chronicler session export.")
    if isinstance(doc["schema_version"], bool) or doc["schema_version"] not in schema_versions:
        _bad("This export uses a format version this site doesn't read yet. Update the add-on or ask an "
             "organiser.")
    r = _obj(doc["recorder"], "recorder", ("name", "version"))
    _str(r["name"], "recorder.name", 60, choices={"AdventureChronicler"})
    _str(r["version"], "recorder.version", 40)
    g = _obj(doc["game"], "game", ("id", "flavor", "client_version", "build", "interface", "locale"))
    _str(g["id"], "game.id", choices={"wow"})
    _str(g["flavor"], "game.flavor", 40)
    _str(g["client_version"], "game.client_version", 40, nullable=True)
    _str(g["build"], "game.build", 40, nullable=True)
    _int(g["interface"], "game.interface", 0, 10**7, nullable=True)
    _str(g["locale"], "game.locale", 10, nullable=True)
    c = _obj(doc["consent"], "consent", CONSENT_KEYS[doc["schema_version"]])
    for k in c:
        _bool(c[k], "consent." + k)
    ch = _obj(doc["character"], "character", (), ("name", "realm", "class", "level"))
    if ("name" in ch or "realm" in ch) and not c["character_identity"]:
        _bad("The export has a character name without the add-on's consent setting.")
    if ("class" in ch or "level" in ch) and not c["class_and_level"]:
        _bad("The export has class or level without the add-on's consent setting.")
    _str(ch.get("name"), "character.name", 60, nullable=True)
    _str(ch.get("realm"), "character.realm", 60, nullable=True)
    _str(ch.get("class"), "character.class", 40, nullable=True)
    _int(ch.get("level"), "character.level", 0, 1000, nullable=True)

    s = _obj(doc["session"], "session", ("id", "title", "state", "interrupted", "started_at", "ended_at", "clock",
                                         "segments"))
    if not isinstance(s["id"], str) or not SESSION_ID.match(s["id"]):
        _bad("session.id is not in the expected form.")
    _str(s["title"], "session.title", LIMITS["title_chars"])
    _str(s["state"], "session.state", choices=STATES)
    _bool(s["interrupted"], "session.interrupted")
    _int(s["started_at"], "session.started_at", TIME_MIN, TIME_MAX)
    _int(s["ended_at"], "session.ended_at", TIME_MIN, TIME_MAX, nullable=True)
    if s["ended_at"] is not None and s["ended_at"] < s["started_at"]:
        _bad("The session ends before it starts.")
    _str(s["clock"], "session.clock", choices={"unix_seconds"})
    for i, seg in enumerate(_list(s["segments"], "session.segments", LIMITS["segments"])):
        w = f"session.segments[{i}]"
        _obj(seg, w, ("kind", "start", "finish", "reason"))
        _str(seg["kind"], w + ".kind", choices=SEGMENT_KINDS)
        _int(seg["start"], w + ".start", TIME_MIN, TIME_MAX)
        _int(seg["finish"], w + ".finish", TIME_MIN, TIME_MAX, nullable=True)
        if seg["finish"] is not None and seg["finish"] < seg["start"]:
            _bad(f"{w} ends before it starts.")
        if seg["reason"] not in SEGMENT_REASONS:
            _bad(f"{w}.reason has an unexpected value.")

    seqs = set()
    for i, o in enumerate(_list(doc["observations"], "observations", LIMITS["observations"])):
        _observation(o, f"observations[{i}]", doc["schema_version"])
        if o["type"] == "quest.accepted" and o["data"].get("description") is not None and not c.get("quest_text"):
            _bad(f"observations[{i}] has the quest giver's text without the add-on's consent setting.")
        if o["seq"] in seqs:
            _bad(f"observations[{i}].seq is repeated.")
        seqs.add(o["seq"])

    a = _obj(doc["author"], "author", ("notes",))
    ids = set()
    for i, n in enumerate(_list(a["notes"], "author.notes", LIMITS["notes"])):
        w = f"author.notes[{i}]"
        _obj(n, w, ("id", "t", "kind", "text", "edited_at"))
        _int(n["id"], w + ".id", 1, 10**6)
        if n["id"] in ids:
            _bad(f"{w}.id is repeated.")
        ids.add(n["id"])
        _int(n["t"], w + ".t", TIME_MIN, TIME_MAX)
        _str(n["kind"], w + ".kind", choices={"note", "bookmark"})
        _str(n["text"], w + ".text", LIMITS["note_chars"] if n["kind"] == "note" else LIMITS["label_chars"])
        _int(n["edited_at"], w + ".edited_at", TIME_MIN, TIME_MAX, nullable=True)

    it = _obj(doc["integrity"], "integrity", ("observations_dropped", "dropped_by_type", "merged_repeats",
                                               "deleted_by_user", "self_reported"))
    for k in ("observations_dropped", "merged_repeats", "deleted_by_user"):
        _int(it[k], "integrity." + k, 0, 10**7)
    dbt = it["dropped_by_type"]
    if not isinstance(dbt, dict) or len(dbt) > 64:
        _bad("integrity.dropped_by_type must be a small object.")
    for k, v in dbt.items():
        _str(k, "integrity.dropped_by_type key", 60)
        _int(v, "integrity.dropped_by_type value", 0, 10**7)
    if it["self_reported"] is not True:
        _bad("integrity.self_reported must be true.")
    return doc


# ------------------------------------------------------------------ cleaning

# WoW UI escape sequences: colours, hyperlinks, textures, atlases, Battle.net names; |n is a line break.
_WOW_ESCAPES = re.compile(r"\|c[0-9A-Fa-f]{8}|\|r|\|H[^|]{0,300}\|h|\|h|\|T[^|]{0,300}\|t|\|A[^|]{0,300}\|a"
                          r"|\|K[^|]{0,300}\|k|\|4[^;]{0,200};")
# Hidden characters that can reorder or disguise text: direction marks/overrides/isolates, zero-width
# spaces, word joiners, byte-order marks and the line/paragraph separators.
_HIDDEN = dict.fromkeys([0x200B, 0x200C, 0x200E, 0x200F, *range(0x202A, 0x202F), 0x2060, *range(0x2066, 0x206A),
                         0xFEFF, 0x061C, 0x180E])


def _ws(t: str, multiline: bool) -> str:
    if not multiline:
        return " ".join(t.split())
    return "\n".join(line.rstrip() for line in t.split("\n")).strip("\n")


def clean_text(v: str, multiline: bool = False) -> tuple[str, bool]:
    """Normalise one string from an export. Returns (text, changed): changed means a game code or hidden
    character was removed (not just spacing), so the page can say so."""
    original = unicodedata.normalize("NFC", v).replace("\r\n", "\n").replace("\r", "\n")
    t = original.replace("|n", "\n")
    t = _WOW_ESCAPES.sub("", t).replace("||", "|")
    t = t.translate(_HIDDEN).replace("\u2028", "\n").replace("\u2029", "\n")
    t = "".join(ch for ch in t if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cs", "Co"))
    t = _ws(t, multiline)
    return t, t != _ws(original, multiline)


def _clean(v, flag: list):
    if isinstance(v, str):
        t, changed = clean_text(v)
        if changed:
            flag[0] = True
        return t
    if isinstance(v, dict):
        return {k: _clean(x, flag) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x, flag) for x in v]
    return v


# ------------------------------------------------------------------ the checked export

@dataclass
class Parsed:
    body_sha256: str
    crc32: str
    doc: dict
    cleaned: bool = False
    counts: dict = field(default_factory=dict)

    @property
    def session(self) -> dict:
        return self.doc["session"]

    @property
    def session_id(self) -> str:
        return self.doc["session"]["id"]


def counts_for(observations: list, notes: list) -> dict:
    c = dict.fromkeys(CATEGORY_KEYS, 0)
    for o in observations:
        c[TYPE_CATEGORY[o["type"]]] += 1
    for n in notes:
        c["notes" if n["kind"] == "note" else "bookmarks"] += 1
    return c


def parse(cfg: Config, raw: bytes | str) -> Parsed:
    """Check an export completely. Raises Invalid with a message for the member; never runs anything."""
    ai = cfg["adventure_import"]
    body, crc, doc = unwrap(raw, ai["max_bytes"])
    validate_document(doc, ai["schema_versions"])
    flag = [False]
    clean = {
        "schema_version": doc["schema_version"],
        "recorder_version": _clean(doc["recorder"]["version"], flag),
        "game": _clean({k: doc["game"][k] for k in ("flavor", "client_version", "build", "locale")}, flag),
        "session": {**_clean({k: doc["session"][k] for k in ("id", "title", "state", "interrupted", "started_at",
                                                             "ended_at", "segments")}, flag)},
        "observations": [_clean(o, flag) for o in doc["observations"]],
        "notes": [],
        "integrity": {k: doc["integrity"][k] for k in ("observations_dropped", "merged_repeats", "deleted_by_user",
                                                       "dropped_by_type")},
    }
    for n in doc["author"]["notes"]:
        text, changed = clean_text(n["text"], multiline=n["kind"] == "note")
        flag[0] = flag[0] or changed
        clean["notes"].append({**n, "text": text})
    # Character name, realm, class and level are deliberately not kept: the member picks their QuestersBoard
    # character instead.
    p = Parsed(hashlib.sha256(body.encode("utf-8")).hexdigest(), crc, clean, flag[0])
    p.counts = counts_for(clean["observations"], clean["notes"])
    return p


def keep_only(p: Parsed, keep) -> dict:
    """The log to store: only the categories the member ticked."""
    keep = [k for k in CATEGORY_KEYS if k in set(keep or ())]
    log = dict(p.doc)
    log["observations"] = [o for o in p.doc["observations"] if TYPE_CATEGORY[o["type"]] in keep]
    log["notes"] = [n for n in p.doc["notes"] if (n["kind"] == "note" and "notes" in keep)
                    or (n["kind"] == "bookmark" and "bookmarks" in keep)]
    return log


def suggest_activity(p: Parsed) -> str:
    kinds = {o["type"] for o in p.doc["observations"]}
    if kinds & {"pvp.battleground_enter", "pvp.battleground_result"}:
        return "battleground"
    types = {((o["data"].get("instance") or {}).get("type") or "") for o in p.doc["observations"]
             if o["type"] == "instance.enter"}
    for t, kind in (("raid", "raid"), ("party", "dungeon"), ("arena", "arena")):
        if t in types:
            return kind
    return "quest"


def _utc(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc) if ts is not None else None


def local_day(p: Parsed, tz: str):
    return _utc(p.session["started_at"]).astimezone(zone(tz)).date()


# ------------------------------------------------------------------ storing

def enabled(cfg: Config) -> bool:
    return bool(cfg["adventure_import"]["enabled"])


def _require_enabled(cfg: Config, actor: Actor) -> None:
    require_member(cfg, actor)
    if not enabled(cfg):
        raise PermissionDenied("Importing Adventure Chronicler logs is turned off.")


def existing(s: Session, member_id: int, session_id: str) -> AdventureImport | None:
    return s.scalar(select(AdventureImport).where(AdventureImport.member_id == member_id,
                                                  AdventureImport.session_id == session_id))


MAX_LOGS = 10   # 2.23.0: logs one writer can keep beside one story


def logs_for(s: Session, entry_id: int, member_id: int | None) -> list[AdventureImport]:
    """This writer's logs beside one story, oldest recording first (2.23.0: a story can have several)."""
    if not member_id:
        return []
    return list(s.scalars(select(AdventureImport).where(AdventureImport.entry_id == entry_id,
                                                        AdventureImport.member_id == member_id)
                          .order_by(AdventureImport.started_at, AdventureImport.id)))


def for_entry(s: Session, entry_id: int, member_id: int | None, log: str = "") -> AdventureImport | None:
    """One of this writer's logs on the story: the one whose public id is ``log``, else the first."""
    logs = logs_for(s, entry_id, member_id)
    if log:
        return next((i for i in logs if str(i.public_id) == str(log)), None)
    return logs[0] if logs else None


def writable_stories(s: Session, actor: Actor) -> list[tuple[ChronicleEntry, Event]]:
    """Stories this member writes (author or co-author), newest first, for "add to a story I'm writing"."""
    if not actor.member_id:
        return []
    co = select(ChronicleCoauthor.entry_id).where(ChronicleCoauthor.member_id == actor.member_id)
    rows = s.execute(select(ChronicleEntry, Event).join(Event, Event.id == ChronicleEntry.event_id)
                     .where((ChronicleEntry.author_id == actor.member_id) | ChronicleEntry.id.in_(co))
                     .order_by(Event.start_at.desc()).limit(50)).all()
    return [(e, ev) for e, ev in rows]


def _fill(imp: AdventureImport, p: Parsed, keep) -> None:
    keep = [k for k in CATEGORY_KEYS if k in set(keep or ())]
    log = keep_only(p, keep)
    imp.body_sha256, imp.crc32, imp.schema_version = p.body_sha256, p.crc32, p.doc["schema_version"]
    imp.recorder_version = p.doc["recorder_version"][:40]
    imp.started_at, imp.ended_at = _utc(p.session["started_at"]), _utc(p.session["ended_at"])
    imp.kept_categories, imp.log = keep, log
    imp.counts = counts_for(log["observations"], log["notes"])
    imp.updated_at = now()


def check_target(s: Session, actor: Actor, entry_id: int) -> ChronicleEntry:
    from questersboard.domain import chronicle
    e = s.get(ChronicleEntry, int(entry_id or 0))
    if e is None:
        raise NotFound("Story not found.")
    if not chronicle.is_writer(s, actor, e):
        raise PermissionDenied("You can add a log only to a story you are writing.")
    return e


def classify(s: Session, actor: Actor, p: Parsed) -> tuple[str, AdventureImport | None]:
    """'new', 'duplicate' (this exact export is already imported) or 'revision' (same session, changed)."""
    ex = existing(s, actor.member_id, p.session_id) if actor.member_id else None
    if ex is None:
        return "new", None
    return ("duplicate" if ex.body_sha256 == p.body_sha256 else "revision"), ex


def attach(s: Session, cfg: Config, actor: Actor, p: Parsed, keep, entry_id: int) -> AdventureImport:
    """Keep the log beside a story the member already writes (an event story or a solo story)."""
    _require_enabled(cfg, actor)
    actor = ensure_member(s, actor)
    s.execute(select(Member.id).where(Member.id == actor.member_id).with_for_update())
    e = check_target(s, actor, entry_id)
    kind, ex = classify(s, actor, p)
    if ex is not None:
        raise Invalid("You've already imported this session. Open that story to update its log.")
    others = logs_for(s, e.id, actor.member_id)
    if len(others) >= MAX_LOGS:
        raise Invalid(f"A story can have up to {MAX_LOGS} logs from you. Remove one in the story editor first.")
    imp = AdventureImport(member_id=actor.member_id, entry_id=e.id, session_id=p.session_id)
    _fill(imp, p, keep)
    if others:                      # 2.23.0: what another log on this story already has isn't added twice
        imp.log = without_known(imp.log, others)
        imp.counts = counts_for(imp.log["observations"], imp.log["notes"])
    s.add(imp)
    s.flush()
    audit.record(s, actor, "chronicle.log_import", "chronicle", e.id, observations=len(imp.log["observations"]))
    return imp


def start_solo(s: Session, cfg: Config, actor: Actor, p: Parsed, keep, character_id: int, title: str,
               activity_type: str, named: bool, tz: str) -> ChronicleEntry:
    """A new private solo story draft with the log beside it. Uses one of the week's solo stories."""
    _require_enabled(cfg, actor)
    from questersboard.domain import solo
    actor = ensure_member(s, actor)
    if existing(s, actor.member_id, p.session_id) is not None:
        raise Invalid("You've already imported this session. Open that story to update its log.")
    e = solo.start(s, cfg, actor, character_id, title, local_day(p, tz), activity_type, named=named, tz=tz)
    imp = AdventureImport(member_id=actor.member_id, entry_id=e.id, session_id=p.session_id)
    _fill(imp, p, keep)
    s.add(imp)
    s.flush()
    audit.record(s, actor, "chronicle.log_import", "chronicle", e.id, observations=len(imp.log["observations"]),
                 solo=True)
    return e


def _obs_key(o: dict) -> tuple:
    """The same observation in two recordings (a recording merged in the add-on): time, type and what it's about."""
    return ("o", o.get("t"), o.get("type"), json.dumps(o.get("data") or {}, sort_keys=True))


def _note_key(n: dict) -> tuple:
    return ("n", n.get("t"), n.get("kind"), n.get("text"))


def without_known(log: dict, others: list[AdventureImport]) -> dict:
    """``log`` without the observations and notes another log on the story already holds."""
    seen = set()
    for o in others:
        seen.update(_obs_key(x) for x in (o.log or {}).get("observations") or [])
        seen.update(_note_key(x) for x in (o.log or {}).get("notes") or [])
    return {**log, "observations": [x for x in log["observations"] if _obs_key(x) not in seen],
            "notes": [x for x in log["notes"] if _note_key(x) not in seen]}


def new_entries(ex: AdventureImport, p: Parsed, keep) -> dict:
    """What importing a newer export of an imported recording adds (2.23.0): observations the stored log
    doesn't have (by the add-on's number for them), new notes, and notes edited in the game since."""
    log = keep_only(p, keep)
    old = ex.log or {}
    have = {o.get("seq") for o in old.get("observations") or []}
    notes = {n.get("id"): n for n in old.get("notes") or []}
    obs = [o for o in log["observations"] if o.get("seq") not in have]
    added = [n for n in log["notes"] if n.get("id") not in notes]
    edited = [n for n in log["notes"] if n.get("id") in notes and n.get("text") != notes[n["id"]].get("text")]
    return {"observations": obs, "notes": added, "edited": edited,
            "already": len(have) + len(notes), "count": len(obs) + len(added)}


def update(s: Session, cfg: Config, actor: Actor, p: Parsed, keep) -> tuple[AdventureImport, int]:
    """Add what's new in a newer export of an imported recording to its log (same story, no new slot).
    2.23.0: nothing already there is added twice or taken away; a note edited in the game is updated.
    Returns the log and how many entries were added or changed."""
    _require_enabled(cfg, actor)
    actor = ensure_member(s, actor)
    ex = existing(s, actor.member_id, p.session_id)
    if ex is None:
        raise NotFound("There's no earlier import of this session to update.")
    s.execute(select(AdventureImport.id).where(AdventureImport.id == ex.id).with_for_update())
    got = new_entries(ex, p, keep)
    old = dict(ex.log or {})
    fresh = keep_only(p, keep)
    edited = {n["id"]: n for n in got["edited"]}
    notes = [edited.get(n.get("id"), n) for n in old.get("notes") or []] + got["notes"]
    obs = sorted((old.get("observations") or []) + got["observations"], key=lambda o: (o["t"], o.get("seq", 0)))
    log = {**fresh, "observations": obs, "notes": sorted(notes, key=lambda n: (n["t"], n.get("id", 0)))}
    others = [i for i in logs_for(s, ex.entry_id, actor.member_id) if i.id != ex.id]
    if others:
        log = without_known(log, others)
    kept = [k for k in CATEGORY_KEYS if k in set(ex.kept_categories or ()) | set(keep or ())]
    ex.body_sha256, ex.crc32, ex.schema_version = p.body_sha256, p.crc32, p.doc["schema_version"]
    ex.recorder_version = p.doc["recorder_version"][:40]
    ex.started_at, ex.ended_at = _utc(p.session["started_at"]), _utc(p.session["ended_at"])
    ex.kept_categories, ex.log = kept, log
    ex.counts = counts_for(log["observations"], log["notes"])
    ex.updated_at = now()
    n = got["count"] + len(got["edited"])
    audit.record(s, actor, "chronicle.log_update", "chronicle", ex.entry_id, added=got["count"],
                 edited=len(got["edited"]))
    return ex, n


def remove(s: Session, cfg: Config, actor: Actor, entry_id: int, log: str = "") -> None:
    require_member(cfg, actor)
    actor = ensure_member(s, actor)
    imp = for_entry(s, int(entry_id), actor.member_id, log)
    if imp is None:
        raise NotFound("This story has no log from you.")
    s.delete(imp)
    s.flush()
    audit.record(s, actor, "chronicle.log_remove", "chronicle", entry_id)


def combined(logs: list[AdventureImport]) -> dict:
    """Every log on a story as one, for Draft from my logs: entries in time order, and how long they
    recorded in all (each recording's own length, so the time between them isn't counted)."""
    if not logs:
        return {}
    if len(logs) == 1:
        return logs[0].log
    obs, notes, secs = [], [], 0
    for i in logs:
        lg = i.log or {}
        obs += lg.get("observations") or []
        notes += lg.get("notes") or []
        ss = lg.get("session") or {}
        if isinstance(ss.get("started_at"), int) and isinstance(ss.get("ended_at"), int):
            secs += max(0, ss["ended_at"] - ss["started_at"])
    first = logs[0].log or {}
    return {**first, "observations": sorted(obs, key=lambda o: (o["t"], o.get("seq", 0))),
            "notes": sorted(notes, key=lambda n: (n["t"], n.get("id", 0))),
            "session": {**(first.get("session") or {}), "recorded_seconds": secs}}


def erase_member(s: Session, member_id: int) -> int:
    from sqlalchemy import delete
    return s.execute(delete(AdventureImport).where(AdventureImport.member_id == member_id)).rowcount or 0


# ------------------------------------------------------------------ showing

def _q(d):
    return d.get("title") or (f"quest {d['quest_id']}" if d.get("quest_id") is not None else "a quest")


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def _inst(d):
    return (d.get("instance") or {}).get("name") or d.get("name") or "an instance"


WORDS = {
    "zone.enter": lambda d: "Arrived in " + (d.get("zone") or d.get("map") or "an unknown place"),
    "instance.enter": lambda d: "Entered " + _inst(d),
    "instance.leave": lambda d: "Left " + _inst(d),
    "encounter.start": lambda d: "Encounter began: " + (d.get("name") or "unknown"),
    "encounter.end": lambda d: "Encounter ended: " + (d.get("name") or "unknown") + ", " + {
        "success": "defeated", "wipe_or_reset": "not defeated (wipe or reset)"}.get(d.get("result"), "result unknown"),
    "quest.accepted": lambda d: "Accepted " + _q(d),
    "quest.progress": lambda d: "Progress on " + _q(d) + ": " + (d.get("text") or f"objective {d.get('index', '?')}")
    + (" (done)" if d.get("finished") else ""),
    "quest.snapshot": lambda d: "Quest log at start: " + _plural(d.get("listed", len(d.get("quests") or [])), "quest")
    + " already in progress",
    "quest.rewards_offered": lambda d: "Reward window opened for " + _q(d),
    "quest.reward_selected": lambda d: "Chose a reward: " + (d.get("name") or "unknown item"),
    "quest.turned_in": lambda d: "Turned in " + _q(d),
    "item.received": lambda d: "Received " + (d.get("name") or f"item {d.get('item_id')}") + (
        f" x{d['count_delta']}" if (d.get("count_delta") or 1) > 1 else ""),
    "loot.seen": lambda d: f"Loot window showed {len(d.get('items') or [])} item(s)",
    "pvp.battleground_enter": lambda d: "Entered battleground " + (d.get("name") or ""),
    "pvp.battleground_leave": lambda d: "Left battleground " + (d.get("name") or ""),
    "pvp.battleground_result": lambda d: "Battleground " + (d.get("name") or "") + " ended: " + {
        "won": "won", "lost": "lost"}.get(d.get("outcome"), "result unknown"),
    "player.death": lambda d: "You died",
    "marker.bookmark": lambda d: "Bookmark",
    "marker.screenshot": lambda d: "Screenshot (" + ("clean scene" if d.get("preset") == "clean_scene" else "as seen")
    + (")" if d.get("status") == "succeeded" else f", {d.get('status')})"),
}
FAMILY = {"zone.enter": "place", "instance.enter": "place", "instance.leave": "place",
          "encounter.start": "boss", "encounter.end": "boss", "quest.rewards_offered": "quest",
          "quest.reward_selected": "quest", "quest.turned_in": "quest", "item.received": "quest", "loot.seen": "loot",
          "quest.accepted": "quest", "quest.progress": "quest", "quest.snapshot": "quest",
          "pvp.battleground_enter": "pvp", "pvp.battleground_leave": "pvp", "pvp.battleground_result": "pvp",
          "player.death": "death", "marker.bookmark": "bookmark", "marker.screenshot": "bookmark"}
# The small picture beside each log row (static/adventure/icon_<name>.png); anything else uses "other".
ICON = {"zone.enter": "zone", "instance.enter": "instance", "instance.leave": "instance", "encounter.start": "encounter",
        "encounter.end": "encounter", "quest.rewards_offered": "quest", "quest.reward_selected": "quest",
        "quest.turned_in": "quest", "item.received": "item", "loot.seen": "item", "pvp.battleground_enter": "pvp",
        "pvp.battleground_leave": "pvp", "pvp.battleground_result": "pvp", "player.death": "death",
        "marker.bookmark": "bookmark", "marker.screenshot": "screenshot", "quest.accepted": "quest",
        "quest.progress": "quest", "quest.snapshot": "quest"}
AS_RECORDED = "as recorded, not verified"


def link(cfg: Config, kind: str, ident) -> str | None:
    """An external "Look it up" address from [adventure_import] *_link, with a whole-number id only."""
    tpl = cfg["adventure_import"].get(kind + "_link") or ""
    if not tpl or isinstance(ident, bool) or not isinstance(ident, int) or ident <= 0:
        return None
    return tpl.replace("{id}", str(ident))


def _dur(sec) -> str:
    if not isinstance(sec, int):
        return "not recorded"
    h, rem = divmod(sec, 3600)
    m, s_ = divmod(rem, 60)
    return f"{h}:{m:02d}:{s_:02d}" if h else f"{m}:{s_:02d}"


def _items_text(items) -> str:
    out = []
    for it in items or []:
        n = it.get("name") or f"item {it.get('item_id')}"
        if it.get("name_pending"):
            n += " (name not loaded yet)"
        c = it.get("count", 1)
        out.append(f"{n} x{c}" if isinstance(c, int) and c > 1 else n)
    return ", ".join(out) if out else "none recorded"


def _objective_text(o: dict) -> str:
    """One objective as the quest log showed it, for example "Fixture Wolf slain: 8/8 (done)"."""
    text = o.get("text")
    if not text:
        text = f"Objective {o.get('index', '?')}"
        if isinstance(o.get("fulfilled"), int) and isinstance(o.get("required"), int):
            text += f": {o['fulfilled']}/{o['required']}"
    return text + (" (done)" if o.get("finished") else "")


def _objectives_text(objs: dict) -> str:
    return "; ".join(_objective_text(objs[k]) for k in sorted(objs)) if objs else "none recorded"


def _quest_summary(obs: list) -> dict:
    """Everything recorded about each quest id, so a quest row can show its whole story. Objectives keep the
    last progress the log showed, in recorded order."""
    q: dict = {}
    for o in obs:
        d = o["data"]
        if o["type"] == "quest.snapshot":
            for sq in d.get("quests") or []:
                if sq.get("quest_id") is None:
                    continue
                e = q.setdefault(sq["quest_id"], {"offered": None, "guaranteed": None, "chosen": None, "received": [],
                                                  "objectives": {}})
                for ob in sq.get("objectives") or []:
                    e["objectives"][ob["index"]] = dict(ob)
            continue
        qid = d.get("quest_id")
        if o["type"] not in ("quest.rewards_offered", "quest.reward_selected", "quest.turned_in", "item.received",
                             "quest.accepted", "quest.progress") or qid is None:
            continue
        e = q.setdefault(qid, {"offered": None, "guaranteed": None, "chosen": None, "received": [], "objectives": {}})
        if o["type"] == "quest.accepted":
            for ob in d.get("objectives") or []:
                e["objectives"][ob["index"]] = dict(ob)
        elif o["type"] == "quest.progress" and isinstance(d.get("index"), int):
            e["objectives"][d["index"]] = {k: d.get(k) for k in ("index", "text", "fulfilled", "required", "finished")}
        elif o["type"] == "quest.rewards_offered":
            e["offered"], e["guaranteed"] = d.get("choices"), d.get("guaranteed")
        elif o["type"] == "quest.reward_selected":
            e["chosen"] = (d.get("name") or f"item {d.get('item_id')}") + (
                "" if o["certainty"] == "confirmed" else f" ({CERTAINTY[o['certainty']] or 'recorded'})")
        elif o["type"] == "item.received":
            e["received"].append((d.get("name") or f"item {d.get('item_id')}")
                                 + (f" x{d['count_delta']}" if (d.get("count_delta") or 1) > 1 else ""))
    return q


def _money(c) -> str:
    if not isinstance(c, int):
        return ""
    g, rem = divmod(c, 10000)
    s_, cu = divmod(rem, 100)
    return " ".join(p for p in (f"{g}g" if g else "", f"{s_}s" if s_ else "", f"{cu}c" if cu or not c else "") if p)


def rows(cfg: Config, log: dict, tz: str) -> list[dict]:
    """Timeline rows for the editor sidebar: what happened, when, and every recorded detail."""
    tzinfo = zone(tz)
    obs = log.get("observations") or []
    quests = _quest_summary(obs)
    starts = {}
    out = []
    from ..adventure_lookup import domain as adventure_lookup
    lookup_on = adventure_lookup.enabled(cfg)
    for o in obs:
        d, typ = o["data"], o["type"]
        details: list[tuple[str, str]] = []
        links: list[tuple[str, str]] = []
        if typ == "zone.enter":
            details += [("Zone", d.get("zone") or "not recorded"), ("Map", d.get("map") or "not recorded")]
            if d.get("map_id") is not None:
                details.append(("Map ID", str(d["map_id"])))
        elif typ in ("instance.enter", "instance.leave"):
            i = d.get("instance") or {}
            details += [("Instance", i.get("name") or "not recorded"), ("Type", i.get("type") or "not recorded"),
                        ("Difficulty", i.get("difficulty") or "not recorded")]
            if i.get("max_players"):
                details.append(("Max players", str(i["max_players"])))
            if i.get("id") is not None:
                details.append(("Instance ID", str(i["id"])))
        elif typ in ("encounter.start", "encounter.end"):
            details += [("Boss or encounter", d.get("name") or "not recorded")]
            for k, label in (("encounter_id", "Encounter ID"), ("difficulty_id", "Difficulty ID"),
                             ("group_size", "Group size")):
                if d.get(k) is not None:
                    details.append((label, str(d[k])))
            if typ == "encounter.start" and d.get("encounter_id") is not None:
                starts[d["encounter_id"]] = o["t"]
            if typ == "encounter.end":
                details.append(("Result", {"success": "Defeated", "wipe_or_reset": "Not defeated (wipe or reset)"}
                                .get(d.get("result"), "Not recorded")))
                details.append(("Duration", _dur(d.get("duration"))))
            if d.get("restricted_values"):
                details.append(("Note", "The game hid some values during this encounter."))
            u = link(cfg, "encounter", d.get("encounter_id"))
            if u:
                links.append(("Look up this encounter", u))
        elif typ.startswith("quest.") or typ == "item.received":
            qid = d.get("quest_id")
            if d.get("title"):
                details.append(("Quest", d["title"]))
            if qid is not None:
                details.append(("Quest ID", str(qid)))
            if typ == "quest.rewards_offered":
                details += [("Choices offered", _items_text(d.get("choices"))),
                            ("Always given", _items_text(d.get("guaranteed")))]
            elif typ == "quest.reward_selected":
                details.append(("Chosen", d.get("name") or f"item {d.get('item_id')}"))
            elif typ == "quest.accepted":
                if d.get("level") is not None:
                    details.append(("Level", str(d["level"])))
                objs = {ob["index"]: ob for ob in d.get("objectives") or []}
                details.append((f"Objectives ({AS_RECORDED})", _objectives_text(objs)))
                if d.get("summary"):
                    details.append(("Objective summary", d["summary"]))
                if d.get("description"):
                    details.append(("Quest text", d["description"]))
                if d.get("text_cut"):
                    details.append(("Note", "The add-on shortened the quest text to fit its limits."))
            elif typ == "quest.progress":
                details.append((f"Objective ({AS_RECORDED})", _objective_text(d)))
                if d.get("updates"):
                    details.append(("Changes merged", f"{d['updates']} more update(s) in a row; this is the last"))
                if isinstance(d.get("last_t"), int):
                    details.append(("Last update", _utc(d["last_t"]).astimezone(tzinfo).strftime("%-I:%M %p")))
            elif typ == "quest.snapshot":
                for sq in d.get("quests") or []:
                    objs = {ob["index"]: ob for ob in sq.get("objectives") or []}
                    name = sq.get("title") or f"quest {sq.get('quest_id')}"
                    details.append((name + (" (complete in the log)" if sq.get("complete") else ""),
                                    _objectives_text(objs)))
                more = (d.get("listed") or 0) - len(d.get("quests") or [])
                if more > 0:
                    details.append(("Not listed", f"{more} more quest(s) were in the log"))
                details.append(("Note", "These quests were already in the log when recording started; "
                                        f"objectives are {AS_RECORDED}."))
            elif typ == "quest.turned_in":
                if d.get("xp"):
                    details.append(("Experience", f"{d['xp']:,}"))
                if d.get("money_copper"):
                    details.append(("Money", _money(d["money_copper"])))
                summary = quests.get(qid) or {}
                if summary.get("objectives"):
                    details.append((f"Objectives, last progress ({AS_RECORDED})",
                                    _objectives_text(summary["objectives"])))
                if summary.get("offered") is not None:
                    details.append(("Choices offered", _items_text(summary["offered"])))
                if summary.get("chosen"):
                    details.append(("Chosen", summary["chosen"]))
                if summary.get("received"):
                    details.append(("Received", ", ".join(summary["received"])))
            elif typ == "item.received":
                details.append(("Item", d.get("name") or f"item {d.get('item_id')}"))
                details.append(("How it was noticed", "Bag count went up after turning in the quest"))
                u = link(cfg, "item", d.get("item_id"))
                if u:
                    links.append(("Look up this item", u))
            u = link(cfg, "quest", qid)
            if u:
                links.append(("Look up this quest", u))
        elif typ == "loot.seen":
            details.append(("Shown", _items_text(d.get("items"))))
            details.append(("Note", "A loot window shows what dropped, not what you kept."))
        elif typ.startswith("pvp."):
            details.append(("Battleground", d.get("name") or "not recorded"))
            if typ == "pvp.battleground_result":
                details += [("Winner", d.get("winner") or "unknown"), ("Your side", d.get("player_faction") or "unknown")]
        elif typ == "player.death":
            details += [("Where", d.get("zone") or "not recorded"), ("Context", d.get("context") or "not recorded")]
        elif typ == "marker.screenshot":
            details.append(("Status", {"succeeded": "Taken", "failed": "Failed",
                                       "unconfirmed": "Not confirmed by the game"}.get(d.get("status"), "unknown")))
        if typ == "marker.bookmark":
            continue                                    # the bookmark's own note row shows it
        if o["certainty"] != "confirmed":
            details.append(("Certainty", CERTAINTY[o["certainty"]].capitalize()))
        if o.get("repeats"):
            details.append(("Repeated", f"{o['repeats']} more time(s)"))
        if o.get("clock_note"):
            details.append(("Clock", "Recorded earlier than the entry before it (the computer clock changed)."))
        label = WORDS[typ](d)
        if CERTAINTY[o["certainty"]]:
            label += f" ({CERTAINTY[o['certainty']]})"
        look = False
        if lookup_on:
            want = adventure_lookup.ids(cfg, o)
            look = bool(want["quests"] or want["items"])
        out.append({"t": o["t"], "seq": o["seq"], "kind": "obs", "lookup": look, "family": FAMILY[typ], "icon": ICON.get(typ, "other"),
                    "text": label,
                    "details": details, "links": links, "note": None})
    for n in log.get("notes") or []:
        bm = n["kind"] == "bookmark"
        out.append({"t": n["t"], "seq": 0, "kind": n["kind"], "family": "bookmark" if bm else "note",
                    "icon": "bookmark" if bm else "note",
                    "text": ("Bookmark" if bm else "Note") + (": " + n["text"].split("\n")[0][:80] if n["text"] else ""),
                    "details": [], "links": [], "note": n["text"], "edited": n.get("edited_at") is not None})
    out.sort(key=lambda r: (r["t"], r["seq"]))
    first = out[0]["t"] if out else None
    one_day = bool(out) and _utc(out[-1]["t"]).astimezone(tzinfo).date() == _utc(first).astimezone(tzinfo).date()
    for r in out:
        lt = _utc(r["t"]).astimezone(tzinfo)
        r["time"] = lt.strftime("%-I:%M %p") if one_day else lt.strftime("%a %-d %b, %-I:%M %p")
        r["iso"] = lt.isoformat()
    return out


def summary(cfg: Config, log: dict, tz: str) -> dict:
    s_ = log["session"]
    tzinfo = zone(tz)
    st = _utc(s_["started_at"]).astimezone(tzinfo)
    en = _utc(s_["ended_at"]).astimezone(tzinfo) if s_.get("ended_at") else None
    it = log.get("integrity") or {}
    gaps = sum(1 for g in s_.get("segments") or [] if g["kind"] == "gap")
    warnings = []
    if s_.get("interrupted"):
        warnings.append("The recording was interrupted, so it may not cover the whole adventure.")
    if s_.get("state") != "stopped":
        warnings.append("The recording wasn't stopped before export; later events may be missing.")
    if gaps:
        warnings.append(f"The recording has {gaps} gap(s) (the game was closed or reloaded).")
    if it.get("observations_dropped"):
        warnings.append(f"The add-on dropped {it['observations_dropped']} entries to stay within its limits.")
    if it.get("deleted_by_user"):
        warnings.append(f"You deleted {it['deleted_by_user']} entries before exporting.")
    return {"title": s_["title"], "started": st.strftime("%a %-d %b %Y, %-I:%M %p"),
            "ended": en.strftime("%a %-d %b %Y, %-I:%M %p") if en else "not recorded",
            "minutes": int((s_["ended_at"] - s_["started_at"]) // 60) if s_.get("ended_at") else None,
            "warnings": warnings, "recorder_version": log.get("recorder_version") or "",
            "game": " ".join(x for x in ((log.get("game") or {}).get("flavor"),
                                         (log.get("game") or {}).get("client_version")) if x)}


def overlap_note(imp: AdventureImport, ev: Event, tz: str) -> str | None:
    """A gentle note when an event story's log was recorded at a different time from the event."""
    if ev.kind == "solo":
        return None
    a0, a1 = imp.started_at, imp.ended_at or imp.started_at
    b0, b1 = ev.actual_start or ev.start_at, ev.actual_end or ev.end_at
    slack = timedelta(hours=2)
    if a0 <= b1 + slack and b0 - slack <= a1:
        return None
    when = imp.started_at.astimezone(zone(tz)).strftime("%a %-d %b, %-I:%M %p")
    return (f"This log was recorded {when}, which doesn't overlap the event's time. That's fine if it's the "
            "right session; it is only for your writing.")
