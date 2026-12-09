"""Look up: quest and item details from Blizzard's game data for one Adventure log entry.

Only on request (the Look up button in the entry's details window), never during import. Only IDs the
entry itself holds are looked up, so this is not a general Blizzard proxy. Nothing from the log is sent:
Blizzard sees a quest or item ID from QuestersBoard's server. Answers use the shared Blizzard cache
([blizzard] cache_hours_static). What is shown is labelled as Blizzard's data, kept apart from what the
add-on recorded, and never written into the log or the story.

UNVERIFIED live: the shape of /data/wow/quest/{id} for WoW: Forever. `questersboard-admin blizzard
probe-quest forever --id N` shows what Blizzard sends. Fields that aren't there are left out, never guessed.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from questersboard.config import Config

from ..items import domain as item_links
from ..profiles.domain import _label

ITEM_KEYS = {"loot.seen": ("items",), "quest.rewards_offered": ("choices", "guaranteed")}
SINGLE_ITEM = ("quest.reward_selected", "item.received")


def enabled(cfg: Config) -> bool:
    ai = cfg["adventure_import"]
    return bool(ai.get("lookup_enabled")) and bool(cfg["blizzard"].get("enabled")) and \
        (ai.get("lookup_quests") or ai.get("lookup_items"))


def _ok_id(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2 ** 31


def ids(cfg: Config, o: dict) -> dict:
    """{"quests": [id, ...], "items": [(id, recorded name), ...]} that one observation holds, distinct, in
    order, at most max_items_per_lookup in total (quests first)."""
    ai = cfg["adventure_import"]
    d, typ = o.get("data") or {}, o.get("type") or ""
    quests: list[int] = []
    items: list[tuple[int, str]] = []
    if ai.get("lookup_quests"):
        if typ.startswith("quest.") or typ == "item.received":
            if _ok_id(d.get("quest_id")):
                quests.append(d["quest_id"])
        if typ == "quest.snapshot":
            quests += [q["quest_id"] for q in d.get("quests") or [] if isinstance(q, dict) and _ok_id(q.get("quest_id"))]
    if ai.get("lookup_items"):
        for k in ITEM_KEYS.get(typ, ()):
            for it in d.get(k) or []:
                if isinstance(it, dict) and _ok_id(it.get("item_id")):
                    items.append((it["item_id"], it.get("name") if isinstance(it.get("name"), str) else ""))
        if typ in SINGLE_ITEM and _ok_id(d.get("item_id")):
            items.append((d["item_id"], d.get("name") if isinstance(d.get("name"), str) else ""))
    cap = ai.get("max_items_per_lookup", 10)
    q_out = list(dict.fromkeys(quests))[:cap]
    seen: set[int] = set()
    i_out = []
    for iid, nm in items:
        if iid not in seen and len(q_out) + len(i_out) < cap:
            seen.add(iid)
            i_out.append((iid, nm))
    return {"quests": q_out, "items": i_out, "more": max(0, len(dict.fromkeys(quests)) + len({i for i, _ in items})
                                                        - len(q_out) - len(i_out))}


def find_observation(log: dict, seq) -> dict | None:
    if not _ok_id(seq) and seq != 0:
        return None
    return next((o for o in log.get("observations") or [] if o.get("seq") == seq), None)


def item_ids_in(log: dict) -> set[int]:
    """Every item ID the log holds (for the icon route)."""
    out: set[int] = set()
    for o in log.get("observations") or []:
        d, typ = o.get("data") or {}, o.get("type") or ""
        for k in ITEM_KEYS.get(typ, ()):
            out |= {it["item_id"] for it in d.get(k) or [] if isinstance(it, dict) and _ok_id(it.get("item_id"))}
        if typ in SINGLE_ITEM and _ok_id(d.get("item_id")):
            out.add(d["item_id"])
    return out


def sources(cfg: Config) -> list[tuple]:
    """(edition, region, label) in order: lookup_edition, then lookup_fallbacks."""
    ai = cfg["adventure_import"]
    labels = cfg["item_links"].get("source_labels") or {}
    out = []
    for k in [ai["lookup_edition"], *ai["lookup_fallbacks"]]:
        ed = cfg.edition(k)
        region = ai["lookup_region"] if ai["lookup_region"] in ed.regions else ed.default_region
        out.append((ed, region, labels.get(k) or ed.name))
    return out


def _money(copper) -> str:
    if not isinstance(copper, int) or isinstance(copper, bool) or copper <= 0:
        return ""
    g, rem = divmod(copper, 10000)
    sv, c = divmod(rem, 100)
    return " ".join(f"{n}{u}" for n, u in ((g, "g"), (sv, "s"), (c, "c")) if n)


def _reward_items(node, ids: list | None = None) -> list[str]:
    """Item names anywhere under rewards.items, whatever the exact nesting (UNVERIFIED for Forever). With
    ids, also appends [item ID, name, quantity] for each one Blizzard gives an ID (for its item popup)."""
    names: list[str] = []

    def walk(x, depth=0):
        if depth > 4 or len(names) >= 12:
            return
        if isinstance(x, list):
            for y in x:
                walk(y, depth + 1)
        elif isinstance(x, dict):
            it = x.get("item") if isinstance(x.get("item"), dict) else None
            nm = _label(it) if it else ""
            if nm:
                q = x.get("quantity")
                names.append(nm[:120] + (f" x{q}" if isinstance(q, int) and q > 1 else ""))
                iid = it.get("id")
                if ids is not None and isinstance(iid, int) and not isinstance(iid, bool) and iid > 0:
                    ids.append([iid, nm[:120], q if isinstance(q, int) and q > 1 else 1])
                return
            for v in x.values():
                if isinstance(v, (list, dict)):
                    walk(v, depth + 1)
    walk(node)
    return names


def parse_quest(body: dict) -> dict:
    """The parts of a /data/wow/quest/{id} answer worth showing; absent fields are left out."""
    q: dict = {}
    if _label(body.get("title")) or isinstance(body.get("title"), str):
        q["title"] = (_label(body.get("title")) or body.get("title") or "")[:200]
    area = body.get("area")
    if isinstance(area, dict) and _label(area):
        q["zone"] = _label(area)[:120]
    cat = body.get("category")
    if "zone" not in q and isinstance(cat, dict) and _label(cat):
        q["zone"] = _label(cat)[:120]
    desc = body.get("description")
    if isinstance(desc, str) and desc.strip():
        q["description"] = desc.strip()[:2000]
    req = body.get("requirements") if isinstance(body.get("requirements"), dict) else {}
    lo, hi = req.get("min_character_level"), req.get("max_character_level")
    if isinstance(lo, int) and lo > 0:
        q["min_level"] = lo
    if isinstance(hi, int) and hi > 0:
        q["max_level"] = hi
    fac = req.get("faction")
    if isinstance(fac, dict) and _label(fac):
        q["faction"] = _label(fac)[:40]
    rw = body.get("rewards") if isinstance(body.get("rewards"), dict) else {}
    if isinstance(rw.get("experience"), int) and rw["experience"] > 0:
        q["xp"] = f"{rw['experience']:,}"
    mon = rw.get("money")
    m = _money(mon.get("value") if isinstance(mon, dict) else mon)
    if m:
        q["money"] = m
        cp = mon.get("value") if isinstance(mon, dict) else mon
        g, rem = divmod(cp, 10000)
        q["money_coins"] = {"gold": str(g), "silver": str(rem // 100), "copper": str(rem % 100)}
    reps = []
    for r_ in rw.get("reputations") or []:
        if isinstance(r_, dict) and isinstance(r_.get("reward"), dict) and _label(r_["reward"]):
            v = r_.get("value")
            reps.append(_label(r_["reward"])[:60] + (f" +{v:,}" if isinstance(v, int) else ""))
    if reps:
        q["reputation"] = ", ".join(reps[:6])
    rids: list = []
    its = _reward_items(rw.get("items"), rids)
    if its:
        q["reward_items"] = ", ".join(its)   # not "items": templates would read dict.items
    if rids:
        q["reward_ids"] = rids               # [[item ID, name, quantity]]: the popup's item tooltips
    return q


def quest(s: Session | None, bz, cfg: Config, qid: int) -> dict:
    """{"found": parsed, "source": label} from the first source that has it, or {"why": text}."""
    hours = cfg["blizzard"].get("cache_hours_static", 168)
    notes = []
    for ed, region, label in sources(cfg):
        if ed.capability("quests") == "unsupported":
            notes.append(f"{label}: quest data is marked unsupported in this site's config")
            continue
        sns = ed.namespace("static", region)
        if not sns:
            continue
        try:
            st, body = bz.get(s, region, f"/data/wow/quest/{qid}", sns, hours)
        except Exception:                     # noqa: BLE001 - one failed lookup never breaks the page
            notes.append(f"{label}: Blizzard didn't answer")
            continue
        if st == 200 and isinstance(body, dict):
            parsed = parse_quest(body)
            if parsed:
                return {"id": qid, "found": parsed, "source": label}
        notes.append(f"{label}: no quest {qid}")
    return {"id": qid, "why": "; ".join(notes) or "No source is configured."}


def item(s: Session | None, bz, cfg: Config, iid: int, recorded: str = "") -> dict:
    hours = cfg["blizzard"].get("cache_hours_static", 168)
    notes = []
    for ed, region, label in sources(cfg):
        try:
            got = item_links.by_id(s, bz, ed, region, hours, iid, recorded)
        except Exception:                     # noqa: BLE001
            got = None
        if got:
            return {"id": iid, "recorded": recorded, "found": got, "source": label,
                    "lines": item_links.tooltip_lines(got.get("tip") or {})}
        notes.append(f"{label}: no item {iid}")
    return {"id": iid, "recorded": recorded, "why": "; ".join(notes) or "No source is configured."}


def run(s: Session | None, bz, cfg: Config, o: dict) -> dict:
    """Everything the Look up section shows for one observation."""
    want = ids(cfg, o)
    return {"quests": [quest(s, bz, cfg, q) for q in want["quests"]],
            "items": [item(s, bz, cfg, i, nm) for i, nm in want["items"]],
            "more": want["more"]}


def icon_url(s: Session | None, bz, cfg: Config, iid: int) -> str | None:
    for ed, region, _label_ in sources(cfg):
        got = item_links.by_id(s, bz, ed, region, cfg["blizzard"].get("cache_hours_static", 168), iid)
        if got:
            return got.get("icon")
    return None
