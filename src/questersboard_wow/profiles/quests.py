"""Completed quests and Compare: a character's completed quests from Blizzard, grouped by zone.

Blizzard's /quests/completed page gives each quest's ID (and on some games its name). The zone comes from
Blizzard's quest lookup (/data/wow/quest/{id}) in the character's own game, read through the shared Blizzard
cache ([blizzard] cache_hours_static) and filled in a little at a time by the web service (the
"web.quest_zones" job), never on page load. A quest whose zone isn't looked up yet, or that Blizzard has no
zone for, is listed under its own heading and never guessed. Nothing here touches the game itself, and no
other quest site or database is used.

Who sees what: the list is part of the Progress group, so it follows the character's Progress sharing.
Compare needs Progress visible on both characters.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain import outbox
from questersboard.domain.timeutil import now
from questersboard.models import Character
from questersboard.sorting import alpha
from questersboard_wow.models import ApiCache, CharacterProfile

ZONES_JOB = "web.quest_zones"
MAX_QUESTS = 5000                     # a character's list is cut here (Blizzard's lists are far shorter)
NOT_YET = "Zone not looked up yet"
NO_ZONE = "No zone from Blizzard"


def completed_list(body: dict) -> list[list]:
    """[[quest ID, name or ""], ...] from a /quests/completed answer, distinct, in Blizzard's order."""
    out, seen = [], set()
    for q in body.get("quests") or []:
        if not isinstance(q, dict):
            continue
        qid = q.get("id")
        if not isinstance(qid, int) or isinstance(qid, bool) or qid <= 0 or qid in seen:
            continue
        seen.add(qid)
        name = q.get("name")
        out.append([qid, name.strip()[:200] if isinstance(name, str) else ""])
        if len(out) >= MAX_QUESTS:
            break
    return out


def quest_list(prof: CharacterProfile) -> list[list]:
    return ((prof.groups or {}).get("progress") or {}).get("quest_list") or []


def source(cfg: Config, prof: CharacterProfile) -> tuple[str, str, str] | None:
    """(region, static namespace, label) for zone lookups: the character's own game when Blizzard serves its
    quests, else the first of [adventure_import] lookup_fallbacks that does (its name is shown on the page,
    since quest IDs are shared but a zone may differ between games). None when no game has them."""
    keys = [prof.edition, *((cfg.raw.get("adventure_import") or {}).get("lookup_fallbacks") or [])]
    for k in dict.fromkeys(keys):
        if k not in cfg.editions:
            continue
        ed = cfg.edition(k)
        if ed.capability("quests") == "unsupported":
            continue
        region = prof.region if prof.region in ed.regions else ed.default_region
        sns = ed.namespace("static", region)
        if sns:
            return region, sns, ed.name
    return None


def _source(cfg: Config, prof: CharacterProfile) -> tuple[str, str] | None:
    got = source(cfg, prof)
    return got[:2] if got else None


def _key(region: str, sns: str, qid: int) -> str:
    return f"{region}|{sns}|/data/wow/quest/{qid}|en_US"     # the same key the Blizzard client caches under


def cached(s: Session, cfg: Config, prof: CharacterProfile, ids: list[int]) -> dict[int, dict]:
    """{quest ID: {"zone", "title"}} for the quests the cache already holds (fresh rows only). A quest
    Blizzard answered without a zone has zone ""; one it doesn't know isn't in the result."""
    src = _source(cfg, prof)
    if src is None or not ids:
        return {}
    keys = {_key(*src, q): q for q in ids}
    out: dict[int, dict] = {}
    t = now()
    from questersboard_wow.adventure_lookup.domain import parse_quest
    klist = list(keys)
    for i in range(0, len(klist), 500):
        for row in s.scalars(select(ApiCache).where(ApiCache.key.in_(klist[i:i + 500]),
                                                    ApiCache.expires_at > t)):
            qid = keys[row.key]
            if row.status == 200 and isinstance(row.body, dict):
                p = parse_quest(row.body)
                out[qid] = {"zone": p.get("zone", ""), "title": p.get("title", "")}
            else:
                out[qid] = {"zone": "", "title": ""}
    return out


def missing(s: Session, cfg: Config, prof: CharacterProfile) -> list[int]:
    if _source(cfg, prof) is None:
        return []
    ids = [q[0] for q in quest_list(prof)]
    have = cached(s, cfg, prof, ids)
    return [q for q in ids if q not in have]


