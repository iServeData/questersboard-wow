"""The worker job that posts one Blizzard news card (outbox kind "news.post")."""

from __future__ import annotations

from sqlalchemy import text

from . import domain as bnews


def job_news_post(worker, s, p: dict) -> None:
    """A Blizzard news card in [blizzard_news] channel_id, posted once (maintenance: once per reminder).
    Off or no channel: nothing is posted."""
    bn = worker.cfg["blizzard_news"]
    row = bnews.get(s, int(p["news_id"]))
    if row is None or not bn["enabled"] or not bn["channel_id"]:
        return
    stage = str(p.get("stage") or "")
    if row["source"] != "maintenance" and row["post_state"] != "pending":
        return
    mid = worker._need_rest().post(bn["channel_id"], bnews.message(worker.cfg, row, stage))
    s.execute(text("UPDATE blizzard_news SET post_state = 'posted', posted_at = now(), "
                   "discord_channel_id = :c, discord_message_id = :m WHERE id = :i"),
              {"c": bn["channel_id"], "m": mid, "i": row["id"]})
