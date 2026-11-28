"""[adventure_import] settings: importing Adventure Chronicler exports into private story drafts (moved from
core config)."""

from __future__ import annotations

from questersboard.config import KEY, ConfigError

# [adventure_import] applies without a restart.
LIVE = ("adventure_import",)

# [adventure_import]: export schema versions this site understands, and the external "Look it up" link kinds.
ADVENTURE_SCHEMA_VERSIONS = (1, 2)
ADVENTURE_LINKS = ("quest_link", "encounter_link", "item_link")
ADVENTURE_LOOKUP = ("lookup_enabled", "lookup_edition", "lookup_region", "lookup_quests", "lookup_items",
                    "lookup_fallbacks", "max_items_per_lookup")


def _adventure_import(r: dict) -> None:
    """[adventure_import]: importing Adventure Chronicler exports into private story drafts. Off by default."""
    ai = r.setdefault("adventure_import", {})
    if not isinstance(ai, dict):
        raise ConfigError("[adventure_import] must be a table")
    if not isinstance(ai.setdefault("enabled", False), bool):
        raise ConfigError("[adventure_import] enabled must be true or false")
    mb = ai.setdefault("max_bytes", 524288)
    if not isinstance(mb, int) or isinstance(mb, bool) or not 4096 <= mb <= 1048576:
        raise ConfigError("[adventure_import] max_bytes must be a whole number from 4096 to 1048576")
    sv = ai.setdefault("schema_versions", [1, 2])
    if (not isinstance(sv, list) or not sv or len(sv) != len(set(map(repr, sv)))
            or any(isinstance(v, bool) or v not in ADVENTURE_SCHEMA_VERSIONS for v in sv)):
        raise ConfigError(f"[adventure_import] schema_versions must list versions from {list(ADVENTURE_SCHEMA_VERSIONS)}")
    for k in ADVENTURE_LINKS:
        v = ai.setdefault(k, "")
        if not isinstance(v, str):
            raise ConfigError(f"[adventure_import] {k} must be text")
        if v and (not v.startswith("https://") or v.count("{id}") != 1 or len(v) > 300
                  or any(c in v for c in " \"'<>\\`") or any(ord(c) < 32 for c in v)
                  or "{" in v.replace("{id}", "") or "}" in v.replace("{id}", "")):
            raise ConfigError(f"[adventure_import] {k} must be an https:// address containing {{id}} exactly once")
    # Look up: quest and item details from Blizzard's game data, on request, shown apart from the log.
    for k, dflt in (("lookup_enabled", False), ("lookup_quests", True), ("lookup_items", True)):
        if not isinstance(ai.setdefault(k, dflt), bool):
            raise ConfigError(f"[adventure_import] {k} must be true or false")
    for k, dflt in (("lookup_edition", "forever"), ("lookup_region", "us")):
        v = ai.setdefault(k, dflt)
        if not isinstance(v, str) or not v or len(v) > 40 or not KEY.match(v):
            raise ConfigError(f"[adventure_import] {k} must be a short key, e.g. {dflt!r}")
    fb = ai.setdefault("lookup_fallbacks", [])
    if not isinstance(fb, list) or len(fb) > 4 or not all(isinstance(k, str) for k in fb) or len(set(fb)) != len(fb):
        raise ConfigError("[adventure_import] lookup_fallbacks must list up to 4 other [[editions]] keys")
    mi = ai.setdefault("max_items_per_lookup", 10)
    if not isinstance(mi, int) or isinstance(mi, bool) or not 1 <= mi <= 25:
        raise ConfigError("[adventure_import] max_items_per_lookup must be a whole number from 1 to 25")
    unknown = set(ai) - {"enabled", "max_bytes", "schema_versions", *ADVENTURE_LINKS, *ADVENTURE_LOOKUP}
    if unknown:
        raise ConfigError(f"[adventure_import] unknown setting {sorted(unknown)[0]!r}")
    _lookup_editions(ai, r["_editions"])


def _lookup_editions(ai: dict, eds: dict) -> None:
    """The Look up editions and region must be [[editions]] keys (checked once the editions are known)."""
    lk = [ai["lookup_edition"], *ai["lookup_fallbacks"]]
    if ai["lookup_enabled"] or ai["lookup_edition"] != "forever" or ai["lookup_fallbacks"]:
        bad = [k for k in lk if k not in eds]
        if bad:
            raise ConfigError(f"[adventure_import] lookup edition {bad[0]!r} isn't an [[editions]] key")
        if ai["lookup_edition"] in ai["lookup_fallbacks"]:
            raise ConfigError("[adventure_import] lookup_fallbacks can't include lookup_edition")
        if ai["lookup_enabled"] and ai["lookup_region"] not in eds[ai["lookup_edition"]].regions:
            raise ConfigError(f"[adventure_import] lookup_region {ai['lookup_region']!r} isn't one of "
                              f"{ai['lookup_edition']}'s regions")
