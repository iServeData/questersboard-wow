"""When the WoW package's own privacy, terms and help wording last changed, kept with a fingerprint.

Core's legal pages show the latest of core's date, these dates and [legal] effective_date, so a change to
the package's wording moves the page's Last updated date even when core's template doesn't change.
tests/test_legal_dates.py fails when a template below changes without a new date and fingerprint here:
run `python -m questersboard_wow.legal_dates` for the new fingerprints.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"

# slot -> template file. Every slot on a page counts toward that page's date.
SLOT_TEMPLATES = {
    "privacy_character_fields": "_privacy_character_fields.html",
    "privacy_keep": "_privacy_keep.html",
    "privacy_others": "_privacy_others.html",
    "privacy_retention": "_privacy_retention.html",
    "privacy_changes": "_privacy_changes.html",
    "terms_affiliation": "_terms_affiliation.html",
    "help_character_fields": "_help_character_fields.html",
    "help_characters": "_help_characters.html",
    "help_sections": "_help_sections.html",
}

# page: (last updated, sha256 of that page's templates in slot order). Help has no date on the page.
PAGES = {
    # 2026-12-08: Completed quests and Compare (the completed list follows Progress sharing; zones are cached game data)
    # 2026-12-11: Draft from my log (fills empty story boxes from the writer's own log, in the browser, until Save)
    # 2026-12-15: several logs per story, re-imports add only new entries, Draft puts your notes in The story
    "privacy": ("2026-12-15", "037d084b3181b83b976afc5d20dfb86cb6262cff78ee17b49f97e178ddcc579d"),
    "terms": ("2026-11-16", "f372a7ace1a830d05f9d4050da6580ff4c5f2f82a41cac69744040c17efee2f6"),
}


def templates_for(page: str) -> list[str]:
    return [t for slot, t in SLOT_TEMPLATES.items() if slot.split("_", 1)[0] == page]


def fingerprint(page: str) -> str:
    h = hashlib.sha256()
    for t in templates_for(page):
        h.update(t.encode() + b"\0" + (TEMPLATES / t).read_bytes() + b"\0")
    return h.hexdigest()


def legal_dates() -> dict[str, str]:
    return {page: date for page, (date, _sha) in PAGES.items()}


if __name__ == "__main__":
    for name in PAGES:
        print(f"{name}: {fingerprint(name)}")
