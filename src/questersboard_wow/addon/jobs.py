"""The add-on version card's background work (moved from core's worker): the daily check and the post."""

from __future__ import annotations

import logging
import time

from sqlalchemy import text

from . import announce as aa

log = logging.getLogger(__name__)


def job_addon_post(worker, s, p: dict) -> None:
    """The add-on version card in [addon_page.announce] channel_id, posted once per version.
    Turned off or no channel: nothing is posted and the row stays pending."""
    cfg = worker.cfg
    an = cfg["addon_page"]["announce"]
    row = aa.get(s, int(p["id"]))
    if row is None or row["state"] != "pending" or not an["enabled"] or not an["channel_id"]:
        return
    releases = aa.read_changelog(cfg["addon_page"]["changelog_file"])
    mid = worker._need_rest().post(an["channel_id"], aa.message(cfg, row["version"], row["since_version"], releases))
    s.execute(text("UPDATE addon_announcements SET state = 'posted', posted_at = now(), "
                   "discord_channel_id = :c, discord_message_id = :m WHERE id = :i"),
              {"c": an["channel_id"], "m": mid, "i": row["id"]})


def scan(worker) -> int:
    """The add-on version check, once a day at or after [addon_page.announce] time (later the same day
    if the worker was down then). Queues a card only when [addon_page] version is newer than every
    version posted before. A failed check (e.g. migration 0022 not run yet) is retried in 10 minutes."""
    cfg = worker.cfg
    if not cfg["addon_page"]["announce"]["enabled"]:
        return 0
    day = aa.due(cfg)
    if not day or day == getattr(worker, "_addon_day", "") or time.monotonic() < getattr(worker, "_addon_retry", 0):
        return 0
    try:
        with worker.db.tx() as s:
            rid = aa.check(s, cfg)
    except Exception:  # noqa: BLE001 - keep the other scans going; try again later
        log.warning("add-on version check failed; retrying in 10 minutes", exc_info=True)
        worker._addon_retry = time.monotonic() + 600
        return 0
    worker._addon_day = day
    return 1 if rid else 0
