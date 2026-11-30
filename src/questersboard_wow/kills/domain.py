"""Dungeon clears from Blizzard's boss kill counts ([progression.switches] blizzard_clears).

- Each refresh of a Battle.net-verified character reads its statistics page (Dungeons & Raids, Boss
  Kills) and saves the counts. A count is that many clears of the dungeon the boss belongs to, including
  kills from before the first read.
- Bosses map to dungeons through catalog/boss_kills.toml, then the dungeon named in brackets. Several
  bosses of one dungeon count once (the higher count). A boss that matches nothing goes to the admin
  review list; approving it with --dungeon says which dungeon it is. Raids are not part of this.
- A kill Blizzard dates inside an event the member was part of is noted against that event: the host
  checklist starts with the dungeon ticked, and once the event credits it the clear is counted once.
- Blizzard clears count for dungeon levels, Dungeon Delver and the dungeon achievements, never for XP.
Only Blizzard's own numbers are used; nobody can mark a clear themselves.
"""

from __future__ import annotations

import logging
import re
import tomllib
from datetime import datetime, timedelta, timezone
from importlib import resources

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.models import Attendance, Character, Event, ProgressionReview, ReferenceOption, Signup
from questersboard_wow.models import BlizzardEventKill, BlizzardKillCount

log = logging.getLogger(__name__)

PAGE = "/achievements/statistics"
CATEGORY_IDS = {14807}          # Dungeons & Raids
SUB_IDS = {14821}               # Boss Kills
_BRACKET = re.compile(r"\(([^()]+)\)\s*$")
REVIEW_KIND = "boss_kill"


def on(cfg: Config) -> bool:
    from questersboard.domain import progression
    return progression.on(cfg) and progression.dungeons_on(cfg) and progression.switch(cfg, "blizzard_clears")


def mapping() -> dict[int, str]:
    raw = tomllib.loads(resources.files("questersboard_wow.catalog").joinpath("boss_kills.toml").read_text())
    return {int(k): str(v) for k, v in (raw.get("stats") or {}).items()}


# --------------------------------------------------------------------------- reading Blizzard's page

def parse(body: dict) -> list[dict]:
    """The Boss Kills statistics from a statistics page: [{id, name, quantity, at}]."""
    out = []
    for cat in (body or {}).get("categories") or []:
        if not isinstance(cat, dict):
            continue
        if cat.get("id") not in CATEGORY_IDS and str(cat.get("name", "")).casefold() != "dungeons & raids":
            continue
        for sub in cat.get("sub_categories") or []:
            if not isinstance(sub, dict):
                continue
            if sub.get("id") not in SUB_IDS and str(sub.get("name", "")).casefold() != "boss kills":
                continue
            for st in sub.get("statistics") or []:
                try:
                    sid, qty = int(st["id"]), int(float(st.get("quantity") or 0))
                except (KeyError, TypeError, ValueError):
                    continue
                ts = st.get("last_updated_timestamp")
                at = datetime.fromtimestamp(ts / 1000, tz=timezone.utc) if isinstance(ts, (int, float)) and ts else None
                out.append({"id": sid, "name": str(st.get("name") or "")[:160], "quantity": max(qty, 0), "at": at})
    return out


def read(s: Session, cfg: Config, bz, ch: Character, namespace: str) -> int:
    """Read and save one character's boss kill counts. Returns how many statistics changed. Only
    Battle.net-verified characters; does nothing when switched off or Blizzard doesn't answer."""
    if not on(cfg) or ch.verification != "ownership_verified" or ch.archived_at is not None:
        return 0
    ed = cfg.edition(ch.edition)
    path = bz.character_path(ed, ch) + PAGE
    st, body = bz.get(s, ch.region, path, namespace, cfg["blizzard"].get("cache_hours_profile", 6))
    if st != 200:
        return 0
    rows = parse(body)
    have = {r.stat_id: r for r in s.scalars(select(BlizzardKillCount).where(BlizzardKillCount.character_id == ch.id))}
    changed: list[tuple[int, datetime | None]] = []
    for r in rows:
        old = have.get(r["id"])
        if old is None:
            old = BlizzardKillCount(character_id=ch.id, stat_id=r["id"], member_id=ch.member_id, edition=ch.edition,
                                    quantity=0)
            s.add(old)
            before = None
        else:
            before = old.quantity
        if r["quantity"] > (before or 0):
            changed.append((r["id"], r["at"]))
        old.member_id, old.edition, old.name = ch.member_id, ch.edition, r["name"]
        old.quantity, old.last_kill_at, old.updated_at = r["quantity"], r["at"], _now()
    s.flush()
    first = not have
    _note_unknown(s, ch.edition, rows)
    _note_events(s, cfg, ch, changed)
    if changed:
        from questersboard.domain import progression
        # the first read brings in earlier kills quietly; later ones can send the usual message
        progression.touch(s, cfg, [ch.member_id], {"dungeon"}, why="blizzard", notify=not first)
    return len(changed)


