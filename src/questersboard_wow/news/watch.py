"""The Blizzard news checks ([blizzard_news]), run by the web service in a small thread.

Every minute: maintenance reminders that are due. Every check_minutes: Blizzard News. Every
realm_status.check_minutes (when on): realm status, through the Blizzard client the web service already
holds. New items are stored and their cards queued for the worker (domain/blizzard_news.py).

Pictures are copied once from Blizzard's image hosts, checked, shrunk and served by QuestersBoard
itself (<member_path>/news/img/<id>.webp), so the page loads nothing from other sites.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from pathlib import Path

import httpx
from sqlalchemy import text

from . import domain as bnews

log = logging.getLogger("questersboard.web.news")
TICK_SECONDS = 60
MAX_IMAGE_BYTES = 4 * 1024 * 1024
THUMB_WIDTH = 480
USER_AGENT = "QuestersBoard news check"


def image_dir(cfg) -> Path:
    return Path(cfg["uploads"]["storage_dir"]) / "news"


def fetch_news(cfg, http: httpx.Client) -> list[dict]:
    r = http.get(cfg["blizzard_news"]["news_url"], headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    if r.status_code != 200:
        raise RuntimeError(f"Blizzard News answered {r.status_code}")
    return bnews.parse_news(cfg, r.json())


def save_image(cfg, http: httpx.Client, news_id: int, url: str) -> str:
    """Copy one picture: Blizzard's host only, under 4 MB, a real image. Returns the file name or ""."""
    from PIL import Image, UnidentifiedImageError
    if not url or not bnews._host_ok(url, cfg["blizzard_news"]["image_hosts"]):
        return ""
    try:
        r = http.get(url, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError:
        return ""
    if r.status_code != 200 or len(r.content) > MAX_IMAGE_BYTES:
        return ""
    try:
        im = Image.open(io.BytesIO(r.content))
        im.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return ""
    im = im.convert("RGB")
    if im.width > THUMB_WIDTH:
        im = im.resize((THUMB_WIDTH, max(1, round(im.height * THUMB_WIDTH / im.width))))
    d = image_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    name = f"{int(news_id)}.webp"
    tmp = d / (name + ".tmp")
    im.save(tmp, "WEBP", quality=82)
    tmp.replace(d / name)
    return name


def check_news(web, http: httpx.Client) -> int:
    cfg = web.cfg
    items = fetch_news(cfg, http)
    with web.db.tx() as s:
        new = bnews.record_news(s, cfg, items)
        missing = [dict(r) for r in s.execute(text(
            "SELECT id, image_url FROM blizzard_news WHERE source = 'news' AND image_file = '' AND image_url <> '' "
            "ORDER BY published_at DESC LIMIT 40")).mappings()]
    for row in missing:                       # pictures first, so the cards show them
        name = save_image(cfg, http, row["id"], row["image_url"])
        with web.db.tx() as s:
            # a picture that couldn't be copied is forgotten, so it isn't tried every pass
            s.execute(text("UPDATE blizzard_news SET image_file = :f WHERE id = :i"),
                      {"f": name or "", "i": row["id"]})
            if not name:
                s.execute(text("UPDATE blizzard_news SET image_url = '' WHERE id = :i"), {"i": row["id"]})
    with web.db.tx() as s:
        # every news item still waiting (also any left over from a pass that stopped early), oldest first
        waiting = s.execute(text("SELECT id FROM blizzard_news WHERE source = 'news' AND post_state = 'pending' "
                                 "ORDER BY published_at, id")).scalars().all()
        for i, nid in enumerate(waiting):     # a second apart, so they post in that order
            bnews.enqueue_post(s, cfg, nid, after=i)
    return len(new)


def check_schedule(web, http: httpx.Client) -> int | None:
    """Read Blizzard's maintenance schedule page. Not listed or unreadable: the usual weekly time stays."""
    cfg = web.cfg
    m = cfg["blizzard_news"]["maintenance"]
    r = http.get(m["schedule_api_url"], headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    if r.status_code != 200:
        raise RuntimeError(f"Blizzard's schedule page answered {r.status_code}")
    win = bnews.parse_schedule(cfg, r.json())
    if win is None:
        log.info("maintenance schedule: %s isn't listed; using the usual weekly time", m["schedule_game"])
    with web.db.tx() as s:
        return bnews.record_schedule(s, cfg, win)


def check_realms(web) -> int | None:
    cfg = web.cfg
    rs = cfg["blizzard_news"]["realm_status"]
    ns = cfg.edition(rs["edition"]).namespace("dynamic", rs["region"])
    got = {}
    for rid in rs["connected_realm_ids"]:
        status, body = web.bz.get(None, rs["region"], f"/data/wow/connected-realm/{int(rid)}", ns, 0)
        if status == 200 and isinstance(body.get("status"), dict):
            got[rid] = str(body["status"].get("type") or "")
    if len(got) != len(rs["connected_realm_ids"]):
        log.info("realm status: Blizzard answered for %s of %s realms; nothing changed",
                 len(got), len(rs["connected_realm_ids"]))
        return None
    with web.db.tx() as s:
        return bnews.apply_realm_status(s, cfg, got)


def run_once(web, http: httpx.Client, last: dict) -> None:
    """One pass; `last` remembers when each check last ran (monotonic seconds)."""
    cfg = web.cfg
    bn = cfg["blizzard_news"]
    if not bn["enabled"]:
        return
    t = time.monotonic()
    m = bn["maintenance"]
    if m["enabled"] and m["read_schedule"] and t - last.get("schedule", -1e9) >= m["schedule_check_minutes"] * 60:
        last["schedule"] = t
        try:
            check_schedule(web, http)
        except Exception as exc:  # noqa: BLE001 - page down or changed: the usual time stays
            log.warning("maintenance schedule check failed: %s", type(exc).__name__)
    if m["enabled"]:
        with web.db.tx() as s:
            bnews.run_maintenance(s, cfg)
    if t - last.get("news", -1e9) >= bn["check_minutes"] * 60:
        last["news"] = t
        try:
            n = check_news(web, http)
            if n:
                log.info("Blizzard News: %s new item(s)", n)
        except Exception as exc:  # noqa: BLE001 - Blizzard down or changed: try again next time
            log.warning("Blizzard News check failed: %s", type(exc).__name__)
    rs = bn["realm_status"]
    if rs["enabled"] and t - last.get("realm", -1e9) >= rs["check_minutes"] * 60:
        last["realm"] = t
        try:
            check_realms(web)
        except Exception as exc:  # noqa: BLE001
            log.warning("realm status check failed: %s", type(exc).__name__)


def start(web, stop: threading.Event | None = None) -> threading.Thread | None:  # pragma: no cover - service only
    if not web.cfg["blizzard_news"]["enabled"]:
        return None
    stop = stop or threading.Event()

    def loop():
        http = httpx.Client(timeout=15, follow_redirects=False)
        last: dict = {}
        while not stop.is_set():
            try:
                run_once(web, http, last)
            except Exception:  # noqa: BLE001 - a database hiccup (or the migration not run yet): try again
                log.exception("Blizzard news pass failed")
            stop.wait(TICK_SECONDS)
    th = threading.Thread(target=loop, name="questersboard-news", daemon=True)
    th.start()
    return th
