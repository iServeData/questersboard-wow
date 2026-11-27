"""Dungeon clears from Blizzard's boss kill counts, offered to core's progression (package interface 1.3)."""

from __future__ import annotations

from questersboard.packs import ClearEvidence

from . import domain as kills


class BlizzardClears(ClearEvidence):
    key = "blizzard"

    def on(self, cfg) -> bool:
        return kills.on(cfg)

    def per_character(self, s, member_id):
        return kills.per_character(s, member_id)

    def event_characters(self, s, member_id, event_ids):
        return kills.event_characters(s, member_id, event_ids)

    def seen_at_event(self, s, event_id):
        return kills.seen_at_event(s, event_id)
