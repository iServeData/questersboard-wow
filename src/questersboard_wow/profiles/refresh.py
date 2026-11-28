"""/character refresh: a member asks in Discord for one of their characters to be refreshed from Blizzard.

The bot holds no Blizzard credentials, so it queues a "web." job; the web service runs it (web_jobs.py) as
the owner's own Refresh from Blizzard. The bot's half of the command is bot.py.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain import outbox
from questersboard.domain.actor import Actor
from questersboard.domain.commands import _md, member_url
from questersboard.domain.errors import Invalid, NotFound
from questersboard.domain.permissions import require_member
from questersboard.domain.roster import ensure_member
from questersboard.domain.timeutil import now
from questersboard.models import Character
from questersboard_wow.models import CharacterProfile
from questersboard.sorting import alpha

from . import domain as profiles

REFRESH_JOB = "web.blizzard_refresh"           # run by the web service (web_jobs.py)


def refresh_choices(s: Session, cfg: Config, actor: Actor) -> list[tuple[int, str]]:
    """The member's characters that have Blizzard details to refresh, A to Z."""
    require_member(cfg, actor)
    actor = ensure_member(s, actor)
    rows = s.execute(select(Character).join(CharacterProfile, CharacterProfile.character_id == Character.id)
                     .where(Character.member_id == actor.member_id, Character.archived_at.is_(None))).scalars()
    out = []
    for c in rows:
        ed = cfg.edition(c.edition)
        if ed.capability("character") == "unsupported":
            continue
        out.append((c.id, f"{c.name} \u00b7 {ed.name}"))
    return alpha(out, lambda x: x[1])[:25]


def refresh_request(s: Session, cfg: Config, actor: Actor, character_id: int) -> tuple[str, str, datetime]:
    """Ask the worker to refresh one of the member's characters. Returns (state, name, fetched_at before):
    "queued", or "recent" when it was refreshed within [commands] refresh_again_minutes."""
    require_member(cfg, actor)
    if not cfg["blizzard"].get("enabled"):
        raise Invalid("Refresh from Blizzard is turned off here.")
    actor = ensure_member(s, actor)
    ch = s.get(Character, character_id)
    prof = s.get(CharacterProfile, character_id)
    if ch is None or ch.member_id != actor.member_id or ch.archived_at is not None or prof is None:
        raise NotFound("That isn't one of your characters with Blizzard details. Bring them in on My characters first.")
    again = timedelta(minutes=cfg["commands"]["refresh_again_minutes"])
    if again and prof.fetched_at and now() - prof.fetched_at < again:
        return "recent", ch.name, prof.fetched_at
    outbox.enqueue(s, REFRESH_JOB, str(ch.id), {"character_id": ch.id, "member_id": actor.member_id})
    return "queued", ch.name, prof.fetched_at


def refresh_state(s: Session, character_id: int, before: datetime | None) -> str:
    """"done" once the details are newer than before; "failed" if the job gave up; else "waiting"."""
    prof = s.get(CharacterProfile, character_id)
    if prof is not None and prof.fetched_at and (before is None or prof.fetched_at > before):
        return "done"
    from questersboard.models import Outbox
    job = s.scalars(select(Outbox).where(Outbox.kind == REFRESH_JOB, Outbox.key == str(character_id))
                    .order_by(Outbox.id.desc()).limit(1)).first()
    if job is not None and job.dead_at is not None:
        return "failed"
    return "waiting"


def refresh_done_text(s: Session, cfg: Config, character_id: int) -> str:
    ch = s.get(Character, character_id)
    lvl = f": level {ch.level}" if ch is not None and ch.level else ""
    return (f"Refreshed **{_md(ch.name if ch else 'your character')}** from Blizzard{lvl}. Your sharing choices "
            f"haven't changed. <{member_url(cfg, 'characters', str(character_id), 'view')}>")


def run_refresh(s: Session, cfg: Config, bz, character_id: int, member_id: int) -> str:
    """The web service's half of /character refresh: the owner's own Refresh from Blizzard, run as the system
    actor scoped to the owner. "refreshed", or "skipped" when the character changed hands or went."""
    prof = s.get(CharacterProfile, character_id)
    ch = s.get(Character, character_id)
    if prof is None or ch is None or ch.archived_at is not None or prof.member_id != member_id:
        return "skipped"
    with profiles._fresh(bz):
        profiles.operator_refresh(s, cfg, bz, character_id)
    return "refreshed"
