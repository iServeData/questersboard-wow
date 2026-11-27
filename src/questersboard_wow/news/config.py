"""[blizzard_news] settings: Blizzard's WoW news, weekly maintenance and realm status (moved from core config)."""

from __future__ import annotations

import re
from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from questersboard.config import HHMM, ConfigError, _snowflake

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_SCHEDULE_API = "https://us.support.blizzard.com/services/bft/api/article/en/000358479"
DEFAULT_NEWS_URL = ("https://news.blizzard.com/en-us/api/news/blizzard"
                    "?feedCxpProductIds[]=world-of-warcraft-forever")


def _blizzard_news(r: dict) -> None:
    """[blizzard_news]: Blizzard's WoW news, weekly maintenance and realm status on a public page, in feeds
    and (with channel_id) as cards in one Discord channel. Off by default; changes need a restart."""
    bn = r.setdefault("blizzard_news", {})
    where = "[blizzard_news]"
    if not isinstance(bn.setdefault("enabled", False), bool):
        raise ConfigError(f"{where} enabled must be true or false")
    bn["channel_id"] = _snowflake(bn.setdefault("channel_id", ""), f"{where} channel_id")
    url = bn.setdefault("news_url", DEFAULT_NEWS_URL)
    if not isinstance(url, str) or not url.startswith("https://news.blizzard.com/") or len(url) > 400:
        raise ConfigError(f"{where} news_url must be a https://news.blizzard.com/ address")
    label = bn.setdefault("product_label", "WoW: Forever")
    if not isinstance(label, str) or not 1 <= len(label) <= 40:
        raise ConfigError(f"{where} product_label must be 1 to 40 characters")
    for k, dflt, lo, hi in (("check_minutes", 15, 5, 1440), ("first_run_posts", 1, 0, 5),
                            ("page_items", 30, 5, 100), ("feed_items", 30, 5, 100)):
        v = bn.setdefault(k, dflt)
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ConfigError(f"{where} {k} must be a whole number from {lo} to {hi}")
    for k, dflt in (("hotfix_words", ["Hotfix"]), ("article_hosts", ["news.blizzard.com"]),
                    ("image_hosts", ["bnetcmsus-a.akamaihd.net", "blz-contentstack-images.akamaized.net"])):
        v = bn.setdefault(k, dflt)
        if not isinstance(v, list) or len(v) > 10 or not all(isinstance(x, str) and 2 <= len(x) <= 80 for x in v):
            raise ConfigError(f"{where} {k} must be a list of up to 10 short strings")
    tz = bn.setdefault("timezone", r["community"]["default_timezone"])
    try:
        ZoneInfo(str(tz))
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"{where} timezone must be an IANA name like America/Los_Angeles") from None
    unknown = set(bn) - {"enabled", "channel_id", "news_url", "product_label", "check_minutes", "first_run_posts",
                         "page_items", "feed_items", "hotfix_words", "article_hosts", "image_hosts", "timezone",
                         "maintenance", "realm_status"}
    if unknown:
        raise ConfigError(f"{where} unknown setting(s): {', '.join(sorted(unknown))}")

    m = bn.setdefault("maintenance", {})
    where = "[blizzard_news.maintenance]"
    if not isinstance(m, dict):
        raise ConfigError(f"{where} must be a table")
    if not isinstance(m.setdefault("enabled", True), bool):
        raise ConfigError(f"{where} enabled must be true or false")
    for k, dflt in (("region", "us"), ("label", "Americas")):
        if not isinstance(m.setdefault(k, dflt), str) or not 1 <= len(m[k]) <= 30:
            raise ConfigError(f"{where} {k} must be 1 to 30 characters")
    if m.setdefault("weekday", "tue") not in WEEKDAYS:
        raise ConfigError(f"{where} weekday must be one of {', '.join(WEEKDAYS)}")
    if not isinstance(m.setdefault("start", "07:00"), str) or not HHMM.match(m["start"]):
        raise ConfigError(f"{where} start must be a 24-hour time like \"07:00\"")
    v = m.setdefault("minutes", 60)
    if isinstance(v, bool) or not isinstance(v, int) or not 15 <= v <= 720:
        raise ConfigError(f"{where} minutes must be a whole number from 15 to 720")
    try:
        ZoneInfo(str(m.setdefault("timezone", "America/Los_Angeles")))
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"{where} timezone must be an IANA name like America/Los_Angeles") from None
    db = m.setdefault("remind_day_before_at", "09:00")
    if not isinstance(db, str) or (db and not HHMM.match(db)):
        raise ConfigError(f"{where} remind_day_before_at must be a 24-hour time like \"09:00\", or \"\" for none")
    v = m.setdefault("remind_minutes_before", 30)
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 240:
        raise ConfigError(f"{where} remind_minutes_before must be 0 (none) to 240")
    sd = m.setdefault("skip_dates", [])
    if not isinstance(sd, list) or not all(isinstance(x, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", x) for x in sd):
        raise ConfigError(f"{where} skip_dates must be a list of dates like \"2026-12-29\"")
    su = m.setdefault("schedule_url", "https://us.support.blizzard.com/en/help/article/000358479")
    if not isinstance(su, str) or not re.match(r"^https://[a-z0-9.-]*blizzard\.com/", su):
        raise ConfigError(f"{where} schedule_url must be a https:// address on blizzard.com")
    if not isinstance(m.setdefault("read_schedule", True), bool):
        raise ConfigError(f"{where} read_schedule must be true or false")
    sa = m.setdefault("schedule_api_url", DEFAULT_SCHEDULE_API)
    if not isinstance(sa, str) or not re.match(r"^https://[a-z0-9.-]*\.blizzard\.com/", sa):
        raise ConfigError(f"{where} schedule_api_url must be a https:// address on blizzard.com")
    for k, dflt in (("schedule_game", "World of Warcraft: Forever"), ("schedule_tab", "Americas")):
        if not isinstance(m.setdefault(k, dflt), str) or not 1 <= len(m[k]) <= 80:
            raise ConfigError(f"{where} {k} must be 1 to 80 characters")
    v = m.setdefault("schedule_check_minutes", 60)
    if isinstance(v, bool) or not isinstance(v, int) or not 15 <= v <= 1440:
        raise ConfigError(f"{where} schedule_check_minutes must be a whole number from 15 to 1440")
    unknown = set(m) - {"enabled", "region", "label", "weekday", "start", "minutes", "timezone",
                        "remind_day_before_at", "remind_minutes_before", "skip_dates", "schedule_url",
                        "read_schedule", "schedule_api_url", "schedule_game", "schedule_tab",
                        "schedule_check_minutes"}
    if unknown:
        raise ConfigError(f"{where} unknown setting(s): {', '.join(sorted(unknown))}")

    rs = bn.setdefault("realm_status", {})
    where = "[blizzard_news.realm_status]"
    if not isinstance(rs, dict):
        raise ConfigError(f"{where} must be a table")
    if not isinstance(rs.setdefault("enabled", False), bool):
        raise ConfigError(f"{where} enabled must be true or false")
    eds = r["_editions"]
    rs.setdefault("edition", "forever" if "forever" in eds else next(iter(eds), ""))
    if rs["edition"] not in eds:
        raise ConfigError(f"{where} edition must be one of the [[editions]] keys: " + ", ".join(eds))
    rs.setdefault("region", eds[rs["edition"]].default_region)
    if rs["region"] not in eds[rs["edition"]].regions:
        raise ConfigError(f"{where} region must be one of {', '.join(eds[rs['edition']].regions)}")
    if not isinstance(rs.setdefault("label", "Americas"), str) or not 1 <= len(rs["label"]) <= 30:
        raise ConfigError(f"{where} label must be 1 to 30 characters")
    ids = rs.setdefault("connected_realm_ids", [])
    if not isinstance(ids, list) or len(ids) > 20 or not all(isinstance(x, int) and not isinstance(x, bool)
                                                             and x > 0 for x in ids):
        raise ConfigError(f"{where} connected_realm_ids must be a list of up to 20 numbers")
    v = rs.setdefault("check_minutes", 5)
    if isinstance(v, bool) or not isinstance(v, int) or not 2 <= v <= 60:
        raise ConfigError(f"{where} check_minutes must be a whole number from 2 to 60")
    if rs["enabled"]:
        if not ids:
            raise ConfigError(f"{where} needs connected_realm_ids when it's on")
        if not r["blizzard"].get("enabled"):
            raise ConfigError(f"{where} needs [blizzard] enabled = true: realm status comes from Blizzard's API")
        if not eds[rs["edition"]].namespace("dynamic", rs["region"]):
            raise ConfigError(f"{where} {eds[rs['edition']].name} has no dynamic_namespace")
    unknown = set(rs) - {"enabled", "edition", "region", "label", "connected_realm_ids", "check_minutes"}
    if unknown:
        raise ConfigError(f"{where} unknown setting(s): {', '.join(sorted(unknown))}")