def read_safely(s: Session, cfg: Config, bz, ch: Character, namespace: str | None) -> None:
    """read() for the refresh paths: a problem here never stops the refresh itself."""
    if not namespace or not on(cfg):
        return
    try:
        with s.begin_nested():
            read(s, cfg, bz, ch, namespace)
    except Exception:  # noqa: BLE001 - logged; the next refresh tries again
        log.warning("boss kill read failed for character %s", ch.id, exc_info=True)


def drop_for_character(s: Session, character_id: int) -> None:
    s.execute(delete(BlizzardKillCount).where(BlizzardKillCount.character_id == character_id))


def review_members(s: Session, ref: str) -> set[int]:
    """Members with a kill count for the statistic in a review item's ref ("edition:statistic")."""
    try:
        sid = int(ref.split(":", 1)[1])
    except (IndexError, ValueError):
        return set()
    return set(s.scalars(select(BlizzardKillCount.member_id).where(BlizzardKillCount.stat_id == sid)))


def erase_member(s: Session, member_id: int) -> None:
    s.execute(delete(BlizzardKillCount).where(BlizzardKillCount.member_id == member_id))
    s.execute(delete(BlizzardEventKill).where(BlizzardEventKill.member_id == member_id))


# --------------------------------------------------------------------------- statistic -> dungeon

def _raids(s: Session, edition: str) -> set[str]:
    from questersboard.domain.dungeons import _fold
    return {_fold(lbl) for lbl in s.scalars(select(ReferenceOption.label).where(
        ReferenceOption.edition == edition, ReferenceOption.kind == "location", ReferenceOption.parent_key == "raid"))}


def _decided(s: Session) -> dict[int, tuple[str, str]]:
    """Review list decisions: statistic -> (state, dungeon key)."""
    out = {}
    for r in s.scalars(select(ProgressionReview).where(ProgressionReview.kind == REVIEW_KIND)):
        try:
            sid = int(r.ref.split(":", 1)[1])
        except (IndexError, ValueError):
            continue
        out[sid] = (r.state, str((r.detail or {}).get("dungeon") or ""))
    return out


class Resolver:
    """Which dungeon key a boss statistic clears in one edition, or None (unknown, raid or dismissed)."""

    def __init__(self, s: Session, edition: str):
        from questersboard.domain import dungeons
        self.s, self.edition = s, edition
        self.names = dict(dungeons.catalog(s, edition))
        self.map = mapping()
        self.decided = _decided(s)
        self.raids = _raids(s, edition)

    def key(self, stat_id: int, name: str) -> str | None:
        from questersboard.domain import dungeons
        st, picked = self.decided.get(stat_id, ("", ""))
        if st == "approved" and picked in self.names:
            return picked
        if st == "dismissed":
            return None
        if stat_id in self.map:
            hit = dungeons.match(self.s, self.edition, self.map[stat_id])
            if hit:
                return hit[0]
        m = _BRACKET.search(name or "")
        if m:
            hit = dungeons.match(self.s, self.edition, m.group(1))
            if hit:
                return hit[0]
        return None

    def is_raid(self, name: str) -> bool:
        from questersboard.domain.dungeons import _fold
        m = _BRACKET.search(name or "")
        return bool(m) and _fold(m.group(1)) in self.raids


def _note_unknown(s: Session, edition: str, rows: list[dict]) -> None:
    from questersboard.domain import corrections
    res = Resolver(s, edition)
    for r in rows:
        if r["quantity"] <= 0 or res.is_raid(r["name"]):
            continue
        hit = res.key(r["id"], r["name"])
        if hit is not None:
            _close_matched(s, edition, r["id"], hit, res.decided)
            continue
        if r["id"] in res.decided:
            continue
        corrections.add_review(s, REVIEW_KIND, f"{edition}:{r['id']}", None, edition=edition, statistic=r["id"],
                               text=r["name"][:120], label=r["name"][:120],
                               why="Blizzard boss kill: which dungeon is it?")


def _close_matched(s: Session, edition: str, stat_id: int, key: str, decided: dict) -> None:
    """An open review item whose boss now matches the dungeon list (a newer list, or a mapping in
    catalog/boss_kills.toml) is closed as approved for that dungeon, so it leaves the review list."""
    if decided.get(stat_id, ("", ""))[0] != "open":
        return
    from questersboard.domain.timeutil import now
    item = s.scalar(select(ProgressionReview).where(ProgressionReview.kind == REVIEW_KIND,
                                                    ProgressionReview.ref == f"{edition}:{stat_id}",
                                                    ProgressionReview.state == "open"))
    if item is None:
        return
    item.detail = {**(item.detail or {}), "dungeon": key}
    item.state, item.decided_at, item.decided_by = "approved", now(), "dungeon list"
    decided[stat_id] = ("approved", key)
    s.flush()


