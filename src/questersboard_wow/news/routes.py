"""The Blizzard news page and its feeds (<member_path>/news, .json, .atom, .xml) and copied pictures."""

from __future__ import annotations

import re
from email.utils import format_datetime
from xml.sax.saxutils import escape

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from questersboard.config import Config
from questersboard.domain.errors import NotFound
from questersboard.domain.timeutil import now
from questersboard.web import seo
from questersboard.web.routes_public import _cache

from . import domain as bnews
from .watch import image_dir


def router(cfg: Config) -> APIRouter:
    from questersboard.web.routes_member import render
    r = APIRouter()
    mp = cfg["web"]["member_path"].rstrip("/")

    def web(request: Request):
        return request.app.state.web

    def base(request: Request) -> str:
        return web(request).cfg["community"]["public_base_url"].rstrip("/")

    # Blizzard's own headlines, summaries and links (blizzard_news), no member data ([blizzard_news]).
    np = mp + "/news"

    def _news_on(request):
        if not bnews.on(web(request).cfg):
            raise NotFound("Blizzard news is turned off.")
        return web(request)

    def _news_view(cfg, row) -> dict:
        src = {"news": "Blizzard News", "maintenance": "From Blizzard's weekly maintenance schedule",
               "realm": "From Blizzard realm status"}[row["source"]]
        return dict(id=row["id"], kind=row["kind"], label=bnews.KIND_LABEL[row["kind"]], title=row["title"],
                    summary=row["summary"], url=row["url"], image=bnews.image_url(cfg, row),
                    when=("Posted " if row["source"] == "maintenance" else "") + bnews.at_text(cfg, row["published_at"]),
                    source=src, link_label="Read on Blizzard News" if row["source"] == "news" else "Maintenance schedule")

    @r.get(np)
    def news_page(request: Request, show: str = "all", page: int = 1):
        w = _news_on(request)
        cfg, bn = w.cfg, w.cfg["blizzard_news"]
        show = show if show in bnews.FILTERS else "all"
        page = max(1, min(page, 200))
        n = bn["page_items"]
        with w.db.tx() as s:
            rows = bnews.listing(s, bnews.FILTERS[show][1], n + 1, (page - 1) * n)
            rstate = bnews.realm_state(s, cfg) if bn["realm_status"]["enabled"] else None
            blz = bnews.blizzard_window(s, cfg)
        realm = None
        if rstate and rstate.get("status") in ("up", "down"):
            from datetime import datetime as _dt
            realm = {"status": rstate["status"], "label": bn["realm_status"]["label"],
                     "checked": bnews.at_text(cfg, _dt.fromisoformat(rstate.get("checked") or rstate["since"]))}
        maint = None
        win = bnews.next_window(cfg, None, blz)
        if win:
            full = bnews.window_text(cfg, *win)
            local, _sep, utc = full.partition(" (")
            maint = {"local": local, "utc": utc.rstrip(")"), "label": bn["maintenance"]["label"],
                     "url": bn["maintenance"]["schedule_url"], "now": win[0] <= now(),
                     "listed": win == blz}
        return render(request, "packs/wow/news.html", {
            "title": "Blizzard news", "items": [_news_view(cfg, x) for x in rows[:n]], "more": len(rows) > n,
            "page": page, "cur": show, "filters": [(k, v[0]) for k, v in bnews.FILTERS.items() if k != "realm" or bn["realm_status"]["enabled"]], "np": np,
            "product": bn["product_label"], "realm_on": bn["realm_status"]["enabled"], "realm": realm,
            "maint": maint, "posts_to_discord": bool(bn["channel_id"]), "check_minutes": bn["check_minutes"],
            "seo": seo.meta(request, description=f"{bn['product_label']} news, hotfixes and maintenance times "
                                                 "from Blizzard, with links to the full articles.")}, public=True)

    def _news_feed_rows(w):
        with w.db.tx() as s:
            return bnews.listing(s, (), w.cfg["blizzard_news"]["feed_items"])

    def _news_title(w) -> str:
        return f"{w.cfg['branding']['site_name']} Blizzard news"

    @r.get(np + ".json")
    def news_json(request: Request):
        w, b = _news_on(request), base(request)
        items = []
        for row in _news_feed_rows(w):
            it = {"id": f"{b}{np}#n{row['id']}", "url": bnews.item_url(w.cfg, row), "title": row["title"],
                  "summary": row["summary"], "content_text": row["summary"] or row["title"],
                  "date_published": row["published_at"].isoformat(), "tags": [bnews.KIND_LABEL[row["kind"]]]}
            if bnews.image_url(w.cfg, row):
                it["image"] = bnews.image_url(w.cfg, row)
            items.append(it)
        return JSONResponse({"version": "https://jsonfeed.org/version/1.1", "title": _news_title(w),
                             "home_page_url": f"{b}{np}", "feed_url": f"{b}{np}.json", "items": items},
                            headers=_cache(w.cfg), media_type="application/feed+json")

    @r.get(np + ".atom")
    def news_atom(request: Request):
        w, b = _news_on(request), base(request)
        rows = _news_feed_rows(w)
        upd = (rows[0]["published_at"] if rows else now()).isoformat()
        x = ['<?xml version="1.0" encoding="utf-8"?>', '<feed xmlns="http://www.w3.org/2005/Atom">',
             f"<title>{escape(_news_title(w))}</title>", f'<link href="{b}{np}"/>',
             f'<link rel="self" href="{b}{np}.atom"/>', f"<id>{b}{np}</id>", f"<updated>{upd}</updated>",
             "<author><name>Blizzard Entertainment</name></author>"]
        for row in rows:
            x += ["<entry>", f"<title>{escape(row['title'])}</title>",
                  f'<link href="{escape(bnews.item_url(w.cfg, row))}"/>', f"<id>{b}{np}#n{row['id']}</id>",
                  f"<updated>{row['published_at'].isoformat()}</updated>",
                  f'<category term="{escape(bnews.KIND_LABEL[row["kind"]])}"/>',
                  f"<summary>{escape(row['summary'] or row['title'])}</summary>", "</entry>"]
        x.append("</feed>")
        return Response("\n".join(x), media_type="application/atom+xml", headers=_cache(w.cfg))

    @r.get(np + ".xml")
    def news_rss(request: Request):
        w, b = _news_on(request), base(request)
        x = ['<?xml version="1.0" encoding="utf-8"?>', '<rss version="2.0"><channel>',
             f"<title>{escape(_news_title(w))}</title>", f"<link>{b}{np}</link>",
             f"<description>{escape(w.cfg['blizzard_news']['product_label'])} news, hotfixes and maintenance "
             "from Blizzard</description>"]
        for row in _news_feed_rows(w):
            x += ["<item>", f"<title>{escape(row['title'])}</title>",
                  f"<link>{escape(bnews.item_url(w.cfg, row))}</link>",
                  f'<guid isPermaLink="false">{b}{np}#n{row["id"]}</guid>',
                  f"<pubDate>{format_datetime(row['published_at'])}</pubDate>",
                  f"<category>{escape(bnews.KIND_LABEL[row['kind']])}</category>",
                  f"<description>{escape(row['summary'] or row['title'])}</description>", "</item>"]
        x.append("</channel></rss>")
        return Response("\n".join(x), media_type="application/rss+xml", headers=_cache(w.cfg))

    @r.get(np + "/img/{name}")
    def news_image(request: Request, name: str):
        """Blizzard's article pictures, copied once and served from here (the page loads nothing from
        other sites)."""
        w = _news_on(request)
        if not re.match(r"^\d{1,12}\.webp$", name):
            raise NotFound("No such image.")
        f = image_dir(w.cfg) / name
        if not f.is_file():
            raise NotFound("No such image.")
        return FileResponse(f, media_type="image/webp", headers=_cache(w.cfg))

    return r
