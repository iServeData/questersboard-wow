"""Add-on version card: one Discord card per new Adventure Chronicler version ([addon_page.announce]).

Once a day, at or after [addon_page.announce] time in its timezone, the worker compares [addon_page] version
(the source of truth; nothing is fetched from anywhere) with the versions already in addon_announcements.
A newer version gets a row and one card in channel_id; the same or a lower version does nothing. The unique
version and the job key per version stop repeats, even with two workers. The card lists the changes since
the last version posted, read from the add-on's changelog_file as plain text (nothing in it can format, link
or ping). Nothing here reads or writes member data.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from datetime import time as dtime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain import outbox
from questersboard.domain.timeutil import as_local, now

from .config import ADDON_VERSION

log = logging.getLogger(__name__)

POST_JOB = "addon.post"
COLOR = 0xE0B25A                     # the Blizzard news cards' gold, so the channel's cards match
IS_COMPONENTS_V2 = 1 << 15
CHANGELOG_MAX = 262144
STATUS_LABEL = {"prototype": "Prototype", "released": "Released"}


def vkey(v: str | None) -> tuple[int, int, int] | None:
    """(major, minor, patch) for an X.Y.Z version, so 0.3.10 sorts after 0.3.9; None for anything else."""
    v = (v or "").strip()
    if not ADDON_VERSION.fullmatch(v):
        return None
    a, b, c = (int(x) for x in v.split("."))
    return a, b, c


def page_url(cfg: Config) -> str:
    return cfg["community"]["public_base_url"].rstrip("/") + cfg["web"]["member_path"].rstrip("/") + "/addon"


def download_url(cfg: Config, version: str) -> str:
    """[addon_page] download_url when it is the file for this version (a card queued for an older version
    never links to a newer file); "" otherwise."""
    ap = cfg["addon_page"]
    return ap["download_url"] if ap["download_url"] and ap["version"].strip() == version else ""


def due(cfg: Config, t: datetime | None = None) -> str:
    """The local date (ISO) whose daily check is due at t, or "" before today's check time."""
    an = cfg["addon_page"]["announce"]
    d = as_local(t or now(), an["timezone"])
    hh, mm = (int(x) for x in an["time"].split(":"))
    return d.date().isoformat() if d.time() >= dtime(hh, mm) else ""


def last_version(s: Session) -> str | None:
    """The highest version already posted or recorded here."""
    rows = [r[0] for r in s.execute(text("SELECT version FROM addon_announcements")).all()]
    keyed = [(vkey(v), v) for v in rows if vkey(v)]
    return max(keyed)[1] if keyed else None


def check(s: Session, cfg: Config) -> int | None:
    """The daily check: queue a card for [addon_page] version if it is newer than every version here.
    Returns the new row's id, or None (off, same or lower version, or recorded without a card)."""
    ap = cfg["addon_page"]
    an = ap["announce"]
    if not (an["enabled"] and an["channel_id"] and ap["enabled"]):
        return None
    v = ap["version"].strip()
    if vkey(v) is None:
        return None
    last = last_version(s)
    if last is not None and vkey(v) <= vkey(last):
        return None
    state = "pending" if (last is not None or an["first_post"]) else "recorded"
    rid = s.execute(text(
        "INSERT INTO addon_announcements (version, since_version, state) VALUES (:v, :sv, :st) "
        "ON CONFLICT (version) DO NOTHING RETURNING id"), {"v": v, "sv": last, "st": state}).scalar()
    if rid is None or state != "pending":
        return None
    outbox.enqueue(s, POST_JOB, v, {"id": rid})
    return rid


def get(s: Session, rid: int) -> dict | None:
    r = s.execute(text("SELECT * FROM addon_announcements WHERE id = :i"), {"i": rid}).mappings().first()
    return dict(r) if r else None


