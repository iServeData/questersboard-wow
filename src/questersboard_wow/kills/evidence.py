"""Dungeon clears from Blizzard's boss kill counts, offered to core's progression (package interface 1.4)."""

from __future__ import annotations

from questersboard.packs import ClearEvidence

from . import domain as kills


class BlizzardClears(ClearEvidence):
    key = "blizzard"
    label = "Blizzard"
    none_yet = "Blizzard counts a boss kill for one of your Battle.net-verified characters"
    how = ("Clears come from guild events where you were marked attended, and from Blizzard's boss kill counts "
           "for your Battle.net-verified characters, checked at each refresh. Blizzard keeps only the latest kill "
           "date, so two runs between refreshes share one date. Blizzard clears count for dungeon levels and "
           "achievements, not for XP.")
    counted = "Blizzard counted a dungeon clear for you."
    review_kind = kills.REVIEW_KIND
    guide_from = "for Battle.net-verified characters, from Blizzard"

    def on(self, cfg) -> bool:
        return kills.on(cfg)

    def per_character(self, s, member_id):
        return kills.per_character(s, member_id)

    def event_characters(self, s, member_id, event_ids):
        return kills.event_characters(s, member_id, event_ids)

    def seen_at_event(self, s, event_id):
        return kills.seen_at_event(s, event_id)

    def review_members(self, s, ref):
        return kills.review_members(s, ref)
