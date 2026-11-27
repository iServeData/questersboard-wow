"""Blizzard news: Blizzard's WoW news, the weekly maintenance window and realm status ([blizzard_news]).

Three sources, all Blizzard's own:
* Blizzard News: the list news.blizzard.com shows for one game (an undocumented JSON address; config
  news_url). Each item keeps only Blizzard's headline, summary, picture and link to the full article.
* Weekly maintenance: the usual window from Blizzard's maintenance schedule page, kept in config (the page
  isn't a feed). Reminders go out the day before and shortly before it starts.
* Realm status: the Game Data API's connected-realm status, posted only when it changes. Off by default:
  WoW: Forever has no realms in the API, so whether it reports status there is unverified.

Each item is a blizzard_news row, listed on the public page and feeds and posted once to the channel (the
unique source + ext_id stops repeats). The web service runs the checks (news/watch.py); the worker
posts the cards (job "news.post"). Nothing here reads or writes member data.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime, time, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain import outbox
from questersboard.domain.timeutil import as_local, now, zone

from .config import WEEKDAYS

POST_JOB = "news.post"
KIND_LABEL = {"hotfix": "Hotfixes", "article": "Announcement", "maintenance": "Maintenance",
              "realm_down": "Realm status", "realm_up": "Realm status"}
# Page filters: key -> (label, kinds)
FILTERS = {"all": ("All", ()), "hotfix": ("Hotfixes", ("hotfix",)), "article": ("Announcements", ("article",)),
           "maintenance": ("Maintenance", ("maintenance",)), "realm": ("Realm status", ("realm_down", "realm_up"))}
BANNER = {"hotfix": "news_hotfix", "article": "news_article", "maintenance": "news_maintenance",
          "realm_down": "news_realm_down", "realm_up": "news_realm_up"}
COLOR = {"hotfix": 0xE0B25A, "article": 0xE0B25A, "maintenance": 0xE6C463, "realm_down": 0xE07A6F,
         "realm_up": 0x6FD39A}
SOURCE_LINE = {"news": "Blizzard News", "maintenance": "Blizzard's weekly maintenance schedule",
               "realm": "Blizzard realm status"}
TAG = re.compile(r"<[^>]+>")


def on(cfg: Config) -> bool:
    return bool(cfg["blizzard_news"]["enabled"])


def page_path(cfg: Config) -> str:
    return cfg["web"]["member_path"].rstrip("/") + "/news"


def page_url(cfg: Config) -> str:
    return cfg["community"]["public_base_url"].rstrip("/") + page_path(cfg)


def clean(v, limit: int) -> str:
    """Plain text from Blizzard's field: tags dropped, entities decoded, spaces squeezed."""
    s = html.unescape(TAG.sub(" ", str(v or "")))
    return re.sub(r"\s+", " ", s).strip()[:limit]


def _host_ok(url: str, hosts) -> bool:
    try:
        sp = urlsplit(url)
    except ValueError:
        return False
    return sp.scheme == "https" and (sp.hostname or "") in set(hosts)


def _when(v) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# ---------------------------------------------------------------------------------------------- news
def parse_news(cfg: Config, body) -> list[dict]:
    """Blizzard News JSON -> items, newest first. Items without a title, id, date or Blizzard link are left
    out; a picture from another host is dropped (the item stays)."""
    bn = cfg["blizzard_news"]
    rows = (((body or {}).get("feed") or {}).get("contentItems")) if isinstance(body, dict) else None
    out = []
    for it in rows or []:
        p = (it or {}).get("properties") or {}
        nid = str(p.get("newsId") or it.get("contentId") or "").strip()
        title = clean(p.get("title"), 300)
        url = str(p.get("newsUrl") or "").strip()
        when = _when(p.get("lastUpdated"))
        if not (nid and re.match(r"^[A-Za-z0-9_-]{1,80}$", nid) and title and when
                and _host_ok(url, bn["article_hosts"]) and len(url) <= 500):
            continue
        img = str(((p.get("staticAsset") or {}).get("imageUrl")) or "").strip()
        if img.startswith("//"):
            img = "https:" + img
        if not _host_ok(img, bn["image_hosts"]) or len(img) > 500:
            img = ""
        hot = any(w.casefold() in title.casefold() for w in bn["hotfix_words"])
        out.append({"ext_id": nid, "kind": "hotfix" if hot else "article", "title": title,
                    "summary": clean(p.get("summary"), 2000), "url": url, "image_url": img, "published_at": when})
    out.sort(key=lambda x: x["published_at"], reverse=True)
    return out