def ask_for_zones(s: Session, cfg: Config, prof: CharacterProfile) -> bool:
    """Queue the zone lookups for a character when some are missing. True when queued."""
    if not cfg["blizzard"].get("enabled") or not cfg["blizzard"].get("quest_zone_lookups", 50):
        return False
    if not missing(s, cfg, prof):
        return False
    outbox.enqueue(s, ZONES_JOB, str(prof.character_id), {"character_id": prof.character_id})
    return True


def fill_zones(s: Session, cfg: Config, bz, character_id: int) -> int:
    """The web service's half: look up at most [blizzard] quest_zone_lookups missing zones for one
    character through the cached Blizzard client. Returns how many are still missing."""
    prof = s.get(CharacterProfile, character_id)
    if prof is None or not cfg["blizzard"].get("enabled"):
        return 0
    src = _source(cfg, prof)
    if src is None:
        return 0
    todo = missing(s, cfg, prof)
    budget = int(cfg["blizzard"].get("quest_zone_lookups", 50))
    hours = cfg["blizzard"].get("cache_hours_static", 168)
    done = 0
    for qid in todo[:budget]:
        try:
            bz.get(s, src[0], f"/data/wow/quest/{qid}", src[1], hours)
        except Exception:                     # noqa: BLE001 - Blizzard busy or down: try the rest later
            break
        done += 1
    return len(todo) - done


def next_run(cfg: Config):
    return now() + timedelta(seconds=int(cfg["blizzard"].get("quest_zone_pause_seconds", 20)))


def rows(s: Session, cfg: Config, prof: CharacterProfile) -> list[dict]:
    """[{"id", "name", "zone"}] for every completed quest: the name from Blizzard's list, else from the
    quest lookup, else "Quest <ID>"; the zone from the lookup, else NOT_YET or NO_ZONE."""
    lst = quest_list(prof)
    info = cached(s, cfg, prof, [q[0] for q in lst])
    out = []
    for qid, name in lst:
        got = info.get(qid)
        zone = (got["zone"] or NO_ZONE) if got is not None else NOT_YET
        title = name or (got or {}).get("title") or f"Quest {qid}"
        out.append({"id": qid, "name": title, "zone": zone})
    return out


def grouped(items: list[dict], query: str = "") -> list[tuple[str, list[dict]]]:
    """[(zone, quests A to Z)] with zones A to Z, the two unknown headings last. query filters on the quest
    or zone name (case-insensitive)."""
    q = query.strip().lower()
    by: dict[str, list[dict]] = {}
    for it in items:
        if q and q not in it["name"].lower() and q not in it["zone"].lower():
            continue
        by.setdefault(it["zone"], []).append(it)
    zones = alpha([z for z in by if z not in (NOT_YET, NO_ZONE)], lambda z: z)
    zones += [z for z in (NO_ZONE, NOT_YET) if z in by]
    return [(z, alpha(by[z], lambda it: it["name"])) for z in zones]


def compare(a: list[dict], b: list[dict]) -> dict[str, list[dict]]:
    """{"both", "only_a", "only_b"} by quest ID. Zones and names come from A, else B."""
    ids_a, ids_b = {x["id"] for x in a}, {x["id"] for x in b}
    by_b = {x["id"]: x for x in b}
    return {"both": [x for x in a if x["id"] in ids_b],
            "only_a": [x for x in a if x["id"] not in ids_b],
            "only_b": [by_b[i] for i in by_b if i not in ids_a]}


def compare_choices(s: Session, viewer_id: int, ch: Character, prof: CharacterProfile,
                    visible_groups, vguilds) -> list[tuple[int, str]]:
    """Characters the viewer may compare with: same game, another character, Progress visible to the
    viewer and a completed list present. (id, "Name · owner's or 'yours'"), A to Z, at most 200."""
    q = (select(Character, CharacterProfile).join(CharacterProfile, CharacterProfile.character_id == Character.id)
         .where(CharacterProfile.edition == prof.edition, Character.archived_at.is_(None),
                Character.id != ch.id))
    out = []
    for c, p in s.execute(q):
        if "progress" in visible_groups(p, c, viewer_id, vguilds) and quest_list(p):
            out.append((c.id, f"{c.name} (yours)" if c.member_id == viewer_id else c.name))
    return alpha(out, lambda x: x[1])[:200]
