"""Completed quests and Compare: a character's completed quests from Blizzard, grouped by zone.

Blizzard's /quests/completed page gives each quest's ID (and on some games its name). The zone comes from
Blizzard's quest lookup (/data/wow/quest/{id}): the character's own game first, then each of
[adventure_import] lookup_fallbacks for quests it has no zone for (tagged with that game's name), read through the shared Blizzard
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


def sources(cfg: Config, prof: CharacterProfile) -> list[tuple[str, str, str, bool]]:
    """[(region, static namespace, label, own game?)] tried in order for each quest: the character's own game
    first, then [adventure_import] lookup_fallbacks. A game whose api_status quests is "unsupported" is left
    out. A zone found in another game is tagged with that game's name (quest numbers are shared, but a zone
    can differ between games)."""
    keys = [prof.edition, *((cfg.raw.get("adventure_import") or {}).get("lookup_fallbacks") or [])]
    out = []
    for k in dict.fromkeys(keys):
        if k not in cfg.editions:
            continue
        ed = cfg.edition(k)
        if ed.capability("quests") == "unsupported":
            continue
        region = prof.region if prof.region in ed.regions else ed.default_region
        sns = ed.namespace("static", region)
        if sns:
            out.append((region, sns, ed.name, k == prof.edition))
    return out


def _key(region: str, sns: str, qid: int) -> str:
    return f"{region}|{sns}|/data/wow/quest/{qid}|en_US"     # the same key the Blizzard client caches under


def _answers(s: Session, keys: list[str]) -> dict[str, dict | None]:
    """{cache key: parsed quest, or None when Blizzard didn't know it} for fresh cache rows."""
    from questersboard_wow.adventure_lookup.domain import parse_quest
    out: dict[str, dict | None] = {}
    t = now()
    for i in range(0, len(keys), 500):
        for row in s.scalars(select(ApiCache).where(ApiCache.key.in_(keys[i:i + 500]), ApiCache.expires_at > t)):
            out[row.key] = parse_quest(row.body) if row.status == 200 and isinstance(row.body, dict) else None
    return out


def _resolve(s: Session, cfg: Config, prof: CharacterProfile, ids: list[int]):
    """({quest ID: {"zone", "title", "from"}} for settled quests, {quest ID: next source to ask}).
    A quest is settled once a game in order gives its zone, or every game has answered without one. "from"
    is the other game's name when the zone came from there ("" for the character's own game)."""
    srcs = sources(cfg, prof)
    if not srcs or not ids:
        return {}, {}
    ans = _answers(s, [_key(r, n, q) for q in ids for r, n, _l, _o in srcs])
    done: dict[int, dict] = {}
    todo: dict[int, tuple] = {}
    for q in ids:
        title, first = "", {}
        for src in srcs:
            k = _key(src[0], src[1], q)
            if k not in ans:
                todo[q] = src
                break
            got = ans[k] or {}
            title = title or got.get("title", "")
            first = first or got
            if got.get("zone"):
                done[q] = {"zone": got["zone"], "title": title, "from": "" if src[3] else src[2], "info": got}
                break
        else:
            done[q] = {"zone": "", "title": title, "from": "", "info": first}
    return done, todo


class _CacheOnly:
    """The Blizzard client's reads, from the shared cache only: a page never waits on Blizzard. A miss raises
    LookupError (the web service's quest job fills it in later)."""
    from questersboard_wow.blizzard.client import Blizzard as _B
    media_icon = _B.media_icon

    def __init__(self, cfg: Config):
        self.bz = cfg["blizzard"]

    def get(self, s, region, path, namespace, cache_hours, locale="en_US", params=None):
        if params:
            raise LookupError(path)
        hit = s.get(ApiCache, f"{region}|{namespace}|{path}|{locale}"[:300])
        if hit is None or hit.expires_at <= now():
            raise LookupError(path)
        return hit.status, hit.body


def _item_sources(cfg: Config, prof: CharacterProfile) -> list[tuple]:
    """[(edition, region)] for reward item lookups, in the same order as the quest lookups."""
    keys = [prof.edition, *((cfg.raw.get("adventure_import") or {}).get("lookup_fallbacks") or [])]
    out = []
    for k in dict.fromkeys(keys):
        if k in cfg.editions:
            ed = cfg.edition(k)
            region = prof.region if prof.region in ed.regions else ed.default_region
            if ed.namespace("static", region):
                out.append((ed, region))
    return out


def reward_ids(info: dict) -> list[int]:
    return [r[0] for r in info.get("reward_ids") or [] if isinstance(r, list) and r and isinstance(r[0], int)]


def reward_cards(s: Session, cfg: Config, prof: CharacterProfile, iids) -> tuple[dict[int, dict], list[tuple]]:
    """({item ID: {id, name, quality, tip, icon}} for reward items already in the cache, [(item ID, edition,
    region)] still to look up). The character's own game first, then the fallbacks; nothing is guessed."""
    from questersboard_wow.items import domain as item_links
    hours = cfg["blizzard"].get("cache_hours_static", 168)
    srcs = _item_sources(cfg, prof)
    co = _CacheOnly(cfg)
    found: dict[int, dict] = {}
    todo: list[tuple] = []
    for iid in dict.fromkeys(iids):
        for ed, region in srcs:
            sns = ed.namespace("static", region)
            try:
                st, _b = co.get(s, region, f"/data/wow/item/{iid}", sns, hours)
            except LookupError:
                todo.append((iid, ed, region))
                break
            if st != 200:
                continue
            got = item_links.by_id(s, co, ed, region, hours, iid)
            if got:
                found[iid] = got
            break
    return found, todo


def cached(s: Session, cfg: Config, prof: CharacterProfile, ids: list[int]) -> dict[int, dict]:
    """{quest ID: {"zone", "title", "from", "info"}} for the quests already settled from the cache. A quest no game
    gave a zone for has zone ""; one still being looked up isn't in the result."""
    return _resolve(s, cfg, prof, ids)[0]


def missing(s: Session, cfg: Config, prof: CharacterProfile) -> list[int]:
    """Quests still to look up, then reward items of looked-up quests still to look up (as negative IDs)."""
    done, todo = _resolve(s, cfg, prof, [q[0] for q in quest_list(prof)])
    items = [i for d in done.values() for i in reward_ids(d.get("info") or {})]
    return list(todo) + [-t[0] for t in reward_cards(s, cfg, prof, items)[1]]


def ask_for_zones(s: Session, cfg: Config, prof: CharacterProfile) -> bool:
    """Queue the zone lookups for a character when some are missing. True when queued."""
    if not cfg["blizzard"].get("enabled") or not cfg["blizzard"].get("quest_zone_lookups", 50):
        return False
    if not missing(s, cfg, prof):
        return False
    outbox.enqueue(s, ZONES_JOB, str(prof.character_id), {"character_id": prof.character_id})
    return True


def fill_zones(s: Session, cfg: Config, bz, character_id: int) -> int:
    """The web service's half: look up at most [blizzard] quest_zone_lookups missing quests and reward items
    for one character through the cached Blizzard client. Returns how many are still missing.

    The reward items of quests already looked up don't wait for every other quest: while both are pending,
    half of each run's budget goes to the items, so one quest Blizzard keeps failing on can't hold back the
    item popups of all the others."""
    from questersboard_wow.items import domain as item_links
    prof = s.get(CharacterProfile, character_id)
    if prof is None or not cfg["blizzard"].get("enabled"):
        return 0
    ids = [q[0] for q in quest_list(prof)]
    budget = int(cfg["blizzard"].get("quest_zone_lookups", 50))
    hours = cfg["blizzard"].get("cache_hours_static", 168)

    def items_due():
        done = _resolve(s, cfg, prof, ids)[0]
        return reward_cards(s, cfg, prof, [i for d in done.values() for i in reward_ids(d.get("info") or {})])[1]

    todo = _resolve(s, cfg, prof, ids)[1]
    need = items_due()
    for_items = (budget // 2 if todo else budget) if need else 0
    for_quests = budget - for_items
    quest_ok = True
    for qid, src in list(todo.items())[:for_quests]:
        try:
            bz.get(s, src[0], f"/data/wow/quest/{qid}", src[1], hours)
        except Exception:                     # noqa: BLE001 - Blizzard busy or down: try the rest later
            quest_ok = False
            break
        for_quests -= 1
    if quest_ok and for_quests > 0:           # quests settled this run may have items of their own
        need = items_due()
        for_items += for_quests
    for iid, ed, region in need[:max(for_items, 0)]:
        try:
            item_links.by_id(s, bz, ed, region, hours, iid)
        except Exception:                     # noqa: BLE001
            break
    left = len(_resolve(s, cfg, prof, ids)[1])
    return left + len(items_due())


def next_run(cfg: Config):
    return now() + timedelta(seconds=int(cfg["blizzard"].get("quest_zone_pause_seconds", 20)))


def rows(s: Session, cfg: Config, prof: CharacterProfile) -> list[dict]:
    """[{"id", "name", "zone", "from", "info"}] for every completed quest: the name from Blizzard's list, else
    from the quest lookup, else "Quest <ID>"; the zone from the lookup, else NOT_YET or NO_ZONE. "info" is
    the parsed quest lookup (description, levels, rewards; adventure_lookup.parse_quest), {} until looked up."""
    lst = quest_list(prof)
    info = cached(s, cfg, prof, [q[0] for q in lst])
    cards, due = reward_cards(s, cfg, prof, [i for g in info.values() for i in reward_ids(g.get("info") or {})])
    pending = {t[0] for t in due}             # still to look up; the rest Blizzard has no item details for
    for g in info.values():
        i = g.get("info") or {}
        if i.get("reward_ids"):
            i["reward_list"] = [{"id": r[0], "name": (cards.get(r[0]) or {}).get("name") or r[1], "qty": r[2],
                                 "card": cards.get(r[0]), "pending": r[0] in pending} for r in i["reward_ids"]]
    out = []
    for qid, name in lst:
        got = info.get(qid)
        zone = (got["zone"] or NO_ZONE) if got is not None else NOT_YET
        title = name or (got or {}).get("title") or f"Quest {qid}"
        out.append({"id": qid, "name": title, "zone": zone, "from": (got or {}).get("from", ""),
                    "info": (got or {}).get("info") or {}})
    return out


SHOW = {"all": "All quests", "repeat": "Done more than once", "rewards": "With rewards from Blizzard"}


def _entries(items: list[dict]) -> list[dict]:
    """Quests with the same name in one zone become one entry: {"name", "ids", "n", "info", "from",
    "level"}, A to Z. "info" is the first looked-up quest's; "level" is Blizzard's required level, if any."""
    by: dict[str, list[dict]] = {}
    for it in items:
        by.setdefault(it["name"], []).append(it)
    out = []
    for name, its in by.items():
        its = sorted(its, key=lambda x: x["id"])
        info = next((x.get("info") for x in its if x.get("info")), None) or {}
        out.append({"name": name, "ids": [x["id"] for x in its], "n": len(its), "info": info,
                    "from": next((x.get("from") for x in its if x.get("from")), ""),
                    "level": info.get("min_level") or 0})
    return alpha(out, lambda e: e["name"])


def _has_rewards(e: dict) -> bool:
    i = e["info"]
    return any(i.get(k) for k in ("xp", "money", "reputation", "reward_items"))


def grouped(items: list[dict], query: str = "", show: str = "all") -> list[dict]:
    """[{"zone", "entries", "count", "levels"}] with zones A to Z and the two unknown headings last.
    Repeats of a quest name in a zone are one entry (see _entries); "count" is the quests, "levels" is
    (lowest, highest) required level from Blizzard, or None. query filters on the quest or zone name
    (case-insensitive); show is a SHOW key."""
    q = query.strip().lower()
    by: dict[str, list[dict]] = {}
    for it in items:
        if q and q not in it["name"].lower() and q not in it["zone"].lower():
            continue
        by.setdefault(it["zone"], []).append(it)
    zones = alpha([z for z in by if z not in (NOT_YET, NO_ZONE)], lambda z: z)
    zones += [z for z in (NO_ZONE, NOT_YET) if z in by]
    out = []
    for z in zones:
        ents = _entries(by[z])
        if show == "repeat":
            ents = [e for e in ents if e["n"] > 1]
        elif show == "rewards":
            ents = [e for e in ents if _has_rewards(e)]
        if not ents:
            continue
        lv = [e["level"] for e in ents if e["level"]]
        out.append({"zone": z, "entries": ents, "count": sum(e["n"] for e in ents),
                    "levels": (min(lv), max(lv)) if lv else None})
    return out


def summary(items: list[dict]) -> dict:
    """{"zones", "repeat_names", "repeat_quests", "looked_up"} for the chips above the list."""
    zones = {it["zone"] for it in items if it["zone"] not in (NOT_YET, NO_ZONE)}
    names: dict[tuple, int] = {}
    for it in items:
        names[(it["zone"], it["name"])] = names.get((it["zone"], it["name"]), 0) + 1
    rep_ = [n for n in names.values() if n > 1]
    return {"zones": len(zones), "repeat_names": len(rep_), "repeat_quests": sum(rep_),
            "looked_up": sum(1 for it in items if it["zone"] != NOT_YET)}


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


# --------------------------------------------------------------------------- Quest check
# "Have I done this quest?" for the viewer's own characters, and for an event's signed-up characters whose
# Progress the viewer may see. Read from the same completed lists, so it lags Blizzard by up to the refresh
# interval ([blizzard] auto_refresh_hours) plus Blizzard's own delay. Nothing new is stored.

MAX_MATCHES = 12


def _number(query: str) -> int | None:
    import re
    m = re.fullmatch(r"\s*(?:quest\s*)?#?\[?\s*(\d{1,7})\s*\]?\s*", query, re.IGNORECASE)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def check(s: Session, cfg: Config, viewer_id: int, query: str, people: list[tuple]) -> dict:
    """people: [(Character, CharacterProfile or None, label, visible?)] in the order to show.
    Returns {"query", "quest": {"id", "name"} or None, "matches": [{"id", "name"}] (several names match),
    "reason": "" | "empty" | "not_found" | "too_many", "rows": [{"label", "name", "edition", "status"}]}.
    status: "done", "not_done", "no_list" (no completed list from Blizzard yet) or "hidden" (Progress not
    shared with the viewer)."""
    q = (query or "").strip()[:60]
    out = {"query": q, "quest": None, "matches": [], "reason": "", "rows": []}
    if not q:
        out["reason"] = "empty"
        return out
    names: dict[int, str] = {}
    lists: dict[int, set] = {}
    for ch, prof, _label, vis in people:
        if prof is None or not vis:
            continue
        lst = quest_list(prof)
        lists[ch.id] = {x[0] for x in lst}
        for qid, name in lst:
            if name and qid not in names:
                names[qid] = name
        for qid, got in cached(s, cfg, prof, [x[0] for x in lst if not x[1]]).items():
            if got.get("title") and qid not in names:
                names[qid] = got["title"]
    num = _number(q)
    if num is None:
        needle = q.lower()
        hits = alpha([{"id": i, "name": n} for i, n in names.items() if needle in n.lower()], lambda x: x["name"])
        exact = [h for h in hits if h["name"].lower() == needle]
        if len({h["name"].lower() for h in exact}) == 1 and len(exact) == 1:
            hits = exact
        if not hits:
            out["reason"] = "not_found"
            return out
        if len(hits) > 1:
            out["matches"] = hits[:MAX_MATCHES]
            out["reason"] = "too_many" if len(hits) > MAX_MATCHES else ""
            if len(hits) > MAX_MATCHES:
                out["matches"] = []
            return out
        num = hits[0]["id"]
    out["quest"] = {"id": num, "name": names.get(num) or f"Quest {num}"}
    for ch, prof, label, vis in people:
        if not vis:
            st = "hidden"
        elif prof is None or not quest_list(prof):
            st = "no_list"
        else:
            st = "done" if num in lists.get(ch.id, set()) else "not_done"
        ed = cfg.edition(prof.edition).name if prof is not None and prof.edition in cfg.editions else ""
        out["rows"].append({"label": label, "name": ch.name, "edition": ed, "status": st})
    return out