def record_news(s: Session, cfg: Config, items: list[dict]) -> list[int]:
    """Store items not seen before; returns the new rows' ids that should be posted. The very first read
    posts only first_run_posts of the newest (the rest are listed, not posted), so turning this on doesn't
    fill the channel with old news."""
    first = s.execute(text("SELECT NOT EXISTS (SELECT 1 FROM blizzard_news WHERE source = 'news')")).scalar()
    keep = cfg["blizzard_news"]["first_run_posts"]
    new = []
    for i, it in enumerate(items):
        state = "skipped" if first and i >= keep else "pending"
        nid = s.execute(text("""
            INSERT INTO blizzard_news (source, ext_id, kind, title, summary, url, image_url, published_at, post_state)
            VALUES ('news', :e, :k, :t, :su, :u, :img, :p, :st)
            ON CONFLICT (source, ext_id) DO NOTHING RETURNING id"""),
            {"e": it["ext_id"], "k": it["kind"], "t": it["title"], "su": it["summary"], "u": it["url"],
             "img": it["image_url"], "p": it["published_at"], "st": state}).scalar()
        if nid is not None and state == "pending":
            new.append(nid)
    return new


def enqueue_post(s: Session, cfg: Config, news_id: int, stage: str = "", after: int = 0) -> None:
    """Queue the card. Without a channel the item is page-only and marked skipped."""
    if not cfg["blizzard_news"]["channel_id"]:
        s.execute(text("UPDATE blizzard_news SET post_state = 'skipped' WHERE id = :i AND post_state = 'pending'"),
                  {"i": news_id})
        return
    outbox.enqueue(s, POST_JOB, f"{news_id}:{stage or 'item'}", {"news_id": news_id, "stage": stage},
                   run_after=now() + timedelta(seconds=after))


# --------------------------------------------------------------------------------------- maintenance
def _window_at(m: dict, day: date) -> tuple[datetime, datetime]:
    hh, mm = (int(x) for x in m["start"].split(":"))
    a = datetime.combine(day, time(hh, mm), tzinfo=zone(m["timezone"]))
    return a.astimezone(UTC), (a + timedelta(minutes=m["minutes"])).astimezone(UTC)


def next_window(cfg: Config, t: datetime | None = None,
                blz: tuple[datetime, datetime] | None = None) -> tuple[datetime, datetime] | None:
    """The next (or current) window: start and end, in UTC. None when maintenance is off.

    `blz` is the window Blizzard's schedule page lists (blizzard_window). It wins over the usual weekly time
    when it hasn't ended and falls in the same week or earlier, so a moved or longer window is followed."""
    m = cfg["blizzard_news"]["maintenance"]
    if not m["enabled"]:
        return None
    t = t or now()
    usual = None
    local = as_local(t, m["timezone"]).date()
    want = WEEKDAYS.index(m["weekday"])
    first = local - timedelta(days=(local.weekday() - want) % 7)      # this week's day (today or before)
    for k in range(60):
        d = first + timedelta(days=7 * k)
        if d.isoformat() in m["skip_dates"]:
            continue
        a, b = _window_at(m, d)
        if b > t:
            usual = (a, b)
            break
    if blz and blz[1] > t and (usual is None or blz[0] < usual[0] + timedelta(days=4)):
        return blz
    return usual


