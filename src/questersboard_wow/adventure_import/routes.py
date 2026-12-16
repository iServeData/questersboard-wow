"""Importing an Adventure Chronicler log (<member_path>/chronicle/import), the log beside the writer's story
(the "chronicle_edit" slot) and its Remove button (moved from core's member pages)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from questersboard.config import Config
from questersboard.domain import chronicle, roster, solo
from questersboard.domain.errors import Invalid, NotFound, PermissionDenied
from questersboard.models import ChronicleEntry, Event, Member

from . import domain as ai_domain
from . import draft as ai_draft

PAGE = "packs/wow/adventure_import.html"

LOG_NOTICES = {"added": "Log added. It's beside your story; only you can see it.",
               "updated": "Log updated from the newer export. Your story text wasn't changed.",
               "nothing_new": "That export had nothing this log didn't already have, so nothing changed.",
               "same": "You'd already imported exactly this log, so nothing changed.",
               "removed": "Log removed."}


def member_tz(s, w, a) -> str:
    m = s.get(Member, a.member_id) if a.member_id else None
    return (m.timezone if m and m.timezone else None) or w.cfg["community"]["default_timezone"]


def _notice(request: Request) -> str:
    q = request.query_params
    n = q.get("n", "")
    if q.get("log") == "updated" and n.isdigit():
        k = int(n)
        return (f"{k} new entr{'y' if k == 1 else 'ies'} added to the log. Nothing already there was changed "
                "except notes you edited in the game. Your story text wasn't changed.")
    return LOG_NOTICES.get(q.get("log", ""), "")


def editor_context(request: Request, s, a, e, ev) -> dict:
    """The story editor's Adventure logs panel: only for the story's writers, and only while imports are on.
    2.23.0: a story can have several logs from one writer, each with its own card; Draft uses them all."""
    w = request.app.state.web
    if not (ai_domain.enabled(w.cfg) and chronicle.is_writer(s, a, e)):
        return {}
    logs = ai_domain.logs_for(s, e.id, a.member_id)
    atz = member_tz(s, w, a)
    alog = {"alog_on": True, "alog_notice": _notice(request), "alog_max": ai_domain.MAX_LOGS, "alog_logs": []}
    for imp in logs:
        alog["alog_logs"].append({"imp": imp, "rows": ai_domain.rows(w.cfg, imp.log, atz),
                                  "sum": ai_domain.summary(w.cfg, imp.log, atz),
                                  "overlap": ai_domain.overlap_note(imp, ev, atz)})
    if logs:
        alog.update(alog=logs[0], alog_draft=ai_draft.draft(ai_domain.combined(logs), atz,
                                                            w.cfg["chronicle"].get("max_body_chars", 8000)))
    return alog


def remove_log(s, w, a, entry_id: int, form=None) -> str:
    """A log card's Remove button (the form names which log)."""
    ai_domain.remove(s, w.cfg, a, entry_id, str((form or {}).get("log") or ""))
    return f"/chronicle/{entry_id}?log=removed"


