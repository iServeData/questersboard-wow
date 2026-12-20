"""Character details from Blizzard and Battle.net: importing, the character page, its pictures, the guild and
shared rosters, the Battle.net login, the Add-from-Battle.net panel, sharing and disconnecting
(<member_path>/characters/..., /players, /guilds/..., /battlenet/callback). Core keeps My characters itself
(<member_path>/characters) and the hand-entered roster."""

from __future__ import annotations

import re
import secrets as pysecrets
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from questersboard.config import Config
from questersboard.domain import audit, roster
from questersboard.domain.errors import Invalid, NotFound
from questersboard.models import SHARE_LEVELS, Character
from questersboard_wow.models import BattlenetLink
from questersboard_wow.blizzard.client import ApiError, Unsupported
from questersboard_wow.wording import NAME_RE

from . import account
from . import domain as profiles


def start_ctx(w) -> dict:
    """First run: the regions with a Battle.net character list (also used by core's My characters)."""
    regions = []
    for rg in account.sync_regions(w.cfg):
        eds = [ed.name for ed in w.cfg.editions.values() if rg in ed.regions
               and ed.capability("ownership") != "unsupported" and ed.profile_namespace]
        regions.append({"key": rg, "label": account.region_label(w.cfg, rg), "editions": eds})
    return {"title": "Bring in your characters", "regions": regions}


def characters_page(request, s, w, sess, a, q: dict):
    """My characters, the WoW part (packs.Pack.characters_page): the Battle.net first-visit page, the picker
    panel, imported details and their sharing helpers."""
    from questersboard.web.routes_member import render
    acct = account.status(s, w.cfg, a.member_id)
    if not q["chars"] and acct["enabled"] and acct["regions"] and not q["add"] and not q["picker"]:
        return render(request, "packs/wow/characters_start.html", {**start_ctx(w), "acct": acct})
    pick = None
    if q["picker"] and q["picker"] in account.sync_regions(w.cfg):
        pick = picker_panel(s, w, sess, a, q["picker"])
    details = profiles.profiles_for(s, a.member_id)
    for p in details.values():
        s.expunge(p)
    bz = w.cfg["blizzard"]
    return {"acct": acct, "picker": pick, "details": details, "guild_links": profiles.my_guild_links(s, a.member_id),
            "bz_enabled": bool(bz.get("enabled")),
            "bn_enabled": bool(bz.get("enabled") and bz.get("battlenet_link_enabled")),
            "sync_regions": account.sync_regions(w.cfg),
            "detail_groups": profiles.GROUPS, "detail_tabs": profiles.DETAIL_TABS, "tab_of": profiles.TAB_OF,
            "share_labels": profiles.SHARE_LABELS, "effective_share": profiles.effective_share,
            "stat_sections": profiles.stat_sections, "gear_columns": profiles.gear_columns,
            "gear_portrait_key": profiles.gear_portrait_key, "share_choice": profiles.share_choice,
            "recipe_filters": profiles.recipe_filter_options}


def picker_panel(s, w, sess, a, region) -> dict:
    """The Add-from-Battle.net panel: what's still on offer from the member's own recent list."""
    minutes = int(w.cfg["blizzard"].get("battlenet_import_minutes", 60))
    snap = w.bz.read_snapshot(s, a.member_id, region, max_age_minutes=minutes)
    out = {"region": region, "label": account.region_label(w.cfg, region), "minutes": minutes,
           "expired": snap is None, "groups": [], "ready": 0,
           "verified": list(sess.data.get("bn_verified") or []), "failed": list(sess.data.get("bn_failed") or []),
           "added": list(sess.data.get("bn_added") or []), "skipped": list(sess.data.get("bn_skipped") or []),
           "default_share": w.cfg["blizzard"].get("picker_default_share", "guild"), "realmless": False}
    for key, chars in (snap or {}).items():
        if key not in w.cfg.editions:
            continue
        ed = w.cfg.edition(key)
        out["realmless"] = out["realmless"] or not ed.uses_realms
        rows = []
        for i, c in w.bz.offer(s, a.member_id, key, region, chars):
            # Blizzard gives characters awaiting a forced rename a placeholder like "Name1A2B3C"; WoW names
            # never have digits, so those can't be added until they're renamed in game.
            named = bool(NAME_RE.match(c.get("name") or ""))
            ready = named and bool(c.get("faction") in ed.factions and c.get("race") and c.get("class"))
            rows.append({"i": i, "c": c, "ruleset": c.get("ruleset"), "named": named, "ready": ready})
            out["ready"] += ready
        out["groups"].append({"ed": ed, "rows": rows})
    return out


