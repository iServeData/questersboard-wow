"""Keeping Blizzard's data no longer than their API terms allow (the worker's daily housekeeping)."""

from __future__ import annotations

from sqlalchemy import text


def blizzard_ttl(s, cfg) -> None:
    """Blizzard's API terms: data from their API is kept no longer than 30 days.
    - Battle.net character lists are only needed while the member picks characters to add, so they go
      once battlenet_import_minutes has passed.
    - A Blizzard check (api_matched / ownership_verified) not refreshed within data_ttl_days is
      cleared: the character stays on the roster as the member entered it, marked self-reported,
      until they sync or check again.
    - Cached API responses older than data_ttl_days are deleted whatever their cache time.
    - Imported character details (character_profiles) older than data_ttl_days are deleted.
    - Boss kill counts (blizzard_kill_counts) not read again within data_ttl_days are deleted."""
    bz = cfg["blizzard"]
    days = min(int(bz.get("data_ttl_days", 30)), 30)
    s.execute(text("DELETE FROM battlenet_links WHERE linked_at < now() - make_interval(mins => :m)"),
              {"m": int(bz.get("battlenet_import_minutes", 60))})
    s.execute(text(
        "UPDATE characters SET verification = 'self_reported', api_external_id = NULL, api_namespace = NULL, "
        "api_refreshed_at = NULL, updated_at = now() WHERE verification <> 'self_reported' "
        "AND (api_refreshed_at IS NULL OR api_refreshed_at < now() - make_interval(days => :d))"), {"d": days})
    s.execute(text("DELETE FROM api_cache WHERE fetched_at < now() - make_interval(days => :d)"), {"d": days})
    s.execute(text("DELETE FROM api_cache WHERE expires_at < now() - make_interval(days => :d)"),
              {"d": cfg["retention"]["api_cache_days"]})          # [retention] api_cache_days, once expired
    s.execute(text("DELETE FROM character_profiles WHERE fetched_at < now() - make_interval(days => :d)"),
              {"d": days})
    if s.scalar(text("SELECT to_regclass('blizzard_kill_counts') IS NOT NULL")):
        s.execute(text("DELETE FROM blizzard_kill_counts WHERE updated_at < now() - make_interval(days => :d)"),
                  {"d": days})
