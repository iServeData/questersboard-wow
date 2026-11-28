"""The public add-on page (<member_path>/addon) with the add-on's changelog ([addon_page], moved from core)."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Request

from questersboard.config import Config
from questersboard.domain.errors import NotFound
from questersboard.web import seo

from . import changelog as cl

log = logging.getLogger("questersboard.web")

# [addon_page] changelog: read from the file the host keeps beside the download, re-read when it changes.
ADDON_CHANGELOG_MAX = 262144
_addon_log_cache: dict = {}


def addon_changelog(path: str) -> tuple[list, str]:
    """(releases, problem) from the add-on's changelog.toml, in the QuestersBoard changelog layout.
    Too long, unreadable or invalid is reported, never cut short or partly shown."""
    if not path:
        return [], ""
    f = Path(path)
    try:
        st = f.stat()
    except OSError:
        return [], "The changelog isn't available right now."
    if st.st_size > ADDON_CHANGELOG_MAX:
        return [], "The changelog is too long to show here; see the source page for the full list."
    key = (str(f), st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_size)
    if _addon_log_cache.get("key") != key:
        try:
            releases = cl.parse_addon(f.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as e:     # tomllib.TOMLDecodeError is a ValueError
            log.warning("addon_page changelog_file not shown: %s", e)
            return [], "The changelog isn't available right now."
        _addon_log_cache.clear()
        _addon_log_cache.update(key=key, releases=releases)
    return _addon_log_cache["releases"], ""


def router(cfg: Config) -> APIRouter:
    from questersboard.web.routes_member import render
    r = APIRouter()
    mp = cfg["web"]["member_path"].rstrip("/")

    @r.get(mp + "/addon")
    def addon_page(request: Request):
        w = request.app.state.web
        ap = w.cfg["addon_page"]
        if not ap["enabled"]:
            raise NotFound("Page not found.")
        log_releases, log_problem = addon_changelog(ap["changelog_file"])
        return render(request, "packs/wow/addon.html", {
            "title": f"{ap['name']} add-on", "ap": ap, "log_releases": log_releases, "log_problem": log_problem,
            "log_days": cl.by_date(log_releases),
            "import_on": w.cfg["adventure_import"]["enabled"],
            "seo": seo.meta(request, description=(ap["summary"] or f"Download the {ap['name']} add-on.")[:300])},
            public=True)

    return r