def due_reminders(cfg: Config, t: datetime | None = None,
                  blz: tuple[datetime, datetime] | None = None) -> list[tuple[str, datetime, datetime]]:
    """Reminders due now for the next window: ("day_before" | "soon", start, end). Only the latest stage
    that applies (a late start doesn't post both); nothing once the window has started."""
    m = cfg["blizzard_news"]["maintenance"]
    t = t or now()
    w = next_window(cfg, t, blz)
    if w is None or t >= w[0]:
        return []
    a, b = w
    if m["remind_minutes_before"] and t >= a - timedelta(minutes=m["remind_minutes_before"]):
        return [("soon", a, b)]
    if m["remind_day_before_at"]:
        hh, mm = (int(x) for x in m["remind_day_before_at"].split(":"))
        day = as_local(a, m["timezone"]).date() - timedelta(days=1)
        at = datetime.combine(day, time(hh, mm), tzinfo=zone(m["timezone"])).astimezone(UTC)
        if t >= at:
            return [("day_before", a, b)]
    return []


def window_text(cfg: Config, a: datetime, b: datetime, tz: str | None = None) -> str:
    """'Tue 1 Dec, 07:00–08:00 PST (15:00–16:00 UTC)'."""
    tz = tz or cfg["blizzard_news"]["timezone"]
    la, lb = as_local(a, tz), as_local(b, tz)
    ua, ub = a.astimezone(UTC), b.astimezone(UTC)
    return (f"{la.strftime('%a %-d %b')}, {la.strftime('%H:%M')}\u2013{lb.strftime('%H:%M')} {la.tzname() or ''} "
            f"({ua.strftime('%H:%M')}\u2013{ub.strftime('%H:%M')} UTC)")


def at_text(cfg: Config, t: datetime) -> str:
    """'Mon 23 Nov, 18:06 PST (02:06 UTC)'."""
    d = as_local(t, cfg["blizzard_news"]["timezone"])
    return f"{d.strftime('%a %-d %b, %H:%M')} {d.tzname() or ''} ({t.astimezone(UTC).strftime('%H:%M')} UTC)"


def hm_text(cfg: Config, t: datetime) -> str:
    """'07:02 PST (15:02 UTC)'."""
    d = as_local(t, cfg["blizzard_news"]["timezone"])
    return f"{d.strftime('%H:%M')} {d.tzname() or ''} ({t.astimezone(UTC).strftime('%H:%M')} UTC)"


def _mark_once(s: Session, key: str, value: dict | None = None) -> bool:
    import json
    return s.execute(text("""INSERT INTO blizzard_status (key, value) VALUES (:k, CAST(:v AS jsonb))
                             ON CONFLICT (key) DO NOTHING RETURNING key"""),
                     {"k": key, "v": json.dumps(value or {})}).scalar() is not None


def maintenance_item(s: Session, cfg: Config, a: datetime, b: datetime, t: datetime) -> int:
    """The page item for one maintenance window (one per window; each reminder is its own card)."""
    m = cfg["blizzard_news"]["maintenance"]
    day = as_local(a, m["timezone"]).date().isoformat()
    title = f"Weekly maintenance: {as_local(a, m['timezone']).strftime('%a %-d %b')}"
    nid = s.execute(text("""
        INSERT INTO blizzard_news (source, ext_id, kind, title, summary, url, region, published_at,
                                   starts_at, ends_at, post_state)
        VALUES ('maintenance', :e, 'maintenance', :t, :su, :u, :r, :p, :a, :b, 'pending')
        ON CONFLICT (source, ext_id) DO UPDATE SET starts_at = EXCLUDED.starts_at, ends_at = EXCLUDED.ends_at,
                                                   title = EXCLUDED.title, summary = EXCLUDED.summary
        RETURNING id"""),
        {"e": f"{m['region']}:{day}", "t": title,
         "su": f"{m['label']} · {cfg['blizzard_news']['product_label']} · {window_text(cfg, a, b)}. "
               "Game unavailable during this time.",
         "u": m["schedule_url"], "r": m["region"], "p": t, "a": a, "b": b}).scalar()
    return nid