def router(cfg: Config) -> APIRouter:
    from questersboard.web.routes_member import W, _redirect, post_guard, render, session_or_login
    r = APIRouter()
    mp = cfg["web"]["member_path"].rstrip("/")

    @r.post(mp + "/characters/{character_id}/lookup")
    async def lookup_character(request: Request, character_id: int):
        """Ask Blizzard whether this character exists. A match is NOT proof of ownership."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        with w.db.tx() as s:
            ch = s.get(Character, character_id)
            if ch is None or ch.member_id != a.member_id or ch.archived_at is not None:
                raise NotFound("Character not found.")
            try:
                m = w.bz.apply_lookup(s, ch)
            except Unsupported as exc:
                raise Invalid(str(exc)) from None
            except ApiError:
                raise Invalid("Blizzard's API didn't answer. Your character is unchanged; try again later.") from None
            audit.record(s, a, "character.lookup", "character", ch.id, found=m.found)
        return _redirect(mp + "/characters")

    @r.post(mp + "/characters/details/all")
    async def details_all(request: Request):
        """Top of My characters: refresh every imported character, and/or one sharing choice for all."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        level = form.get("share_level") or ""
        with w.db.tx() as s:
            if form.get("action") == "share":
                if not level:                   # "Keep each character's choices": nothing to apply
                    return _redirect(f"{mp}/characters?bulk=pick")
                n = profiles.share_all(s, w.cfg, a, level)
                return _redirect(f"{mp}/characters?bulk=shared&n={n}")
            done, failed = profiles.refresh_all(s, w.cfg, w.bz, a, level)
        return _redirect(f"{mp}/characters?bulk=refreshed&n={len(done)}&failed={len(failed)}")

    @r.post(mp + "/characters/{character_id}/details")
    async def import_details(request: Request, character_id: int):
        """Import the ticked groups of Blizzard character details, each with its own sharing choice."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        groups, shares = profiles.parse_form(form)
        with w.db.tx() as s:
            try:
                profiles.import_profile(s, w.cfg, w.bz, a, character_id, groups, shares)
            except Unsupported as exc:
                raise Invalid(str(exc)) from None
            except ApiError:
                raise Invalid("Blizzard's API didn't answer. Nothing was changed; try again later.") from None
        return _redirect(f"{mp}/characters?saved={character_id}#char-{character_id}")

    @r.post(mp + "/characters/{character_id}/details/refresh")
    async def refresh_details(request: Request, character_id: int):
        """The character page's Refresh from Blizzard: same groups and sharing, back to the page."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        with w.db.tx() as s:
            try:
                profiles.refresh_one(s, w.cfg, w.bz, a, character_id)
            except Unsupported as exc:
                raise Invalid(str(exc)) from None
            except ApiError:
                raise Invalid("Blizzard's API didn't answer. Nothing was changed; try again later.") from None
        if form.get("back") == "characters":
            return _redirect(f"{mp}/characters?saved={character_id}#detail")
        return _redirect(f"{mp}/characters/{character_id}/view?refreshed=1")

    def _details_ctx(w):
        return {"detail_groups": profiles.GROUPS, "detail_tabs": profiles.DETAIL_TABS, "tab_of": profiles.TAB_OF, "share_labels": profiles.SHARE_LABELS,
                "effective_share": profiles.effective_share, "stat_sections": profiles.stat_sections,
                "gear_columns": profiles.gear_columns, "gear_portrait_key": profiles.gear_portrait_key,
                "editions": w.cfg.editions, "recipe_filters": profiles.recipe_filter_options}

    @r.get(mp + "/characters/{character_id}/view")
    def character_view(request: Request, character_id: int):
        """A character's shared details, as this viewer may see them (owner: everything)."""
        sess, a = session_or_login(request)
        w = W(request)
        with w.db.tx() as s:
            ch, prof, vis = profiles.view_character(s, w.cfg, a, character_id)
            owner = ch.member_id == a.member_id
            guild_ok = bool(prof.guild_id) and "guild" in vis and \
                (prof.edition, prof.region, prof.guild_id) in profiles.viewer_guilds(s, a.member_id)
            # Recipes an import's lookups didn't reach: (re)queue them, so older imports fill in too. The open
            # page asks again with ?refill=1 to swap the list in as batches land; that only reads, so it
            # never moves the next batch forward.
            if request.query_params.get("refill") == "1":
                recipes_waiting = "professions" in vis and profiles.recipes_missing(prof.groups) > 0
            else:
                recipes_waiting = "professions" in vis and profiles.ask_for_recipes(s, w.cfg, prof)
            s.expunge(ch)
            s.expunge(prof)
        with w.db.tx() as s:
            guild_links = profiles.my_guild_links(s, a.member_id)
        return render(request, "packs/wow/character_view.html", {"guild_links": guild_links, "title": ch.name, "c": ch, "d": prof, "visible": vis,
                                                      "owner_view": owner, "open_groups": True,
                                                      "portrait_key": "main-raw", "guild_ok": guild_ok,
                                                      "recipes_waiting": recipes_waiting,
                                                      "refreshed": owner and request.query_params.get("refreshed") == "1",
                                                      **_details_ctx(w)})

    @r.get(mp + "/quests/check")
    def quest_check(request: Request, q: str = "", event: str = ""):
        """Have I done this quest? By number or name, for your characters, and with ?event= for that event's
        signed-up characters whose Progress you may see (the rest show Not shared)."""
        import uuid
        from sqlalchemy import select
        from questersboard.domain import signups
        from questersboard.models import Event
        from . import quests as qmod
        sess, a = session_or_login(request)
        w = W(request)
        with w.db.tx() as s:
            ev = None
            if event:
                try:
                    ev = s.scalar(select(Event).where(Event.public_id == uuid.UUID(event)))
                except ValueError:
                    ev = None
                if ev is None or ev.kind in ("solo", "played") or (ev.state == "draft" and ev.creator_id != a.member_id):
                    raise NotFound("Event not found.")
            vguilds = profiles.viewer_guilds(s, a.member_id)
            people, mine_ids = [], set()
            for ch in roster.list_characters(s, a.member_id):
                people.append((ch, s.get(profiles.CharacterProfile, ch.id), "yours", True))
                mine_ids.add(ch.id)
            if ev is not None:
                for su in signups.roster(s, ev.id):
                    ch = su.character
                    if ch is None or ch.id in mine_ids or ch.archived_at is not None:
                        continue
                    prof = s.get(profiles.CharacterProfile, ch.id)
                    vis = prof is not None and "progress" in profiles.visible_groups(prof, ch, a.member_id, vguilds)
                    people.append((ch, prof if vis else None, "party", vis))
            res = qmod.check(s, w.cfg, a.member_id, q, people)
            ctx = {"title": "Quest check", "res": res,
                   "ev": {"public_id": str(ev.public_id), "title": ev.title} if ev is not None else None,
                   "hours": w.cfg["blizzard"].get("auto_refresh_hours", 4)}
        return render(request, "packs/wow/quest_check.html", ctx)

    @r.get(mp + "/characters/{character_id}/quests")
    def character_quests(request: Request, character_id: int, q: str = "", compare: int = 0, show: str = "all"):
        """Completed quests by zone, and Compare with another character, as this viewer may see them.
        Both need the Progress group visible to the viewer (the owner always sees it)."""
        from . import quests as qmod
        sess, a = session_or_login(request)
        w = W(request)
        q = q.strip()[:60]
        show = show if show in qmod.SHOW else "all"
        with w.db.tx() as s:
            ch, prof, vis = profiles.view_character(s, w.cfg, a, character_id)
            if "progress" not in vis:
                raise NotFound("Character not found.")
            vguilds = profiles.viewer_guilds(s, a.member_id)
            mine = qmod.rows(s, w.cfg, prof)
            waiting = qmod.ask_for_zones(s, w.cfg, prof)
            other = None
            lists = None
            if compare:
                oc = s.get(Character, compare)
                op = s.get(profiles.CharacterProfile, compare) if oc is not None else None
                if (oc is None or op is None or oc.archived_at is not None or oc.id == ch.id
                        or op.edition != prof.edition
                        or "progress" not in profiles.visible_groups(op, oc, a.member_id, vguilds)):
                    raise NotFound("That character isn't one you can compare with.")
                theirs = qmod.rows(s, w.cfg, op)
                waiting = qmod.ask_for_zones(s, w.cfg, op) or waiting
                c3 = qmod.compare(mine, theirs)
                lists = [("both", "Done by both", qmod.grouped(c3["both"], q, show), len(c3["both"])),
                         ("only_a", f"Only {ch.name}", qmod.grouped(c3["only_a"], q, show), len(c3["only_a"])),
                         ("only_b", f"Only {oc.name}", qmod.grouped(c3["only_b"], q, show), len(c3["only_b"]))]
                other = {"id": oc.id, "name": oc.name}
            choices = qmod.compare_choices(s, a.member_id, ch, prof, profiles.visible_groups, vguilds)
            unknown = sum(1 for x in mine if x["zone"] == qmod.NOT_YET)
            srcs = qmod.sources(w.cfg, prof)
            ctx = {"title": f"{ch.name}: completed quests", "cid": ch.id, "cname": ch.name,
                   "cclass": (ch.class_key or "").replace("_", " ").title(),
                   "crace": (ch.race_key or "").replace("_", " ").title(),
                   "ed_name": w.cfg.edition(prof.edition).name, "total": len(mine), "query": q,
                   "groups": qmod.grouped(mine, q, show), "show": show, "shows": qmod.SHOW,
                   "summary": qmod.summary(mine), "other": other, "lists": lists, "choices": choices,
                   "unknown": unknown, "waiting": waiting, "not_yet": qmod.NOT_YET,
                   "owner_view": ch.member_id == a.member_id, "no_zones": not srcs,
                   "own_zones": any(x[3] for x in srcs),
                   "zone_from": " then ".join(x[2] for x in srcs if not x[3])}
        return render(request, "packs/wow/quests.html", ctx)

    @r.get(mp + "/characters/{character_id}/quests/icon/{item_id}")
    def character_quest_icon(request: Request, character_id: int, item_id: int):
        """A reward item's icon for the quest popups, fetched by QuestersBoard so pages load images only from
        this site. Only items a looked-up completed quest of this character rewards, and only with Progress
        visible to the viewer."""
        from . import quests as qmod
        sess, a = session_or_login(request, bucket="i")
        w = W(request)
        with w.db.tx() as s:
            ch, prof, vis = profiles.view_character(s, w.cfg, a, character_id)
            if "progress" not in vis:
                raise NotFound("Icon not found.")
            done = qmod.cached(s, w.cfg, prof, [q[0] for q in qmod.quest_list(prof)])
            if item_id not in {i for d in done.values() for i in qmod.reward_ids(d.get("info") or {})}:
                raise NotFound("Icon not found.")
            card = qmod.reward_cards(s, w.cfg, prof, [item_id])[0].get(item_id) or {}
            url = str(card.get("icon") or "")
        hosts = set(w.cfg["blizzard"].get("render_image_hosts", ["render.worldofwarcraft.com"]))
        if not url.startswith("https://") or urlsplit(url).hostname not in hosts:
            raise NotFound("Icon not found.")
        got = w.bz.fetch_icon(url)
        if got is None:
            raise NotFound("Blizzard didn't send this icon.")
        return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=86400"})

    @r.get(mp + "/characters/{character_id}/portrait/{key}")
    def character_portrait(request: Request, character_id: int, key: str):
        """The portrait, fetched from Blizzard by QuestersBoard (visitors' browsers never contact Blizzard)."""
        sess, a = session_or_login(request, bucket="i")
        w = W(request)
        with w.db.tx() as s:
            ch, prof, vis = profiles.view_character(s, w.cfg, a, character_id)
            url = next((x["url"] for x in (prof.groups or {}).get("portrait") or [] if x.get("key") == key), None)
        if "portrait" not in vis or not url:
            raise NotFound("Picture not found.")
        got = w.bz.fetch_image(url)
        if got is None:
            raise NotFound("Blizzard didn't send a picture.")
        body, ctype = profiles.trim_render(*got)
        return Response(body, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})

    @r.get(mp + "/characters/{character_id}/icon/{group}/{ref}")
    def character_icon(request: Request, character_id: int, group: str, ref: str):
        """A gear or talent icon (Blizzard's game art), fetched by QuestersBoard like the portrait.
        ref: the item's position in the gear list, or group-spec-talent positions for talents."""
        if group not in ("gear", "talents", "pets", "tree", "recipes") or not re.fullmatch(r"\d{1,3}(-\d{1,3}){0,2}", ref):
            raise NotFound("Icon not found.")
        sess, a = session_or_login(request, bucket="i")
        w = W(request)
        with w.db.tx() as s:
            ch, prof, vis = profiles.view_character(s, w.cfg, a, character_id)
            owner = {"tree": "talents", "recipes": "professions"}.get(group, group)   # follow that group's sharing
            url = profiles.icon_url((prof.groups or {}).get(owner), group, ref) if owner in vis else None
        if not url:
            raise NotFound("Icon not found.")
        got = w.bz.fetch_icon(url, max_bytes=600_000 if group == "pets" else 200_000)  # pet pictures are larger
        if got is None:
            raise NotFound("Blizzard didn't send this icon.")
        body, ctype = got
        if group == "pets":
            body, ctype = profiles.cut_backdrop(body, ctype)       # transparent, cropped to the animal
        return Response(body, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})

    def _roster_page(request, w, a, title, rows, scope, guild=None):
        f = {k: request.query_params.get(k, "") for k in ("class", "role", "spec", "profession", "min_level",
                                                           "max_level", "min_ilvl", "max_ilvl", "edition", "craft")}
        f["craft"] = profiles.craft_query(f["craft"])
        shown = profiles.filter_rows(rows, f)
        sk, _, sd = request.query_params.get("sort", "").partition(":")   # "level:desc" from the phone picker
        shown, sort, desc = profiles.sort_rows(shown, sk, "desc" in (sd, request.query_params.get("dir", "")))
        with w.db.tx() as s:
            guild_links = profiles.my_guild_links(s, a.member_id)
        keep = {k: v for k, v in f.items() if v}
        sort_links = {k: "?" + urlencode({**keep, "sort": k, **({"dir": "desc"} if k == sort and not desc else {})})
                      for k in profiles.SORT_COLUMNS}
        cards, card_total = (profiles.craft_items(shown, w.cfg["blizzard"].get("craft_cards_max", 6))
                             if f["craft"] else ([], 0))
        view = "items" if request.query_params.get("view") == "items" else ""
        fi = {k: request.query_params.get(k, "")[:80] for k in profiles.ITEM_FILTERS}
        items, item_total, isort, idesc = (profiles.craftable_items(rows, fi) if view else ([], 0, "name", False))
        item_nolevel = profiles.items_without_level(rows, fi) if view else 0
        ikeep = {k: v for k, v in fi.items() if v and k != "isort"}
        item_links = {k: "?" + urlencode({"view": "items", **ikeep, "isort": k + (":desc" if k == isort and not idesc
                                                                                   else "")})
                      for k in profiles.ITEM_SORTS}
        return render(request, "packs/wow/roster.html", {"title": title, "rows": shown, "total": len(rows), "f": f,
                                               "view": view, "fi": fi, "items": items, "item_total": item_total,
                                               "item_nolevel": item_nolevel,
                                               "isort": isort, "idesc": idesc, "item_links": item_links,
                                               "item_sorts": {k: v[0] for k, v in profiles.ITEM_SORTS.items()},
                                               "iopts": profiles.item_options(rows, fi),
                                               "item_filters": sum(1 for k, v in fi.items() if v and k != "isort"),
                                               "craft_cards": cards, "craft_card_total": card_total,
                                               "opts": profiles.filter_options(rows, f), "scope": scope,
                                               "guild": guild, "editions": w.cfg.editions,
                                               "presets": {p.key: p.label for p in w.cfg.role_presets},
                                               "guild_links": guild_links, "sort": sort, "sort_links": sort_links, "desc": desc,
                                               "sort_columns": {k: v[0] for k, v in profiles.SORT_COLUMNS.items()},
                                               "active_filters": sum(1 for v in f.values() if v)})

    @r.get(mp + "/guilds/{edition}/{region}/{guild_id}")
    def guild_page(request: Request, edition: str, region: str, guild_id: str):
        """Guild roster: only characters that shared their guild, only for confirmed members of it."""
        sess, a = session_or_login(request)
        w = W(request)
        with w.db.tx() as s:
            name, rows = profiles.guild_roster(s, w.cfg, a, edition, region, guild_id)
            for r_ in rows:
                s.expunge(r_.ch)
                s.expunge(r_.prof)
        return _roster_page(request, w, a, f"{name or 'Guild'} roster", rows, "guild",
                            {"name": name, "edition": edition, "region": region})

    @r.get(mp + "/players")
    def shared_players(request: Request):
        """Characters with details shared with all QuestersBoard members."""
        sess, a = session_or_login(request)
        w = W(request)
        with w.db.tx() as s:
            rows = profiles.shared_with_members(s, w.cfg, a)
            for r_ in rows:
                s.expunge(r_.ch)
                s.expunge(r_.prof)
        return _roster_page(request, w, a, "Shared characters", rows, "members")

    @r.post(mp + "/characters/{character_id}/details/remove")
    async def remove_details(request: Request, character_id: int):
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        with w.db.tx() as s:
            profiles.remove_profile(s, w.cfg, a, character_id)
        return _redirect(f"{mp}/characters?removed={character_id}#char-{character_id}")

    @r.get(mp + "/characters/start")
    def characters_start(request: Request):
        """First run: pick a region and connect Battle.net once, or add a character by hand."""
        sess, a = session_or_login(request)
        w = W(request)
        return render(request, "packs/wow/characters_start.html", start_ctx(w))

    @r.get(mp + "/characters/battlenet")
    def battlenet_start(request: Request, edition: str = "", region: str = ""):
        """Battle.net login (wow.profile). One login reads the character list for every edition in the
        region (or just `edition`), once."""
        sess, a = session_or_login(request)
        w = W(request)
        regions = account.sync_regions(w.cfg)
        if not regions:
            raise Invalid("Battle.net sync is switched off on this site.")
        region = region or regions[0]
        if edition and edition not in w.cfg.editions:
            raise Invalid("Unknown edition.")
        if region not in regions or not w.bz.sync_editions(region, edition):
            raise Invalid("Battle.net sync isn't available for that region.")
        try:
            url, state = w.bz.authorize_url(region, w.cfg["community"]["public_base_url"].rstrip("/")
                                            + mp + "/battlenet/callback")
        except Unsupported as exc:
            raise Invalid(str(exc)) from None
        w.update_session_data(sess, bn_state=state, bn_edition=edition, bn_region=region)
        return RedirectResponse(url, status_code=303)

    @r.get(mp + "/battlenet/callback")
    def battlenet_callback(request: Request, code: str = "", state: str = ""):
        sess, a = session_or_login(request)
        w = W(request)
        expected = sess.data.get("bn_state", "")
        edition, region = sess.data.get("bn_edition", ""), sess.data.get("bn_region", "")
        w.update_session_data(sess, bn_state="", bn_edition="", bn_region="")      # single-use
        if not expected or not state or not code or not pysecrets.compare_digest(state, expected):
            raise Invalid("That Battle.net login link expired. Start again from My characters.")
        with w.db.tx() as s:
            try:
                res = w.bz.link_account(s, a.member_id, edition, region, code,
                                        w.cfg["community"]["public_base_url"].rstrip("/") + mp + "/battlenet/callback")
            except (Unsupported, ApiError) as exc:
                raise Invalid(str(exc)) from None
            audit.record(s, a, "character.ownership_link", "member", a.member_id, edition=edition or "all",
                         region=region, verified=len(res["verified"]),
                         offered=sum(len(v) for v in res["new"].values()))
        w.update_session_data(sess, bn_verified=res["verified"][:200], bn_failed=res["failed"],
                              bn_added=[], bn_skipped=[])
        return _redirect(f"{mp}/characters?picker={region}")

    @r.post(mp + "/characters/battlenet/import")
    async def battlenet_import(request: Request):
        """Add characters ticked in the Battle.net panel and bring in their details with one sharing choice.
        Reads the member's own encrypted list, so it needs no Battle.net token; the list is only usable for
        battlenet_import_minutes after the login."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        sess = request.state.sess
        region = str(form.get("region", ""))
        level = str(form.get("share_level") or "private")
        if level not in SHARE_LEVELS:
            raise Invalid("Pick who can see them.")
        picked: dict[str, set[int]] = {}
        for v in form.getlist("pick"):
            key, _, i = str(v).partition(":")
            if not i.isdigit() or key not in w.cfg.editions:
                raise Invalid("Pick characters from the list.")
            picked.setdefault(key, set()).add(int(i))
        if not picked:
            raise Invalid("Tick at least one character to add.")
        added, skipped, ids = [], [], []
        with w.db.tx() as s:
            snap = w.bz.read_snapshot(s, a.member_id, region,
                                      max_age_minutes=w.cfg["blizzard"].get("battlenet_import_minutes", 60))
            if snap is None:
                raise Invalid("That Battle.net list has expired. Sync with Battle.net again from My characters.")
            left = 0
            for key, idx in picked.items():
                if key not in snap:
                    continue
                # Only entries still on offer: a page sent twice doesn't add anything twice.
                offered = dict(w.bz.offer(s, a.member_id, key, region, snap[key]))
                picks = [(offered[i], form.get(f"ruleset_{key}_{i}") or None) for i in sorted(idx) if i in offered]
                got, miss = roster.import_verified(s, w.cfg, a, key, region, picks, ids)
                added += got
                skipped += miss
            for key, chars in snap.items():
                if key in w.cfg.editions:
                    left += len(w.bz.offer(s, a.member_id, key, region, chars))
        imported, not_imported = [], []
        if ids and w.cfg["blizzard"].get("enabled"):
            with w.db.tx() as s:
                imported, not_imported = profiles.import_new(s, w.cfg, w.bz, a, ids, level)
            with w.db.tx() as s:
                audit.record(s, a, "character.import_details", "member", a.member_id, level=level,
                             imported=len(imported), left=len(not_imported))
        w.update_session_data(sess, bn_added=added, bn_skipped=[list(x) for x in skipped], bn_verified=[])
        if skipped or left:
            return _redirect(f"{mp}/characters?picker={region}")
        first = f"&c={ids[0]}" if ids else ""
        return _redirect(f"{mp}/characters?added={len(added)}&imported={len(imported)}{first}")

    @r.post(mp + "/characters/{character_id}/sharing")
    async def character_sharing(request: Request, character_id: int):
        """Who can see each imported section of one character; saves as you click (no Blizzard calls)."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        _groups, shares = profiles.parse_form(form)
        try:
            with w.db.tx() as s:
                profiles.set_shares(s, w.cfg, a, character_id, shares)
        except profiles.NotVerified:
            return _redirect(f"{mp}/characters?c={character_id}&refused={character_id}#sharing")
        return _redirect(f"{mp}/characters?c={character_id}&shared={character_id}#sharing")

    @r.post(mp + "/characters/battlenet/unlink")
    async def battlenet_unlink(request: Request):
        """Disconnect: forget the Battle.net list and drop the verified mark (one region, or all). Characters
        stay; their sharing choices are kept but only apply again once they're verified (effective_share)."""
        form, a = await post_guard(request, fresh=False)
        w = W(request)
        region = str(form.get("region") or "")
        with w.db.tx() as s:
            links = s.query(BattlenetLink).filter(BattlenetLink.member_id == a.member_id)
            chars = s.query(Character).filter(Character.member_id == a.member_id,
                                              Character.verification == "ownership_verified")
            if region:
                links = links.filter(BattlenetLink.region == region)
                chars = chars.filter(Character.region == region)
            n = links.delete()
            k = chars.update({"verification": "self_reported"})
            audit.record(s, a, "character.ownership_unlink", "member", a.member_id, links=n, characters=k,
                         region=region or "all")
        return _redirect(mp + "/characters?disconnected=1")
    return r
