"""The bot side of item cards: the Message Content intent, and the [Item Name] listener.

Only the names in brackets and the message IDs are kept; the message text is never stored.
"""

from __future__ import annotations

import logging

from . import domain as links

log = logging.getLogger("questersboard.bot")

REFUSED = ("Discord refused the Message Content intent needed by [item_links]: switch it on in the "
           "Developer Portal (Bot -> Privileged Gateway Intents) or set [item_links] enabled = false")


class ItemListener:
    """One per bot process. Item cards are on or off for the life of the process (intents are read at startup)."""

    def __init__(self):
        self.on = False
        self.cooldown = links.Cooldown()

    def intents(self, cfg, intents) -> str:
        self.on = bool((cfg.raw.get("item_links") or {}).get("enabled"))
        if not self.on:
            return ""
        # [item_links]: the one privileged intent, read at startup only. Message Content must be
        # switched on in the Developer Portal (Bot -> Privileged Gateway Intents) or Discord refuses.
        intents.guild_messages = True
        intents.message_content = True
        return REFUSED

    async def on_message(self, bot, message) -> None:
        """[item_links]: cards for [Item Name] in the chosen channels. Only the names are kept."""
        from questersboard.bot.client import Ctx, run_tx
        if not self.on or message.guild is None:
            return
        il = Ctx.cfg()["item_links"]
        author = message.author
        if not links.should_read(il, str(message.channel.id), self_id=str(bot.user.id if bot.user else ""),
                                 author_id=str(author.id), is_bot=bool(getattr(author, "bot", False)),
                                 webhook_id=str(message.webhook_id) if message.webhook_id else None,
                                 author_name=getattr(author, "name", "") or ""):
            return
        names = links.parse_names(message.content or "", il["max_per_message"])
        names = self.cooldown.allow(str(message.channel.id), names, il["cooldown_minutes"])
        if not names:
            return
        try:
            await run_tx(links.enqueue, str(message.channel.id), str(message.id), names)
        except Exception:  # noqa: BLE001
            log.warning("item card queueing failed", exc_info=True)

    async def on_raw_message_delete(self, bot, payload) -> None:
        from questersboard.bot.client import Ctx, run_tx
        if not self.on or str(payload.channel_id) not in Ctx.cfg()["item_links"]["watch_channels"]:
            return
        try:
            await run_tx(links.enqueue_delete, str(payload.channel_id), str(payload.message_id))
        except Exception:  # noqa: BLE001
            log.warning("item card removal queueing failed", exc_info=True)