def run_maintenance(s: Session, cfg: Config, t: datetime | None = None) -> list[int]:
    """Post the reminder that's due, once. The window gets one page item; each reminder is its own card."""
    m = cfg["blizzard_news"]["maintenance"]
    t = t or now()
    out = []
    for stage, a, b in due_reminders(cfg, t, blizzard_window(s, cfg)):
        day = as_local(a, m["timezone"]).date().isoformat()
        if not _mark_once(s, f"maint:{m['region']}:{day}:{stage}", {"at": t.isoformat()}):
            continue
        if stage == "soon":
            _mark_once(s, f"maint:{m['region']}:{day}:day_before", {"skipped": True})
        nid = maintenance_item(s, cfg, a, b, t)
        enqueue_post(s, cfg, nid, stage)
        out.append(nid)
    return out


def newest_id(s: Session, kind: str = "") -> int | None:
    """The newest Blizzard News item, or the newest of one kind ("hotfix", "article")."""
    return s.execute(text("SELECT id FROM blizzard_news WHERE source = 'news' AND (:k = '' OR kind = :k) "
                          "ORDER BY published_at DESC, id DESC LIMIT 1"), {"k": kind}).scalar()


def post_again(s: Session, cfg: Config, maintenance: bool = False, kind: str = "") -> dict | None:
    """Queue one card again on request (questersboard-admin news-test-post): the newest Blizzard News item,
    or the reminder card for the next maintenance window. Real reminders still post at their times."""
    if maintenance:
        win = next_window(cfg, None, blizzard_window(s, cfg))
        if win is None:
            return None
        nid, stage = maintenance_item(s, cfg, win[0], win[1], now()), "day_before"
    else:
        nid = newest_id(s, kind)
        if nid is None:
            return None
        s.execute(text("UPDATE blizzard_news SET post_state = 'pending' WHERE id = :i"), {"i": nid})
        stage = ""
    outbox.enqueue(s, POST_JOB, f"{nid}:test:{now().timestamp():.0f}", {"news_id": nid, "stage": stage})
    return get(s, nid)


# --------------------------------------------------------------------------------------- Blizzard's schedule
class _Tables(HTMLParser):
    """The tab names and table rows (cell text) in the schedule article's body."""

    def __init__(self):
        super().__init__()
        self.tabs: list[str] = []
        self.tables: list[list[list[str]]] = []
        self._menu = self._li = self._cell = False
        self._buf = ""

    def handle_starttag(self, tag, attrs):
        cls = dict(attrs).get("class") or ""
        if tag == "ul" and "c-tabs-menu" in cls:
            self._menu = True
        elif tag == "li" and self._menu:
            self._li, self._buf = True, ""
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in ("td", "th") and self.tables and self.tables[-1]:
            self._cell, self._buf = True, ""

    def handle_endtag(self, tag):
        if tag == "ul" and self._menu:
            self._menu = False
        elif tag == "li" and self._li:
            self.tabs.append(" ".join(self._buf.split()))
            self._li = False
        elif tag in ("td", "th") and self._cell:
            self.tables[-1][-1].append(" ".join(self._buf.split()))
            self._cell = False

    def handle_data(self, data):
        if self._li or self._cell:
            self._buf += data


def _sched_time(text_: str, tz: str) -> datetime | None:
    """'11/24/2026, 7:00AM' (Americas) or '25/11/2026, 03:00' (Europe), in the schedule's time zone."""
    v = text_.strip().upper().replace(" ", "")
    for fmt in ("%m/%d/%Y,%I:%M%p", "%d/%m/%Y,%H:%M"):
        try:
            d = datetime.strptime(v, fmt)
        except ValueError:
            continue
        return d.replace(tzinfo=zone(tz)).astimezone(UTC)
    return None


