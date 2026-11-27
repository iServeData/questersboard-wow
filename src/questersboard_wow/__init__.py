"""The World of Warcraft game package for QuestersBoard.

Split phase 2 moves WoW's Blizzard features here one area at a time; so far: Blizzard news.
Until split phase 6 this package ships inside the QuestersBoard repo.
"""

from __future__ import annotations

from pathlib import Path

from questersboard.packs import NavItem, Pack

__version__ = "1.0.0.dev0"

HERE = Path(__file__).resolve().parent


class WowPack(Pack):
    name = "wow"
    version = __version__
    api_version = (1, 1)

    # --- configuration
    def check_config(self, raw: dict) -> None:
        from .news.config import _blizzard_news
        _blizzard_news(raw)

    # --- web
    def template_dir(self):
        return HERE / "templates"

    def routers(self, cfg):
        from .news import routes as news_routes
        return [news_routes.router(cfg)]

    def nav_items(self, cfg):
        items = []
        if cfg["blizzard_news"]["enabled"]:
            items.append(NavItem("lead", "Blizzard news", "/news"))
        return items

    def web_startup(self, web) -> None:
        from .news import watch
        watch.start(web)                   # Blizzard news checks, when [blizzard_news] is on

    # --- background work and admin commands
    def job_handlers(self):
        from .news import domain as bnews, jobs as news_jobs
        return {bnews.POST_JOB: news_jobs.job_news_post}

    def admin_commands(self, sub) -> None:
        from .news import admin as news_admin
        news_admin.add_commands(sub)