def router(cfg: Config) -> APIRouter:
    from questersboard.web.routes_member import (W, _bool, _redirect, post_guard, render, session_or_login,
                                                 solo_ctx)
    r = APIRouter()
    mp = cfg["web"]["member_path"].rstrip("/")

    def _import_ctx(s, w, a, **extra):
        ai = w.cfg["adventure_import"]
        return {"title": "Import an Adventure Chronicler log", "enabled": ai["enabled"], "step": "paste",
                "max_kb": ai["max_bytes"] // 1024, "code": "", "error": "", "target_entry": None,
                "target_title": "", **extra}

    def _import_target(s, a, raw) -> tuple:
        if not str(raw or "").isdigit():
            return None, ""
        try:
            e = ai_domain.check_target(s, a, int(raw))
        except (NotFound, PermissionDenied):
            return None, ""
        rev = chronicle.working(s, e)
        return e, (rev.title if rev and rev.title else s.get(Event, e.event_id).title)

    @r.get(mp + "/chronicle/import")
    def adventure_import_page(request: Request, entry: str = ""):
        sess, a = session_or_login(request)
        w = W(request)
        with w.db.tx() as s:
            a = roster.ensure_member(s, a)
            te, tt = _import_target(s, a, entry)
            return render(request, PAGE, _import_ctx(s, w, a, target_entry=te, target_title=tt))

    @r.post(mp + "/chronicle/import")
    async def adventure_import_post(request: Request):
        form, a = await post_guard(request)
        w = W(request)
        ai = w.cfg["adventure_import"]
        raw: bytes | str = form.get("code") or ""
        f = form.get("file")
        if f is not None and hasattr(f, "read") and getattr(f, "filename", ""):
            data = await f.read(ai["max_bytes"] + 1)
            if data:
                raw = data
        if isinstance(raw, str) and len(raw) > ai["max_bytes"]:
            raw = raw[: ai["max_bytes"] + 1]                    # unwrap() refuses it on size; nothing is cut silently
        step = form.get("step") if form.get("step") in ("check", "save") else "check"
        with w.db.tx() as s:
            a = roster.ensure_member(s, a)
            te, tt = _import_target(s, a, form.get("entry"))
            if not ai["enabled"]:
                return render(request, PAGE, _import_ctx(s, w, a))
            try:
                p = ai_domain.parse(w.cfg, raw)
            except Invalid as exc:
                code = raw if isinstance(raw, str) and len(raw) <= ai["max_bytes"] else ""
                return render(request, PAGE, _import_ctx(
                    s, w, a, error=str(exc), code=code, target_entry=te, target_title=tt), status=400)
            kind, ex = ai_domain.classify(s, a, p)
            keep = [k for k in form.getlist("keep") if k in ai_domain.CATEGORY_KEYS]
            if step == "save" and kind == "duplicate":
                return _redirect(f"{mp}/chronicle/{ex.entry_id}?log=same")
            if step == "save" and kind == "revision" and form.get("update") == "1":
                imp, n = ai_domain.update(s, w.cfg, a, p, keep)
                return _redirect(f"{mp}/chronicle/{imp.entry_id}?log=updated&n={n}" if n
                                 else f"{mp}/chronicle/{imp.entry_id}?log=nothing_new")
            if step == "save" and kind == "new":
                tz = member_tz(s, w, a)
                if form.get("target") == "story":
                    imp = ai_domain.attach(s, w.cfg, a, p, keep, int(form.get("entry") or 0)
                                                  if str(form.get("entry") or "").isdigit() else 0)
                    return _redirect(f"{mp}/chronicle/{imp.entry_id}?log=added")
                if form.get("target") == "new":
                    e = ai_domain.start_solo(s, w.cfg, a, p, keep, int(form.get("character_id") or 0)
                                                    if str(form.get("character_id") or "").isdigit() else 0,
                                                    form.get("title", ""), form.get("activity_type") or "quest",
                                                    _bool(form, "named"), tz)
                    return _redirect(f"{mp}/chronicle/{e.id}?log=added")
                raise Invalid("Choose where the log should go.")
            tz = member_tz(s, w, a)
            ctx = solo_ctx(s, w, a)
            ex_title = ""
            if ex is not None:
                ee = s.get(ChronicleEntry, ex.entry_id)
                rv = chronicle.working(s, ee)
                ex_title = rv.title if rv and rv.title else s.get(Event, ee.event_id).title
            solo_ok = ctx["enabled"] and ctx["allowed"] and bool(ctx["chars"]) and ctx["left"] != 0
            solo_why = ("Solo adventure stories are turned off here." if not ctx["enabled"] else
                        "Solo stories aren't open to your role." if not ctx["allowed"] else
                        "Add a character first." if not ctx["chars"] else
                        "You've used this week's solo stories. Start a story for an event instead, or try again later.")
            return render(request, PAGE, _import_ctx(
                s, w, a, step="review", parsed=p, kind=kind, ex=ex, ex_title=ex_title, code=raw if isinstance(raw, str)
                else raw.decode("utf-8", "replace"),
                sm=ai_domain.summary(w.cfg, p.doc, tz), counts=p.counts,
                categories=ai_domain.CATEGORIES,
                default_keep=[k for k in ai_domain.CATEGORY_KEYS if k != "loot"],
                stories_newest_first=ai_domain.writable_stories(s, a), target_entry=te, target_title=tt,
                solo_ok=solo_ok, solo_why=solo_why, chars=ctx["chars"], kinds=solo.ACTIVITY_LABELS,
                left=ctx["left"], named_default=ctx["named_default"], suggested=ai_domain.suggest_activity(p),
                day=ai_domain.local_day(p, tz).isoformat(),
                log_rows=ai_domain.rows(w.cfg, p.doc, tz),
                fresh=ai_domain.new_entries(ex, p, ex.kept_categories or ai_domain.CATEGORY_KEYS)
                if kind == "revision" else None))

    return r