def parse_schedule(cfg: Config, data) -> tuple[datetime, datetime] | None:
    """This game's window from Blizzard's maintenance article (its JSON `body`). None when it isn't listed
    or doesn't read as a sensible window, so the usual weekly time is used."""
    m = cfg["blizzard_news"]["maintenance"]
    body = data.get("body") if isinstance(data, dict) else None
    if not isinstance(body, str):
        return None
    p = _Tables()
    p.feed(body)
    want = m["schedule_tab"].casefold()
    idx = next((i for i, n in enumerate(p.tabs) if n.casefold() == want), None)
    if idx is None:
        idx = 0 if len(p.tables) == 1 else None
    if idx is None or idx >= len(p.tables):
        return None
    game = m["schedule_game"].casefold()
    for row in p.tables[idx]:
        names = [c.casefold() for c in row]
        if game in names:
            i = names.index(game)
            if len(row) < i + 3:
                return None
            a, b = _sched_time(row[i + 1], m["timezone"]), _sched_time(row[i + 2], m["timezone"])
            if a and b and timedelta(minutes=10) <= b - a <= timedelta(hours=24):
                return a, b
            return None
    return None


def _sched_key(cfg: Config) -> str:
    return f"maint_schedule:{cfg['blizzard_news']['maintenance']['region']}"


def blizzard_window(s: Session, cfg: Config) -> tuple[datetime, datetime] | None:
    """The window Blizzard's schedule page listed when it was last read, or None."""
    m = cfg["blizzard_news"]["maintenance"]
    if not m["read_schedule"]:
        return None
    v = s.execute(text("SELECT value FROM blizzard_status WHERE key = :k"), {"k": _sched_key(cfg)}).scalar()
    if not v or not v.get("start"):
        return None
    return datetime.fromisoformat(v["start"]), datetime.fromisoformat(v["end"])


def record_schedule(s: Session, cfg: Config, win: tuple[datetime, datetime] | None,
                    t: datetime | None = None) -> int | None:
    """Remember what Blizzard's page lists. When the times change after a reminder for that window has
    posted (and before it ends), the page item is updated and a 'new times' card is queued: its id."""
    import json
    m = cfg["blizzard_news"]["maintenance"]
    t = t or now()
    old = blizzard_window(s, cfg)
    s.execute(text("""INSERT INTO blizzard_status (key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now())
                      ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"""),
              {"k": _sched_key(cfg), "v": json.dumps({"start": win[0].isoformat() if win else "",
                                                     "end": win[1].isoformat() if win else "",
                                                     "checked": t.isoformat()})})
    if not win or not old or win == old or win[1] <= t:
        return None
    day = as_local(win[0], m["timezone"]).date().isoformat()
    oday = as_local(old[0], m["timezone"]).date().isoformat()
    posted = s.execute(text("""SELECT count(*) FROM blizzard_status WHERE key IN (:a, :b, :c, :d)
                               AND NOT (value ? 'skipped')"""),
                       {"a": f"maint:{m['region']}:{day}:day_before", "b": f"maint:{m['region']}:{day}:soon",
                        "c": f"maint:{m['region']}:{oday}:day_before", "d": f"maint:{m['region']}:{oday}:soon"}).scalar()
    if not posted:
        return None
    if oday != day:                            # moved to another day: this card stands in for its day-before one
        _mark_once(s, f"maint:{m['region']}:{day}:day_before", {"moved_from": oday})
    nid = maintenance_item(s, cfg, win[0], win[1], t)
    outbox.enqueue(s, POST_JOB, f"{nid}:changed:{win[0].timestamp():.0f}:{win[1].timestamp():.0f}",
                   {"news_id": nid, "stage": "changed"})
    return nid


# --------------------------------------------------------------------------------------- realm status
def realm_state(s: Session, cfg: Config) -> dict | None:
    """The last realm status seen: {"status": "up" | "down", "since": iso, "checked": iso}, or None."""
    rs = cfg["blizzard_news"]["realm_status"]
    return s.execute(text("SELECT value FROM blizzard_status WHERE key = :k"),
                     {"k": f"realm:{rs['edition']}:{rs['region']}"}).scalar()