def _note_events(s: Session, cfg: Config, ch: Character, changed: list[tuple[int, datetime | None]]) -> None:
    """A kill dated inside an event the member was part of (signed up and confirmed, or marked attended)."""
    if not changed:
        return
    grace = timedelta(minutes=int(cfg["progression"].get("blizzard_event_grace_minutes", 30)))
    res = Resolver(s, ch.edition)
    names = {r.stat_id: r.name for r in s.scalars(select(BlizzardKillCount).where(BlizzardKillCount.character_id == ch.id))}
    mine = set(s.scalars(select(Attendance.event_id).where(Attendance.member_id == ch.member_id,
                                                          Attendance.status == "attended")))
    mine |= set(s.scalars(select(Signup.event_id).where(Signup.member_id == ch.member_id, Signup.state == "confirmed")))
    if not mine:
        return
    for sid, at in changed:
        if at is None:
            continue
        key = res.key(sid, names.get(sid, ""))
        if key is None:
            continue
        ev = s.scalar(select(Event).where(Event.id.in_(mine), Event.edition == ch.edition,
                                          Event.actual_start.is_not(None), Event.actual_start - grace <= at,
                                          (Event.actual_end.is_(None)) | (Event.actual_end + grace >= at))
                      .order_by(Event.actual_start.desc()).limit(1))
        if ev is None or s.get(BlizzardEventKill, (ev.id, ch.member_id, key)) is not None:
            continue
        s.add(BlizzardEventKill(event_id=ev.id, member_id=ch.member_id, dungeon_key=key, character_id=ch.id))
    s.flush()


# --------------------------------------------------------------------------- counting

def per_character(s: Session, member_id: int) -> dict[tuple[str, int, str], tuple[int, datetime | None]]:
    """(edition, character, dungeon key) -> (clears, latest kill) from the member's Battle.net-verified
    characters. Several bosses of one dungeon on one character: the highest count."""
    rows = s.execute(select(BlizzardKillCount, Character.verification, Character.archived_at)
                     .join(Character, Character.id == BlizzardKillCount.character_id)
                     .where(BlizzardKillCount.member_id == member_id, Character.member_id == member_id)).all()
    per: dict[tuple[str, int, str], tuple[int, datetime | None]] = {}
    resolvers: dict[str, Resolver] = {}
    for r, ver, archived in rows:
        if ver != "ownership_verified" or archived is not None or r.quantity <= 0:
            continue
        res = resolvers.get(r.edition) or resolvers.setdefault(r.edition, Resolver(s, r.edition))
        key = res.key(r.stat_id, r.name)
        if key is None:
            continue
        k = (r.edition, r.character_id, key)
        n, at = per.get(k, (0, None))
        per[k] = (max(n, r.quantity), max((x for x in (at, r.last_kill_at) if x), default=None))
    return per


def clears(s: Session, member_id: int) -> dict[str, dict[str, tuple[int, datetime | None]]]:
    """edition -> dungeon key -> (clears, latest kill); characters add up."""
    out: dict[str, dict[str, tuple[int, datetime | None]]] = {}
    for (ed, _cid, key), (n, at) in per_character(s, member_id).items():
        cur = out.setdefault(ed, {}).get(key, (0, None))
        out[ed][key] = (cur[0] + n, max((x for x in (cur[1], at) if x), default=None))
    return out


def event_characters(s: Session, member_id: int, event_ids) -> dict[tuple[int, str], int | None]:
    """(event, dungeon key) -> the character Blizzard saw kill it at that event, for the member."""
    ids = list(event_ids)
    if not ids:
        return {}
    return {(e, k): c for e, k, c in s.execute(
        select(BlizzardEventKill.event_id, BlizzardEventKill.dungeon_key, BlizzardEventKill.character_id)
        .where(BlizzardEventKill.member_id == member_id, BlizzardEventKill.event_id.in_(ids)))}


def event_kills(s: Session, member_id: int) -> set[tuple[int, str]]:
    return set(s.execute(select(BlizzardEventKill.event_id, BlizzardEventKill.dungeon_key)
                         .where(BlizzardEventKill.member_id == member_id)).all())


def seen_at_event(s: Session, event_id: int) -> set[str]:
    """Dungeons Blizzard saw killed during an event by anyone who was part of it."""
    return set(s.scalars(select(BlizzardEventKill.dungeon_key).where(BlizzardEventKill.event_id == event_id)))


def _now() -> datetime:
    from questersboard.domain.timeutil import now
    return now()
