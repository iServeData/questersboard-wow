"""[addon_page] settings: the Adventure Chronicler download page and its daily version card (moved from core
config)."""

from __future__ import annotations

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from questersboard.config import HHMM, ConfigError, _snowflake

# [addon_page] applies without a restart, like the core sections in LIVE_SECTIONS.
LIVE = ("addon_page",)


def _https(v: str) -> bool:
    return (v.startswith("https://") and len(v) <= 500 and not any(c in v for c in " \"'<>\\`")
            and not any(ord(c) < 32 for c in v))


# Where a standard install keeps WoW Forever's add-ons, shown in the add-on page's install steps.
ADDONS_PATH_WINDOWS = r"C:\Program Files (x86)\World of Warcraft\_forever_\Interface\AddOns"
ADDONS_PATH_MAC = "/Applications/World of Warcraft/_forever_/Interface/AddOns"


def _addon_page(r: dict) -> None:
    """[addon_page]: a public page to download the Adventure Chronicler add-on, with its changelog below.
    Off by default; the add-on's name is provisional, so turn it on only when that is settled."""
    ap = r.setdefault("addon_page", {})
    if not isinstance(ap, dict):
        raise ConfigError("[addon_page] must be a table")
    if not isinstance(ap.setdefault("enabled", False), bool):
        raise ConfigError("[addon_page] enabled must be true or false")
    texts = {"name": ("Adventure Chronicler", 60), "summary": ("", 600), "version": ("", 40),
             "download_url": ("", 500), "download_name": ("", 120), "download_size": ("", 40), "sha256": ("", 64),
             "source_url": ("", 500), "game_versions": ("", 200), "notice": ("", 600), "changelog_file": ("", 500),
             "addons_path_windows": (ADDONS_PATH_WINDOWS, 200), "addons_path_mac": (ADDONS_PATH_MAC, 200)}
    for k, (dflt, n) in texts.items():
        v = ap.setdefault(k, dflt)
        if not isinstance(v, str) or len(v) > n:
            raise ConfigError(f"[addon_page] {k} must be text of up to {n} characters")
    for k in ("download_url", "source_url"):
        if ap[k] and not _https(ap[k]):
            raise ConfigError(f"[addon_page] {k} must be an https:// address")
    if ap["sha256"] and not re.fullmatch(r"[0-9a-f]{64}", ap["sha256"]):
        raise ConfigError("[addon_page] sha256 must be 64 lowercase hex characters (or \"\")")
    if ap["download_name"] and not re.fullmatch(r"[a-z0-9._-]{1,120}", ap["download_name"]):
        raise ConfigError("[addon_page] download_name must be a lowercase file name")
    if ap["changelog_file"] and not ap["changelog_file"].endswith(".toml"):
        raise ConfigError("[addon_page] changelog_file must be the add-on's changelog.toml (or \"\")")
    if ap["enabled"] and not (ap["version"].strip() and ap["download_url"] and ap["name"].strip()):
        raise ConfigError("[addon_page] needs name, version and download_url when enabled")
    unknown = set(ap) - {"enabled", "announce", *texts}
    if unknown:
        raise ConfigError(f"[addon_page] unknown setting {sorted(unknown)[0]!r}")
    _addon_announce(ap)


ADDON_VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")


def _addon_announce(ap: dict) -> None:
    """[addon_page.announce]: once a day, one card in a Discord channel when [addon_page] version is newer
    than the last version posted there. Off by default."""
    an = ap.setdefault("announce", {})
    where = "[addon_page.announce]"
    if not isinstance(an, dict):
        raise ConfigError(f"{where} must be a table")
    for k, dflt in (("enabled", False), ("first_post", True)):
        if not isinstance(an.setdefault(k, dflt), bool):
            raise ConfigError(f"{where} {k} must be true or false")
    an["channel_id"] = _snowflake(an.setdefault("channel_id", ""), f"{where} channel_id")
    if not isinstance(an.setdefault("time", "07:00"), str) or not HHMM.match(an["time"]):
        raise ConfigError(f"{where} time must be a 24-hour time like \"07:00\"")
    tz = an.setdefault("timezone", "UTC")
    try:
        ZoneInfo(str(tz))
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"{where} timezone must be an IANA name like UTC or America/Los_Angeles") from None
    v = an.setdefault("max_lines", 8)
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 25:
        raise ConfigError(f"{where} max_lines must be a whole number from 1 to 25")
    unknown = set(an) - {"enabled", "channel_id", "time", "timezone", "first_post", "max_lines"}
    if unknown:
        raise ConfigError(f"{where} unknown setting {sorted(unknown)[0]!r}")
    if an["enabled"]:
        if not an["channel_id"]:
            raise ConfigError(f"{where} needs channel_id when enabled")
        if not ap["enabled"]:
            raise ConfigError(f"{where} needs [addon_page] enabled: the card links to the add-on page")
        if not ADDON_VERSION.fullmatch(ap["version"].strip()):
            raise ConfigError(f"{where} needs [addon_page] version as X.Y.Z (e.g. \"0.3.8\") when enabled")
