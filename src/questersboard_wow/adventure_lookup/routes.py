"""Look up in the Adventure log: Blizzard's quest and item details for one row of the writer's own imported
log, and that row's item icons (<member_path>/chronicle/<entry>/log_lookup and /log_icon/<item>). The log and
its import are in ..adventure_import; the Chronicle story stays in core."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import Response

from questersboard.config import Config
from questersboard.domain import chronicle
from questersboard.domain.errors import NotFound

from ..adventure_import import domain as adventure_import
from . import domain as lookup


def router(cfg: Config) -> APIRouter:
    from questersboard.web.routes_member import W, render, session_or_login
    r = APIRouter()
    mp = cfg["web"]["member_path"].rstrip("/")

    def _lookup_log(s, w, a, entry_id: int, log: str = ""):
        """The writer's own imported log for this story, or NotFound (never another member's)."""
        if not (adventure_import.enabled(w.cfg) and lookup.enabled(w.cfg)):
            raise NotFound("Look up isn't turned on.")
        e = chronicle.get(s, entry_id)
        if not chronicle.is_writer(s, a, e):
            raise NotFound("No log here.")
        imp = adventure_import.for_entry(s, e.id, a.member_id, log)
        if imp is None:
            raise NotFound("No log here.")
        return e, imp

    @r.get(mp + "/chronicle/{entry_id}/log_lookup")
    def chronicle_log_lookup(request: Request, entry_id: int, seq: int = -1, log: str = ""):
        """Blizzard's quest and item details for one row of the writer's Adventure log, as an HTML part
        for the details window. Only IDs the stored log holds are looked up (the query names a row,
        never an ID), so this can't be used to ask Blizzard about anything else."""
        sess, a = session_or_login(request, bucket="m")
        w = W(request)
        with w.db.tx() as s:
            e, imp = _lookup_log(s, w, a, entry_id, log)
            o = lookup.find_observation(imp.log, seq)
            if o is None:
                raise NotFound("That row isn't in this log.")
            got = lookup.run(s, w.bz, w.cfg, o)
        return render(request, "packs/wow/_alog_lookup.html", {"got": got, "e": e, "acct": None, "guild_links": []})

    @r.get(mp + "/chronicle/{entry_id}/log_icon/{item_id}")
    def chronicle_log_icon(request: Request, entry_id: int, item_id: int):
        """An item icon for the Look up section, fetched by QuestersBoard so pages load images only from
        this site. Only items the writer's log holds."""
        sess, a = session_or_login(request, bucket="i")
        w = W(request)
        with w.db.tx() as s:
            e, imp = _lookup_log(s, w, a, entry_id)
            if not any(item_id in lookup.item_ids_in(i.log)
                       for i in adventure_import.logs_for(s, e.id, a.member_id)):
                raise NotFound("Icon not found.")
            url = str(lookup.icon_url(s, w.bz, w.cfg, item_id) or "")
        hosts = set(w.cfg["blizzard"].get("render_image_hosts", ["render.worldofwarcraft.com"]))
        if not url.startswith("https://") or urlsplit(url).hostname not in hosts:
            raise NotFound("Icon not found.")
        got = w.bz.fetch_icon(url)
        if got is None:
            raise NotFound("Blizzard didn't send this icon.")
        return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=86400"})

    return r