def apply_realm_status(s: Session, cfg: Config, statuses: dict, t: datetime | None = None) -> int | None:
    """statuses: connected realm id -> "UP" / "DOWN" from Blizzard. Down when any watched realm is down.
    The first reading is only remembered; a change makes a page item and a card. Returns its id."""
    import json
    rs = cfg["blizzard_news"]["realm_status"]
    t = t or now()
    if not statuses:
        return None
    cur = "down" if any(str(v).upper() != "UP" for v in statuses.values()) else "up"
    key = f"realm:{rs['edition']}:{rs['region']}"
    prev = realm_state(s, cfg)
    if prev and prev.get("status") == cur:
        s.execute(text("UPDATE blizzard_status SET value = value || CAST(:v AS jsonb), updated_at = now() "
                       "WHERE key = :k"), {"k": key, "v": json.dumps({"checked": t.isoformat()})})
        return None
    s.execute(text("""INSERT INTO blizzard_status (key, value, updated_at) VALUES (:k, CAST(:v AS jsonb), now())
                      ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"""),
              {"k": key, "v": json.dumps({"status": cur, "since": t.isoformat(), "checked": t.isoformat()})})
    if prev is None:
        return None
    label, product = rs["label"], cfg["blizzard_news"]["product_label"]
    details: dict = {}
    if cur == "down":
        title = f"{label} realms down"
        summary = f"Blizzard shows the {label} {product} realms as down since {hm_text(cfg, t)}."
        w = next_window(cfg, t, blizzard_window(s, cfg))
        if w and w[0] - timedelta(minutes=15) <= t < w[1]:
            summary += f" Scheduled maintenance runs until {hm_text(cfg, w[1])}."
    else:
        title = f"{label} realms back online"
        since = _when(prev.get("since"))
        mins = max(1, round((t - since).total_seconds() / 60)) if since else None
        details["minutes_down"] = mins
        summary = (f"{label} {product} realms came back up at {hm_text(cfg, t)}"
                   + (f", after {mins} minute{'s' if mins != 1 else ''} down." if mins else "."))
    nid = s.execute(text("""
        INSERT INTO blizzard_news (source, ext_id, kind, title, summary, region, published_at, details, post_state)
        VALUES ('realm', :e, :k, :t, :su, :r, :p, CAST(:d AS jsonb), 'pending')
        ON CONFLICT (source, ext_id) DO NOTHING RETURNING id"""),
        {"e": f"{rs['edition']}:{rs['region']}:{t.isoformat()}", "k": f"realm_{cur}", "t": title, "su": summary,
         "r": rs["region"], "p": t, "d": json.dumps(details)}).scalar()
    if nid is not None:
        enqueue_post(s, cfg, nid)
    return nid


# -------------------------------------------------------------------------------------------- reading
COLS = ("id, source, ext_id, kind, title, summary, url, image_file, region, published_at, starts_at, ends_at, "
        "details, post_state, discord_message_id")


def get(s: Session, news_id: int) -> dict | None:
    r = s.execute(text(f"SELECT {COLS} FROM blizzard_news WHERE id = :i"), {"i": news_id}).mappings().first()
    return dict(r) if r else None


def listing(s: Session, kinds: tuple = (), limit: int = 30, offset: int = 0) -> list[dict]:
    q = f"SELECT {COLS} FROM blizzard_news"
    params: dict = {"n": limit, "o": offset}
    if kinds:
        q += " WHERE kind = ANY(:k)"
        params["k"] = list(kinds)
    q += " ORDER BY published_at DESC, id DESC LIMIT :n OFFSET :o"
    return [dict(r) for r in s.execute(text(q), params).mappings()]


def image_url(cfg: Config, row: dict) -> str:
    if not row.get("image_file"):
        return ""
    return page_url(cfg) + "/img/" + row["image_file"]


def item_url(cfg: Config, row: dict) -> str:
    """Where an item links: the Blizzard article or schedule; realm items link to the news page."""
    return row.get("url") or f"{page_url(cfg)}#n{row['id']}"


