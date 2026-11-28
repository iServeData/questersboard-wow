"""The add-on page's changelog: the add-on's own changelog.toml, in the members' changelog layout (moved from
core's web/changelog.py)."""

from __future__ import annotations

import re
import tomllib
from datetime import date

from questersboard.web.changelog import KINDS

# The add-on keeps its own changelog.toml in the same shape, plus a version and status per release, and its own
# areas (parts of the add-on). It is untrusted text read from a file: every value is checked here and the page
# escapes it; nothing in it is rendered as HTML or Markdown.
ADDON_STATUSES = {"prototype": "Prototype", "released": "Released"}
_VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
_AREA = re.compile(r"[A-Za-z][A-Za-z ]{0,23}")


def parse_addon(text: str) -> list[dict]:
    """Releases from an add-on changelog.toml, newest version first, shaped like releases() for the same layout."""
    raw = tomllib.loads(text).get("release", [])
    if not isinstance(raw, list) or len(raw) > 500:
        raise ValueError("changelog: [[release]] must be a list of at most 500 releases")
    out, seen = [], set()
    for r in raw:
        v = str(r.get("version", "")) if isinstance(r, dict) else ""
        if not _VERSION.fullmatch(v) or v in seen:
            raise ValueError(f"changelog: each release needs a new version X.Y.Z (got {v[:20]!r})")
        seen.add(v)
        d = r.get("date")
        d = d if isinstance(d, date) else date.fromisoformat(str(d))
        if r.get("status") not in ADDON_STATUSES:
            raise ValueError(f"changelog {v}: status must be one of {tuple(ADDON_STATUSES)}")
        title = str(r.get("title", "")).strip()
        if not title or len(title) > 120:
            raise ValueError(f"changelog {v}: a release needs a title of up to 120 characters")
        changes = []
        for c in r.get("change", []) or []:
            area, kind, txt = str(c.get("area", "")), c.get("kind"), str(c.get("text", "")).strip()
            if not _AREA.fullmatch(area) or kind not in KINDS or not txt or len(txt) > 2000:
                raise ValueError(f"changelog {v}: each change needs an area (letters, up to 24), a kind "
                                 f"{tuple(KINDS)} and text of up to 2000 characters")
            changes.append({"area": area, "kind": kind, "kind_label": KINDS[kind], "text": txt})
        if not changes:
            raise ValueError(f"changelog {v}: a release needs at least one change")
        areas = []
        for c in changes:
            if c["area"] not in areas:
                areas.append(c["area"])
        out.append({"version": v, "date": d, "title": title, "status": r["status"],
                    "status_label": ADDON_STATUSES[r["status"]], "changes": changes, "areas": areas,
                    "id": "v" + v.replace(".", "-"), "since": None})
    out.sort(key=lambda r: tuple(int(x) for x in r["version"].split(".")), reverse=True)
    return out


def by_date(releases: list[dict]) -> list[dict]:
    """Add-on releases grouped by day for the add-on page: newest day first, each day's releases newest version
    first (the order parse_addon gives), every change kept under its release."""
    days: dict = {}
    for r in releases:
        days.setdefault(r["date"], []).append(r)
    out = []
    for d in sorted(days, reverse=True):
        rs = days[d]
        areas = []
        for r in rs:
            for a in r["areas"]:
                if a not in areas:
                    areas.append(a)
        out.append({"date": d, "id": "d" + d.isoformat(), "releases": rs, "areas": areas,
                    "changes": sum(len(r["changes"]) for r in rs)})
    return out
