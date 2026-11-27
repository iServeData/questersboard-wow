"""The worker jobs that post, refresh and remove item cards (outbox kinds "item_links.*", kept for the live queue)."""

from __future__ import annotations

import json
import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

from questersboard.integrations import discord_rest as dr

from . import domain as links

log = logging.getLogger("questersboard.worker")


def _item_hook(worker, rest, channel_id: str, fresh: bool = False) -> dict:
    """This application's item-card webhook in the channel: found again on Discord, or created.
    Kept in memory only (never stored or logged)."""
    name = worker.cfg["item_links"]["webhook_name"]
    hooks = getattr(worker, "_item_hooks", {})
    if fresh or channel_id not in hooks:
        worker._item_hooks = {**hooks, channel_id: rest.own_webhook(channel_id, name)
                                or rest.create_webhook(channel_id, name)}
    return worker._item_hooks[channel_id]


def _item_message(worker, s: Session, p: dict) -> tuple[dict | None, str]:
    """The card message for one player message (payload: channel_id, message_id, names) and where it goes."""
    il = worker.cfg["item_links"]
    hours = worker.cfg["blizzard"].get("cache_hours_static", 168)
    items, missing = [], []
    for name in (p.get("names") or [])[:il["max_per_message"]]:
        got = links.find_any(s, worker.bz, worker.cfg, hours, name)
        (items.append(got) if got else missing.append(name))
    target = il["post_channel"] or p["channel_id"]
    guild = worker.cfg["community"]["guild_id"]
    jump = f"https://discord.com/channels/{guild}/{p['channel_id']}/{p['message_id']}" \
        if guild and target != p["channel_id"] else ""          # same channel: the card is right below
    return links.message(items, missing, jump, il["say_not_found"], il["not_found_text"]), target


def job_item_links_post(worker, s: Session, p: dict) -> None:
    """Cards for the [bracketed] names in one message. Payload: channel_id, message_id, names."""
    il = worker.cfg["item_links"]
    if not il["enabled"]:
        return
    rest = worker._need_rest()
    msg, target = _item_message(worker, s, p)
    if msg is None:
        return
    msg["username"] = il["webhook_name"]
    avatar = il["avatar_url"] or rest.avatar_url()
    if avatar:
        msg["avatar_url"] = avatar
    try:
        card_id = rest.execute_webhook(_item_hook(worker, rest, target), msg)
    except dr.Gone:                         # someone deleted the webhook: make a new one, once
        card_id = rest.execute_webhook(_item_hook(worker, rest, target, fresh=True), msg)
    s.execute(text("UPDATE outbox SET payload = payload || CAST(:extra AS jsonb) "
                   "WHERE kind = 'item_links.post' AND key = :k AND done_at IS NULL"),
              {"k": f"{p['channel_id']}:{p['message_id']}",
               "extra": json.dumps({"card_id": card_id, "card_channel": target})})


def job_item_links_refresh(worker, s: Session, p: dict) -> None:
    """Look the names up again and edit the card already posted, in place (after an upgrade or once
    Blizzard adds an item). Nothing new is posted; a card that's gone stays gone. Payload: key."""
    if not worker.cfg["item_links"]["enabled"]:
        return
    row = s.execute(text("SELECT payload FROM outbox WHERE kind = 'item_links.post' AND key = :k "
                         "AND done_at IS NOT NULL ORDER BY id DESC LIMIT 1"), {"k": p["key"]}).scalar()
    if not row or not row.get("card_id") or not row.get("card_channel"):
        return
    msg, _ = _item_message(worker, s, row)
    if msg is None:                          # nothing to say any more: leave the old card alone
        return
    msg.setdefault("content", "")            # an edit keeps what it doesn't mention: clear old lines
    msg.setdefault("embeds", [])
    rest = worker._need_rest()
    try:
        rest.edit_webhook_message(_item_hook(worker, rest, row["card_channel"]), row["card_id"], msg)
    except dr.Gone:
        log.info("item card %s is no longer there; not refreshed", row["card_id"])


def job_item_links_delete(worker, s: Session, p: dict) -> None:
    """The player deleted their message: remove its cards too (while the delivery record is kept)."""
    key = f"{p['channel_id']}:{p['message_id']}"
    row = s.execute(text("SELECT id, payload, done_at FROM outbox WHERE kind = 'item_links.post' AND key = :k "
                         "ORDER BY id DESC LIMIT 1"), {"k": key}).mappings().first()
    if row is None:
        return
    if row["done_at"] is None:              # not posted yet: just don't
        s.execute(text("UPDATE outbox SET done_at = now(), last_error = 'message deleted' WHERE id = :id"),
                  {"id": row["id"]})
        return
    card, where = (row["payload"] or {}).get("card_id"), (row["payload"] or {}).get("card_channel")
    if not card or not where:
        return
    rest = worker._need_rest()
    try:
        rest.delete_webhook_message(_item_hook(worker, rest, where), card)
    except dr.Gone:
        pass
