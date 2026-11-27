"""[item_links] settings: item cards for names in [brackets] (moved from core config)."""

from __future__ import annotations

from questersboard.config import ConfigError, _positive, _snowflake, _snowflakes


def _item_links(r: dict) -> None:
    """[item_links]: item cards for names in [brackets] in chosen channels, posted through a webhook.
    Off by default; turning it on needs the Message Content intent and a restart."""
    il = r.setdefault("item_links", {})
    for k, dflt in (("enabled", False), ("say_not_found", True), ("ignore_bots", False)):
        if not isinstance(il.setdefault(k, dflt), bool):
            raise ConfigError(f"[item_links] {k} must be true or false")
    il["watch_channels"] = _snowflakes(il.setdefault("watch_channels", []), "[item_links] watch_channels")
    il["post_channel"] = _snowflake(il.setdefault("post_channel", ""), "[item_links] post_channel")
    eds = r["_editions"]
    il.setdefault("edition", next(iter(eds), ""))
    if il["edition"] not in eds:
        raise ConfigError("[item_links] edition must be one of the [[editions]] keys: " + ", ".join(eds))
    ed = eds[il["edition"]]
    il.setdefault("region", ed.default_region)
    if il["region"] not in ed.regions:
        raise ConfigError(f"[item_links] region must be one of {', '.join(ed.regions)} for {ed.name}")
    for k, dflt, lo, hi in (("max_per_message", 5, 1, 10), ("cooldown_minutes", 10, 0, 1440),
                            ("search_pages", 10, 1, 25)):
        _positive(il.setdefault(k, dflt), f"[item_links] {k}", lo)
        if il[k] > hi:
            raise ConfigError(f"[item_links] {k} must be {lo} to {hi}")
    name = il.setdefault("webhook_name", "QuestersBoard Items")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or \
            any(w in name.lower() for w in ("discord", "clyde")):
        raise ConfigError("[item_links] webhook_name must be 1 to 80 characters and can't contain "
                          "\"discord\" or \"clyde\" (Discord refuses those)")
    av = il.setdefault("avatar_url", "")
    if not isinstance(av, str) or (av and (not av.startswith("https://") or len(av) > 300)):
        raise ConfigError("[item_links] avatar_url must be empty (the bot's own picture) or an https:// address")
    fb = il.setdefault("fallbacks", [k for k in ("classic_era",) if k in eds and k != il["edition"]])
    if not isinstance(fb, list) or len(fb) > 4 or len(set(fb)) != len(fb) or il["edition"] in fb or \
            any(k not in eds for k in fb):
        raise ConfigError("[item_links] fallbacks must list up to 4 other [[editions]] keys, searched in order "
                          "when the main edition has no item of that name")
    labels = {"forever": "WoW: Forever", "classic_era": "WoW Classic Era", "retail": "WoW",
              **il.setdefault("source_labels", {})}
    if not all(isinstance(v, str) and 1 <= len(v) <= 40 for v in labels.values()):
        raise ConfigError("[item_links] source_labels must map edition keys to short names (1 to 40 characters)")
    il["source_labels"] = labels
    for k, dflt in (("footer_text", "Source: Blizzard · {source} API"),
                    ("footer_fallback_text", "Source: Blizzard · {source} API (not in {main} yet; may differ)")):
        v = il.setdefault(k, dflt)
        if not isinstance(v, str) or "{source}" not in v or not 8 <= len(v) <= 200:
            raise ConfigError(f"[item_links] {k} must be 8 to 200 characters and contain {{source}}")
    nf = il.setdefault("not_found_text", "No item called **{name}** found in Blizzard's public game data.")
    if not isinstance(nf, str) or "{name}" not in nf or not 8 <= len(nf) <= 200:
        raise ConfigError("[item_links] not_found_text must be 8 to 200 characters and contain {name}")
    profs = {"Alchemy": ["Recipe"], "Blacksmithing": ["Plans"], "Cooking": ["Recipe"], "Enchanting": ["Formula"],
             "Engineering": ["Schematic"], "First Aid": ["Manual"], "Leatherworking": ["Pattern"],
             "Tailoring": ["Pattern"], "Jewelcrafting": ["Design"], "Inscription": ["Technique"], "Mining": [],
             **il.setdefault("professions", {})}
    if not all(isinstance(k, str) and 2 <= len(k) <= 30 and ":" not in k and isinstance(v, list) and len(v) <= 4
               and all(isinstance(x, str) and 2 <= len(x) <= 30 for x in v) for k, v in profs.items()):
        raise ConfigError("[item_links] professions must map profession names (as in the game's links, e.g. "
                          "\"Leatherworking\") to lists of recipe-item prefixes (e.g. [\"Pattern\"])")
    il["professions"] = profs
    ct = il.setdefault("crafted_text", "Crafted with {profession}")
    if not isinstance(ct, str) or "{profession}" not in ct or not 8 <= len(ct) <= 100:
        raise ConfigError("[item_links] crafted_text must be 8 to 100 characters and contain {profession}")
    if il["enabled"]:
        if not il["watch_channels"]:
            raise ConfigError("[item_links] watch_channels must list at least one channel when item links are on")
        if not r["blizzard"].get("enabled"):
            raise ConfigError("[item_links] needs [blizzard] enabled = true: item details come from Blizzard")
        for k in [il["edition"], *fb]:
            e = eds[k]
            if not e.namespace("static", il["region"] if il["region"] in e.regions else e.default_region):
                raise ConfigError(f"[item_links] {e.name} has no static_namespace, so items can't be looked up")
    unknown = set(il) - {"enabled", "watch_channels", "post_channel", "edition", "region", "max_per_message",
                         "cooldown_minutes", "search_pages", "say_not_found", "ignore_bots", "webhook_name",
                         "avatar_url", "not_found_text", "fallbacks", "source_labels",
                         "footer_text", "footer_fallback_text", "professions", "crafted_text"}
    if unknown:
        raise ConfigError(f"[item_links] unknown setting(s): {', '.join(sorted(unknown))}")