def read_changelog(path: str) -> list[dict] | None:
    """Releases from the add-on's changelog.toml, newest first; None when there is no usable file."""
    if not path:
        return None
    from . import changelog as cl
    try:
        f = Path(path)
        if f.stat().st_size > CHANGELOG_MAX:
            return None
        return cl.parse_addon(f.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:        # tomllib.TOMLDecodeError is a ValueError
        log.warning("addon_page changelog_file not used for the version card: %s", e)
        return None


def _md(v: str) -> str:
    """Plain text with Discord formatting characters escaped, so the file can't format, link or ping."""
    t = re.sub(r"([\\*_~`|>\[\]()#<@])", r"\\\1", " ".join(str(v).split()))
    t = t.replace("://", "\\://")                     # no automatic links either
    return "\\" + t if t[:1] in ("-", "+") else t


def message(cfg: Config, version: str, since: str | None, releases: list[dict] | None) -> dict:
    """The Discord card, laid out like the Blizzard news cards: small heading line, heading, what changed,
    the page's notice and download size, footer, and Download and Add-on page buttons."""
    ap = cfg["addon_page"]
    an = ap["announce"]
    name = ap["name"].strip()
    url = page_url(cfg)
    vk, sk = vkey(version), vkey(since)
    shown = [r for r in (releases or []) if vkey(r["version"]) and vkey(r["version"]) <= vk
             and (vkey(r["version"]) > sk if sk else r["version"] == version)]
    cur = next((r for r in (releases or []) if r["version"] == version), None)
    small = f"{_md(name)} add-on" + (f" · {STATUS_LABEL.get(cur['status'], '')}" if cur else "")
    head = f"-# {small}\n## [{_md(name)} {version} is available]({url})"
    body = [f"**New since {since}**, the last version posted here" if since
            else f"**What's new in {version}**"]
    if shown:
        left = an["max_lines"]
        hidden = 0
        for r in shown:
            if left <= 0:
                hidden += len(r["changes"])
                continue
            body.append(f"\n**{r['version']}**")
            for c in r["changes"]:
                if left > 0:
                    body.append(f"- {c['kind_label']}: {_md(c['text'])[:300]}")
                    left -= 1
                else:
                    hidden += 1
        if hidden:
            body.append(f"and {hidden} more on the add-on page")
    else:
        body.append("See the add-on page for what changed.")
    body.append("")
    if ap["notice"].strip():
        body.append(_md(ap["notice"]))
    size = ap["download_size"].strip()
    steps = "the checksum and install steps" if ap["sha256"] else "the install steps"
    body.append(f"**Download** · {_md(size)}. The add-on page has {steps}." if size
                else f"**Download** from the add-on page, which has {steps}.")
    text_body = "\n".join(body)
    if len(text_body) > 3500:
        text_body = text_body[:3400].rsplit("\n", 1)[0] + "\nMore on the add-on page."
    buttons = [{"type": 2, "style": 5, "label": "Add-on page", "url": url}]
    dl = download_url(cfg, version)
    if dl:      # the file itself, so members needn't open the site first (the page keeps the checksum and steps)
        buttons.insert(0, {"type": 2, "style": 5, "label": f"Download {version}", "url": dl})
    foot = f"-# QuestersBoard · posted once per version · checked daily at {an['time']} {an['timezone']}"
    parts = [{"type": 10, "content": head},
             {"type": 14, "divider": True, "spacing": 1},
             {"type": 10, "content": text_body},
             {"type": 14, "divider": True, "spacing": 1},
             {"type": 10, "content": foot},
             {"type": 1, "components": buttons}]
    return {"flags": IS_COMPONENTS_V2, "components": [{"type": 17, "accent_color": COLOR, "components": parts}]}


def preview(s: Session | None, cfg: Config) -> str:
    """What the next card would say, as plain text, for the admin dry run."""
    ap = cfg["addon_page"]
    v = ap["version"].strip()
    if vkey(v) is None:
        return f"[addon_page] version {v!r} isn't X.Y.Z, so nothing would be posted."
    last = last_version(s) if s is not None else None
    if last is not None and vkey(v) <= vkey(last):
        note = f"nothing would be posted: {v} isn't newer than {last}, the last version posted here."
    elif last is None and not ap["announce"]["first_post"]:
        note = f"first_post = false: {v} would only be recorded, without a card."
    else:
        note = f"{v} would be posted at the next daily check."
    card = message(cfg, v, last, read_changelog(ap["changelog_file"]))
    lines = [p["content"] for p in card["components"][0]["components"] if p["type"] == 10]
    dl = download_url(cfg, v)
    return (note + "\n\n" + "\n\n".join(lines) + (f"\n\n[Download {v}] {dl}" if dl else "")
            + f"\n\n[Add-on page] {page_url(cfg)}")
