"""The [blizzard] settings and the Blizzard side of each [[editions]] entry.

Core reads an edition's general fields (realms, rulesets, regions, factions, levels, difficulties); this
package turns each one into a WowEdition with Blizzard's API namespaces, what Blizzard serves for it, and the
tooltip and character page details.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Any

from questersboard.config import ConfigError, Edition, _positive, _req

# [blizzard] auto_refresh_hours: 0 = off; otherwise the hours must divide the day so runs line up with midnight.
AUTO_REFRESH_HOURS = (0, 1, 2, 3, 4, 6, 8, 12, 24)
API_STATUSES = ("verified", "unverified", "unsupported")
API_CAPS = ("reference", "character", "quests", "locations", "ownership")


@dataclass(frozen=True)
class WowEdition(Edition):
    static_namespace: str = ""
    dynamic_namespace: str = ""
    profile_namespace: str = ""
    ruleset_realm_slugs: dict[str, str] = field(default_factory=dict)
    api_status: dict[str, str] = field(default_factory=dict)
    # Realmless editions: Blizzard's numeric ruleset IDs mapped to QuestersBoard ruleset keys
    # (Battle.net sync reads a character's ruleset as an ID or a name).
    ruleset_api_ids: dict[str, int] = field(default_factory=dict)
    # Optional plain links from item and talent tooltips to a database site, e.g.
    # "https://www.example.org/item={id}". Empty = no link. Links only: no third-party script.
    item_link_template: str = ""
    spell_link_template: str = ""
    # The weapon row under the gear columns, left to right; every listed slot is always shown (empty
    # ones too) so every character's panel has the same shape. Retail has no ranged or ammo slot.
    gear_bottom_slots: tuple[str, ...] = ("MAIN_HAND", "OFF_HAND", "RANGED")
    # Classic-style talent trees (one grid per specialization) drawn from Blizzard's talent-tree pages;
    # the number of columns in each tree, or 0 to keep the plain talent list.
    talent_tree_columns: int = 0

    def item_link(self, item_id) -> str:
        return self.item_link_template.replace("{id}", str(int(item_id))) if self.item_link_template and \
            isinstance(item_id, int) else ""

    def spell_link(self, spell_id) -> str:
        return self.spell_link_template.replace("{id}", str(int(spell_id))) if self.spell_link_template and \
            isinstance(spell_id, int) else ""

    def namespace(self, kind: str, region: str) -> str | None:
        tpl = {"static": self.static_namespace, "dynamic": self.dynamic_namespace,
               "profile": self.profile_namespace}[kind]
        if not tpl:
            return None
        return tpl.replace("{region}", region)

    def capability(self, cap: str) -> str:
        return self.api_status.get(cap, "unsupported")


def _blizzard(r: dict) -> None:
    if not isinstance(r.get("blizzard"), dict):
        raise ConfigError("[blizzard] section is missing")
    bz = r["blizzard"]
    _req(bz, "enabled", bool, "blizzard")
    _positive(bz.get("max_retries", 3), "[blizzard] max_retries", 0)
    _positive(bz.get("battlenet_import_minutes", 60), "[blizzard] battlenet_import_minutes")
    ttl = _positive(bz.get("data_ttl_days", 30), "[blizzard] data_ttl_days")
    if ttl > 30:
        raise ConfigError("[blizzard] data_ttl_days can't be more than 30 (Blizzard's API terms)")
    if bz.get("battlenet_import_minutes", 60) > ttl * 24 * 60:
        raise ConfigError("[blizzard] battlenet_import_minutes must fit within data_ttl_days")
    _positive(bz.get("battlenet_profile_lookups", 25), "[blizzard] battlenet_profile_lookups", 0)
    if not isinstance(bz.get("detail_icons", True), bool):
        raise ConfigError("[blizzard] detail_icons must be true or false")
    _positive(bz.get("icon_lookups", 120), "[blizzard] icon_lookups", 0)
    if _positive(bz.get("recipe_lookups", 80), "[blizzard] recipe_lookups", 0) > 500:
        raise ConfigError("[blizzard] recipe_lookups must be 500 or less")
    if _positive(bz.get("quest_zone_lookups", 50), "[blizzard] quest_zone_lookups", 0) > 200:
        raise ConfigError("[blizzard] quest_zone_lookups must be 200 or less")
    if not 5 <= _positive(bz.get("quest_zone_pause_seconds", 20), "[blizzard] quest_zone_pause_seconds") <= 600:
        raise ConfigError("[blizzard] quest_zone_pause_seconds must be 5 to 600")
    if _positive(bz.get("refresh_all_max", 10), "[blizzard] refresh_all_max") > 50:
        raise ConfigError("[blizzard] refresh_all_max must be 50 or less")
    arh = bz.get("auto_refresh_hours", 4)
    if isinstance(arh, bool) or arh not in AUTO_REFRESH_HOURS:
        raise ConfigError("[blizzard] auto_refresh_hours must be 0 (off) or one of 1, 2, 3, 4, 6, 8, 12, 24 "
                          "(runs start at midnight server time, so the hours must divide the day)")
    if bz.get("picker_default_share", "guild") not in ("private", "guild", "members"):
        raise ConfigError('[blizzard] picker_default_share must be "private", "guild" or "members"')
    rl = bz.get("region_labels", {})
    if not isinstance(rl, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                           for k, v in rl.items()):
        raise ConfigError("[blizzard] region_labels must map region keys to names, e.g. { us = \"Americas\" }")
    _positive(bz.get("icon_cache_entries", 2000), "[blizzard] icon_cache_entries", 0)
    if _positive(bz.setdefault("craft_cards_max", 6), "[blizzard] craft_cards_max", 0) > 24:
        raise ConfigError("[blizzard] craft_cards_max must be 24 or less")
    if _positive(bz.get("known_recipes_max", 500), "[blizzard] known_recipes_max", 0) > 2000:
        raise ConfigError("[blizzard] known_recipes_max must be 2000 or less")
    pause = bz.get("operator_refresh_pause_seconds", 1)
    if isinstance(pause, bool) or not isinstance(pause, (int, float)) or not 0 <= pause <= 10:
        raise ConfigError("[blizzard] operator_refresh_pause_seconds must be a number from 0 to 10")
    ich = bz.get("icon_cache_hours", 12)
    if not isinstance(ich, (int, float)) or isinstance(ich, bool) or not 0 <= ich <= 24:
        raise ConfigError("[blizzard] icon_cache_hours must be between 0 and 24")
    hosts = bz.get("render_image_hosts", ["render.worldofwarcraft.com"])
    if not isinstance(hosts, list) or not all(isinstance(h, str) and re.fullmatch(r"[a-z0-9.-]{3,100}", h)
                                              for h in hosts):
        raise ConfigError("[blizzard] render_image_hosts must be a list of host names")


def _editions(r: dict) -> None:
    """Rebuild each core edition as a WowEdition, checking its Blizzard settings."""
    base = [f.name for f in fields(Edition)]
    out = {}
    for i, e in enumerate(r["editions"]):
        where = f"editions[{i}]"
        ed = r["_editions"][e["key"]]
        rulesets = ed.rulesets
        status = dict(e.get("api_status", {}))
        for cap in API_CAPS:
            status.setdefault(cap, "unsupported")
            if status[cap] not in API_STATUSES:
                raise ConfigError(f"{where} api_status.{cap} must be one of {API_STATUSES}")
        for kind in ("static_namespace", "dynamic_namespace", "profile_namespace"):
            ns = e.get(kind, "")
            if ns and ("{region}" not in ns or not re.match(r"^[a-z0-9{}._-]+$", ns)):
                raise ConfigError(f"{where} {kind} must be a template containing {{region}}")
            if ns.startswith(("static-classic-ptr", "profile-classic-ptr")) or "-ptr" in ns:
                raise ConfigError(f"{where} {kind}: PTR namespaces are not allowed in production config")
        out[ed.key] = WowEdition(
            **{k: getattr(ed, k) for k in base},
            static_namespace=e.get("static_namespace", ""), dynamic_namespace=e.get("dynamic_namespace", ""),
            profile_namespace=e.get("profile_namespace", ""),
            ruleset_realm_slugs=dict(e.get("ruleset_realm_slugs", {})), api_status=status,
            ruleset_api_ids=_ruleset_ids(e.get("ruleset_api_ids", {}), rulesets, where),
            item_link_template=_link_template(e.get("item_link_template", ""), f"{where} item_link_template"),
            spell_link_template=_link_template(e.get("spell_link_template", ""), f"{where} spell_link_template"),
            gear_bottom_slots=_gear_slots(e.get("gear_bottom_slots", ["MAIN_HAND", "OFF_HAND", "RANGED"]),
                                          f"{where} gear_bottom_slots"),
            talent_tree_columns=_tree_columns(e.get("talent_tree_columns", 0), f"{where} talent_tree_columns"))
    r["_editions"] = out


def _ruleset_ids(v, rulesets, where) -> dict[str, int]:
    if not isinstance(v, dict):
        raise ConfigError(f"{where} ruleset_api_ids must be a table like {{ pvp = 1 }}")
    out = {}
    for k, n in v.items():
        if k not in rulesets:
            raise ConfigError(f"{where} ruleset_api_ids.{k} isn't one of this edition's rulesets")
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise ConfigError(f"{where} ruleset_api_ids.{k} must be a positive number")
        out[str(k)] = n
    return out


def _link_template(v: Any, where: str) -> str:
    if v in ("", None):
        return ""
    if not isinstance(v, str) or not re.fullmatch(r"https://[a-z0-9.-]+/[A-Za-z0-9/_.=?&-]*\{id\}[A-Za-z0-9/_.=?&-]*", v) \
            or len(v) > 200:
        raise ConfigError(f"{where} must be an https:// address containing {{id}}")
    return v


def _tree_columns(v: Any, where: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not (v == 0 or 2 <= v <= 8):
        raise ConfigError(f"{where} must be 0 (plain talent list) or 2 to 8 columns")
    return v


def _gear_slots(v: Any, where: str) -> tuple[str, ...]:
    if not isinstance(v, list) or not 1 <= len(v) <= 6 or len(set(v)) != len(v) or \
            not all(isinstance(x, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,23}", x) for x in v):
        raise ConfigError(f"{where} must list 1 to 6 different Blizzard slot types, e.g. [\"MAIN_HAND\", \"OFF_HAND\"]")
    return tuple(v)
