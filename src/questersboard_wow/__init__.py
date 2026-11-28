"""The World of Warcraft game package for QuestersBoard.

Split phase 2 moves WoW's Blizzard features here one area at a time; so far: Blizzard news, item cards, boss kills, the Blizzard client, Battle.net profiles and their pages, Adventure log
lookups and item tooltips. Phase 3 moves WoW game data: so far the catalog files and their loader, and the wording
core shows for Blizzard's dungeon clears (core keeps dungeons and the Guide spot as generic features), and the
Adventure Chronicler add-on page with its daily version card.
Until split phase 6 this package ships inside the QuestersBoard repo.
"""

from __future__ import annotations

from pathlib import Path

from questersboard.packs import NavItem, Pack, Periodic

__version__ = "1.0.0.dev0"

HERE = Path(__file__).resolve().parent


class WowPack(Pack):
    name = "wow"
    version = __version__
    api_version = (1, 5)

    def __init__(self):
        from .items.bot import ItemListener
        self._items = ItemListener()             # one per process: the bot's [Item Name] listener

    # --- configuration
    def check_config(self, raw: dict) -> None:
        from .addon.config import _addon_page
        from .items.config import _item_links
        from .news.config import _blizzard_news
        _item_links(raw)
        _blizzard_news(raw)
        _addon_page(raw)

    def live_sections(self):
        from .addon.config import LIVE
        return LIVE

    # --- web
    def template_dir(self):
        return HERE / "templates"

    def routers(self, cfg):
        from .addon import routes as addon_routes
        from .adventure_lookup import routes as lookup_routes
        from .news import routes as news_routes
        from .profiles import routes as profile_routes
        return [news_routes.router(cfg), profile_routes.router(cfg), lookup_routes.router(cfg),
                addon_routes.router(cfg)]

    def nav_items(self, cfg):
        items = []
        if cfg["blizzard_news"]["enabled"]:
            items.append(NavItem("lead", "Blizzard news", "/news"))
        ap = cfg["addon_page"]
        if ap["enabled"]:
            items.append(NavItem("chronicle", ap["name"] + " add-on", "/addon"))
        return items

    def web_startup(self, web) -> None:
        from .news import watch
        from .profiles import web_jobs
        web_jobs.start(web)                # /character refresh asks from Discord
        watch.start(web)                   # Blizzard news checks, when [blizzard_news] is on

    # --- Discord
    def bot_intents(self, cfg, intents) -> str:
        return self._items.intents(cfg, intents)

    def bot_events(self):
        return {"message": self._items.on_message, "raw_message_delete": self._items.on_raw_message_delete}

    # --- progression and privacy
    def clear_evidence(self):
        from .kills.evidence import BlizzardClears
        return BlizzardClears()

    def erase_member(self, s, member_id: int) -> None:
        from .kills import domain as kills
        kills.erase_member(s, member_id)

    # --- background work and admin commands
    def job_handlers(self):
        from .addon import announce as aa, jobs as addon_jobs
        from .items import jobs as item_jobs
        from .news import domain as bnews, jobs as news_jobs
        return {bnews.POST_JOB: news_jobs.job_news_post,
                aa.POST_JOB: addon_jobs.job_addon_post,
                "item_links.post": item_jobs.job_item_links_post,
                "item_links.refresh": item_jobs.job_item_links_refresh,
                "item_links.delete": item_jobs.job_item_links_delete}

    def admin_commands(self, sub) -> None:
        from .addon import admin as addon_admin
        from .items import admin as item_admin
        from .news import admin as news_admin
        news_admin.add_commands(sub)
        item_admin.add_commands(sub)
        addon_admin.add_commands(sub)

    def periodic(self):
        from .addon import jobs as addon_jobs
        return [Periodic("addon_announce", 30, addon_jobs.scan)]       # once a day; off by default
