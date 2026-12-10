"""The World of Warcraft game package for QuestersBoard.

It brings the WoW game to QuestersBoard core: the editions, races, classes, roles and catalogs, who can join
an event, Blizzard's character details, Battle.net links, item cards, boss kills, dungeon clears and news,
and the Adventure Chronicler add-on page and its imports. Core finds it through the
``questersboard.packs`` entry point and runs it when ``[packs] enabled`` includes ``"wow"``.
"""

from __future__ import annotations

from pathlib import Path

from questersboard.packs import Game, NavItem, Pack, Periodic

__version__ = "1.0.0.dev10"

HERE = Path(__file__).resolve().parent


class WowPack(Pack):
    name = "wow"
    version = __version__
    api_version = (1, 14)

    def __init__(self):
        from .items.bot import ItemListener
        self._items = ItemListener()             # one per process: the bot's [Item Name] listener

    # --- the game: every configured edition is a WoW edition
    def games(self):
        from .rules import WowRules
        from .wording import name_problem
        return [Game("wow", "World of Warcraft", editions=(),
                     character_fields=("realm", "ruleset", "faction", "race", "class", "level", "spec"),
                     name_problem=name_problem, rules=WowRules())]

    # --- configuration
    def check_config(self, raw: dict) -> None:
        from .addon.config import _addon_page
        from .adventure_import.config import _adventure_import
        from .blizzard.config import _blizzard, _editions
        from .items.config import _item_links
        from .news.config import _blizzard_news
        _blizzard(raw)
        _editions(raw)                 # first: the checks below read each edition's Blizzard namespaces
        _item_links(raw)
        _blizzard_news(raw)
        _addon_page(raw)
        _adventure_import(raw)

    def live_sections(self):
        from .addon.config import LIVE as addon_live
        from .adventure_import.config import LIVE as import_live
        return addon_live + import_live

    # --- web
    def template_dir(self):
        return HERE / "templates"

    def theme_dir(self):                   # 1.19: theme.toml and wow.css (core's words and pages as they are)
        return HERE / "theme"

    def routers(self, cfg):
        from .addon import routes as addon_routes
        from .adventure_import import routes as import_routes
        from .adventure_lookup import routes as lookup_routes
        from .news import routes as news_routes
        from .profiles import routes as profile_routes
        return [news_routes.router(cfg), profile_routes.router(cfg), lookup_routes.router(cfg),
                addon_routes.router(cfg), import_routes.router(cfg)]

    def slots(self):
        from .legal_dates import SLOT_TEMPLATES
        return {"account_menu": "_account_battlenet.html", "chronicle_edit": "_chronicle_alog.html",
                "event_page": "_event_quest_check.html", **SLOT_TEMPLATES}

    def legal_sections(self, page, cfg):
        if page == "help":
            return [("characters", "details", "Character details and guild pages")] if cfg["blizzard"]["enabled"] else []
        if page == "terms":
            return [("moderation", "blizzard", "Not affiliated with Blizzard")]
        return []

    def legal_dates(self):
        from .legal_dates import legal_dates
        return legal_dates()

    def form_hints(self, form, cfg):
        from .wording import FORM_HINTS
        return FORM_HINTS.get(form, {})

    def slot_context(self, slot, request, s, **page):
        if slot == "chronicle_edit":
            from .adventure_import import routes as import_routes
            return import_routes.editor_context(request, s, page["a"], page["e"], page["ev"])
        return {}

    def chronicle_actions(self):
        from .adventure_import import routes as import_routes
        return {"log_remove": import_routes.remove_log}

    def nav_items(self, cfg):
        items = []
        if cfg["blizzard_news"]["enabled"]:
            items.append(NavItem("lead", "Blizzard news", "/news"))
        ap = cfg["addon_page"]
        if ap["enabled"]:
            items.append(NavItem("chronicle", ap["name"] + " add-on", "/addon"))
        if cfg["blizzard"]["enabled"]:
            items.append(NavItem("quests", "Quest check", "/quests/check", signed_in=True))
        if cfg["adventure_import"]["enabled"]:
            items.append(NavItem("chronicle", "Import an Adventure Chronicler log", "/chronicle/import",
                                 signed_in=True))
        return items

    def web_startup(self, web) -> None:
        from .news import watch
        from .profiles import web_jobs
        web_jobs.start(web)                # /character refresh asks from Discord
        watch.start(web)                   # Blizzard news checks, when [blizzard_news] is on

    # --- Discord
    def discord_commands(self, tree, client, cfg) -> None:
        from .profiles import bot as profile_bot
        profile_bot.add_commands(tree)             # /character refresh

    def bot_intents(self, cfg, intents) -> str:
        return self._items.intents(cfg, intents)

    def bot_events(self):
        return {"message": self._items.on_message, "raw_message_delete": self._items.on_raw_message_delete}

    # --- progression and privacy
    # --- members and characters (1.7)
    def seed_demo(self, db, cfg, actor) -> None:
        from .demo import seed
        seed(db, cfg, actor)

    def service_client(self, cfg):
        from .blizzard.client import Blizzard
        return Blizzard(cfg)

    def profiles(self):
        from .profiles.provider import WowProfiles
        return WowProfiles()

    def member_context(self, s, cfg, member_id):
        from .profiles import account
        from .profiles import domain as profiles
        return {"acct": account.status(s, cfg, member_id),
                "guild_links": profiles.my_guild_links(s, member_id) if cfg["blizzard"].get("enabled") else []}

    def characters_page(self, request, s, w, sess, a, q):
        from .profiles.routes import characters_page
        return characters_page(request, s, w, sess, a, q)

    def seed_reference(self, s, cfg, edition_key):
        from .catalog.domain import seed_edition
        return seed_edition(s, cfg, edition_key)

    def achievement_wording(self):
        from .wording import ACHIEVEMENTS
        return ACHIEVEMENTS

    def clear_evidence(self):
        from .kills.evidence import BlizzardClears
        return BlizzardClears()

    def erase_preview(self, s, member_id: int) -> dict:
        from .profiles import account
        return {"battlenet": account.linked(s, member_id)}

    def erase_member(self, s, member_id: int) -> dict:
        from .adventure_import import domain as adventure_import
        from .kills import domain as kills
        from .profiles import account, domain as profiles
        kills.erase_member(s, member_id)
        return {"adventure_logs": adventure_import.erase_member(s, member_id),   # their imported logs
                "character_details": profiles.erase_member(s, member_id),       # before core's characters step
                "battlenet": account.erase_member(s, member_id)}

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
        from .blizzard import admin as blizzard_admin
        from .items import admin as item_admin
        from .news import admin as news_admin
        blizzard_admin.add_commands(sub)
        news_admin.add_commands(sub)
        item_admin.add_commands(sub)
        addon_admin.add_commands(sub)

    def housekeeping(self, s, cfg):
        from .blizzard.retention import blizzard_ttl
        blizzard_ttl(s, cfg)

    def periodic(self):
        from .addon import jobs as addon_jobs
        return [Periodic("addon_announce", 30, addon_jobs.scan)]       # once a day; off by default
