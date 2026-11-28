"""/character refresh, the bot's half: added to core's /character group (refresh.py queues the job)."""

from __future__ import annotations

import asyncio

import discord
from discord import app_commands

from questersboard.bot.client import Ctx, _md, build_actor, guarded, member_url, reply, run_tx
from questersboard.config import Config
from questersboard.domain.errors import DomainError

from . import refresh


def add_commands(tree) -> None:
    character = tree.get_command("character")
    if character is None:
        return

    def _src(inter):
        return "slash" if inter.guild_id else "dm"

    async def refresh_autocomplete(inter: discord.Interaction, current: str):
        try:
            actor = await build_actor(inter, _src(inter))
            rows = await run_tx(refresh.refresh_choices, Ctx.cfg(), actor)
        except DomainError:
            return []
        q = current.casefold()
        return [app_commands.Choice(name=label[:100], value=str(cid)) for cid, label in rows if q in label.casefold()]

    @character.command(name="refresh", description="Refresh from Blizzard")
    @app_commands.describe(character="One of your characters with Blizzard details")
    @app_commands.autocomplete(character=refresh_autocomplete)
    async def c_refresh(inter: discord.Interaction, character: str):
        async def go():
            await inter.response.defer(ephemeral=True, thinking=True)   # Blizzard can take a while
            cfg = Ctx.cfg()
            actor = await build_actor(inter, _src(inter))
            rows = await run_tx(refresh.refresh_choices, cfg, actor)
            if not rows:
                await reply(inter, "None of your characters has Blizzard details yet. Use **Refresh from Blizzard** "
                                   f"on My characters first: <{member_url(cfg, 'characters')}>")
                return
            cid = next((c for c, label in rows if str(c) == character.strip()
                        or label.split(" \u00b7 ")[0].casefold() == character.strip().casefold()), None)
            if cid is None:
                await reply(inter, "Pick one of your characters from the list.")
                return
            state, name, before = await run_tx(refresh.refresh_request, cfg, actor, cid)
            if state == "recent":
                await reply(inter, f"**{_md(name)}** was refreshed from Blizzard a few minutes ago. Try again in "
                                   f"{cfg['commands']['refresh_again_minutes']} minutes. "
                                   f"<{member_url(cfg, 'characters', str(cid), 'view')}>")
                return
            text = await wait_refresh(cfg, cid, before, name)
            await reply(inter, text)
        await guarded(inter, go())



async def wait_refresh(cfg: Config, cid: int, before, name: str) -> str:
    """Wait up to [commands] refresh_wait_seconds for the worker's refresh, checking every 2 seconds."""
    loop = asyncio.get_running_loop()
    end = loop.time() + cfg["commands"]["refresh_wait_seconds"]
    while True:
        state = await run_tx(refresh.refresh_state, cid, before)
        if state == "done":
            return await run_tx(refresh.refresh_done_text, cfg, cid)
        if state == "failed":
            return (f"Blizzard couldn't refresh **{_md(name)}** just now. Nothing was changed. Try "
                    f"**Refresh from Blizzard** on the character page: <{member_url(cfg, 'characters', str(cid), 'view')}>")
        if loop.time() >= end:
            return (f"Asked Blizzard to refresh **{_md(name)}**; it hasn't answered yet. Check the character page "
                    f"in a minute: <{member_url(cfg, 'characters', str(cid), 'view')}>")
        await asyncio.sleep(2)
