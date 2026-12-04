"""WoW's own wording for core pages: achievements that count Blizzard's data or Battle.net checks, and
the character name rule."""

import re

# Blizzard's rule: letters only (accents are fine), 2 to 24; WoW: Forever names have two parts.
NAME_RE = re.compile(r"^[^\W\d_][^\W\d_' -]{1,23}(?: [^\W\d_][^\W\d_'-]{1,23})?$", re.UNICODE)
NAME_RULE = ("WoW character names are letters only: Blizzard doesn't allow numbers, symbols or spaces "
             "(accents like ñ or ö are fine). Enter the name exactly as it is in game. WoW: Forever names "
             "have two parts, so type both with a space between, e.g. \"Zanra Stormhide\".")


def name_problem(name: str) -> str | None:
    return None if NAME_RE.match(name or "") else NAME_RULE


ACHIEVEMENTS = {
    "seal_battlenet": {"name": "Seal of Battle.net", "rule": "Verify characters through Battle.net."},
    "dungeon_delver": {"rule": "Clear different dungeons, at guild events or as Blizzard shows for Battle.net-verified "
                               "characters. A dungeon with wings counts once every wing is cleared. Legendary means "
                               "every dungeon in the edition."},
    "group:dungeons": {"sub": "One per dungeon, from clears at guild events or Blizzard's boss kills for "
                              "Battle.net-verified characters. A dungeon with wings is cleared once every wing is; "
                              "clearing it again raises its level"},
}


# Hint cards beside Plan an event's sections. They only explain this form.
FORM_HINTS = {
    "event": {
        "game": ("Who can join", "Edition, ruleset and faction decide which characters can sign up. Members only "
                                 "see their characters that fit."),
        "what": ("What you're running", "Type, dungeons and levels show on the Discord post. Levels also limit "
                                        "which characters can join."),
        "signups": ("Spots and roles", "Open confirms a spot when someone joins; Approval lets hosts choose. Guides "
                                       "are extra spots for members who have cleared the dungeon."),
    },
}
