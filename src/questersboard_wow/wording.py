"""WoW's own wording for core pages: achievements that count Blizzard's data or Battle.net checks."""

ACHIEVEMENTS = {
    "seal_battlenet": {"name": "Seal of Battle.net", "rule": "Verify characters through Battle.net."},
    "dungeon_delver": {"rule": "Clear different dungeons, at guild events or as Blizzard shows for Battle.net-verified "
                               "characters. A dungeon with wings counts once every wing is cleared. Legendary means "
                               "every dungeon in the edition."},
    "group:dungeons": {"sub": "One per dungeon, from clears at guild events or Blizzard's boss kills for "
                              "Battle.net-verified characters. A dungeon with wings is cleared once every wing is; "
                              "clearing it again raises its level"},
}