# ------------------------------------------------------------------------------------------ the card
IS_COMPONENTS_V2 = 1 << 15


def _md(v: str) -> str:
    """Blizzard's text with Discord formatting characters escaped."""
    return re.sub(r"([\\*_~`|>\[\]()#<@])", r"\\\1", v)


def _button(label: str, url: str) -> dict:
    return {"type": 2, "style": 5, "label": label, "url": url}


def message(cfg: Config, row: dict, stage: str = "") -> dict:
    """The Discord card: parchment banner, heading, Blizzard's summary, when, and link buttons. Same layout
    as the board cards ([board_cards] sections)."""
    from questersboard.bot.render import banner_url
    bn = cfg["blizzard_news"]
    product = bn["product_label"]
    kind = row["kind"]
    parts: list[dict] = []
    banner = banner_url(cfg, BANNER[kind])
    if banner:
        parts.append({"type": 12, "items": [{"media": {"url": banner}, "description": KIND_LABEL[kind]}]})
    buttons: list[dict] = []
    foot = ""
    if row["source"] == "news":
        head = f"-# Blizzard News · {_md(product)}\n## [{_md(row['title'])}]({row['url']})"
        body = _md(row["summary"])
        foot = f"-# Posted {at_text(cfg, row['published_at'])} · From Blizzard News"
        buttons = [_button("Read on Blizzard News", row["url"]), _button("All Blizzard news", page_url(cfg))]
    elif row["source"] == "maintenance":
        m = bn["maintenance"]
        a, b = row["starts_at"], row["ends_at"]
        mins = m["remind_minutes_before"]
        if stage == "changed":
            head = f"-# Weekly maintenance · Times changed\n## {_md(product)} maintenance has new times"
        elif stage == "soon" and now() >= a - timedelta(minutes=mins + 5):
            head = (f"-# Weekly maintenance · Starts in {mins} minutes\n"
                    f"## {_md(product)} is down for maintenance today")
        else:
            # worked out from the date, so a card posted early (or by the test command) says when it is
            days = (as_local(a, bn["timezone"]).date() - as_local(now(), bn["timezone"]).date()).days
            word = {0: "today", 1: "tomorrow"}.get(days, f"on {as_local(a, bn['timezone']).strftime('%a %-d %b')}")
            head = (f"-# Weekly maintenance · {word[0].upper() + word[1:]}\n"
                    f"## {_md(product)} maintenance {word}")
        body = (f"**When**\n{window_text(cfg, a, b)}\n\n**Region**\n{_md(m['label'])}\n\n"
                "Game unavailable during this time. Plan runs to finish before it starts.")
        foot = "-# From Blizzard's weekly maintenance schedule"
        buttons = [_button("Maintenance schedule", m["schedule_url"]), _button("All Blizzard news", page_url(cfg))]
    else:
        rs = bn["realm_status"]
        what = "Realms are down" if kind == "realm_down" else "Realms are back online"
        head = f"-# Realm status · {_md(product)} · {_md(rs['label'])}\n## {what}"
        body = _md(row["summary"])
        foot = "-# From Blizzard realm status"
        buttons = [_button("All Blizzard news", page_url(cfg))]
    thumb = image_url(cfg, row)
    if thumb:
        parts.append({"type": 9, "components": [{"type": 10, "content": head}],
                      "accessory": {"type": 11, "media": {"url": thumb}}})
    else:
        parts.append({"type": 10, "content": head})
    if body:
        parts.append({"type": 14, "divider": True, "spacing": 1})
        parts.append({"type": 10, "content": body[:1800]})
    parts.append({"type": 14, "divider": True, "spacing": 1})
    parts.append({"type": 10, "content": foot})
    parts.append({"type": 1, "components": buttons[:5]})
    return {"flags": IS_COMPONENTS_V2, "components": [{"type": 17, "accent_color": COLOR[kind], "components": parts}]}
