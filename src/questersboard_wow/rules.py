"""WoW's own character and event fields and who can join an event (packs.GameRules). Core stores what
these return in its columns and never reads their meaning; the wording and checks are the same as before
the split."""

from __future__ import annotations

import re

from questersboard.domain import options as catalog
from questersboard.domain.errors import Invalid
from questersboard.packs import GameRules

REALM_RE = re.compile(r"^[a-z0-9-]{2,64}$")


class WowRules(GameRules):
    def character_fields(self, s, cfg, ed, data):
        region = data.get("region") or ed.default_region
        if region not in ed.regions:
            raise Invalid(f"{ed.name} supports regions: {', '.join(ed.regions)}")
        out = dict(region=region)
        if ed.uses_realms:
            realm = (data.get("realm_slug") or "").strip().lower()
            if not REALM_RE.match(realm):
                raise Invalid(f"{ed.name} characters need a realm.")
            out["realm_slug"], out["realm_name"], out["ruleset"] = realm, (data.get("realm_name") or realm)[:64], None
        else:
            # Realmless edition (WoW: Forever): no realm at all, ruleset instead.
            if data.get("realm_slug"):
                raise Invalid(f"{ed.name} has no realms; choose a ruleset instead.")
            rs = data.get("ruleset") or ed.default_ruleset
            if rs not in ed.rulesets:
                raise Invalid(f"Ruleset must be one of: {', '.join(ed.rulesets)}")
            out["ruleset"], out["realm_slug"], out["realm_name"] = rs, None, None
        faction = data.get("faction") or ed.default_faction
        if faction not in ed.factions:
            raise Invalid("Unknown faction")
        race_text, class_text = (data.get("race_key") or "").strip(), (data.get("class_key") or "").strip()
        if not race_text or not class_text:
            raise Invalid("Race and class are required.")
        if len(race_text) > 48 or len(class_text) > 48:
            raise Invalid("Race and class must be 48 characters or fewer.")
        # Catalog entries are suggestions: anything typed is accepted, except a pairing the
        # catalog positively rules out (a known race on the wrong faction, or a known race
        # with a known class it cannot be).
        race_o = catalog.resolve(s, ed.key, "race", race_text, faction)
        class_o = catalog.resolve(s, ed.key, "class", class_text)
        if race_o is None:
            other = catalog.resolve(s, ed.key, "race", race_text)
            if other is not None and other.parent_key != faction:
                art = "an" if other.parent_key[:1] in "aeiou" else "a"
                raise Invalid(f"{other.label} is {art} {other.parent_key.title()} race in {ed.name}. "
                              f"Switch the faction to {other.parent_key.title()}, or pick a {faction.title()} race.")
        race = race_o.key if race_o else catalog._norm(race_text)
        klass = class_o.key if class_o else catalog._norm(class_text)
        if not race or not klass:
            raise Invalid("Race and class need at least one letter or number.")
        if race_o is not None and class_o is not None:
            allowed = catalog.race_class_allowed(s, ed.key, faction, race, klass)
            if allowed is False:
                m = catalog.race_class_map(s, ed.key)
                keys = next((r["classes"] for r in m["factions"].get(faction, []) if r["key"] == race), [])
                ok = [m["classes"].get(k, k.title()) for k in keys]
                raise Invalid(f"{race_o.label} can't be a {class_o.label} in {ed.name}. "
                              f"{race_o.label} classes: {', '.join(ok) or 'none listed'}.")
        base = super().character_fields(s, cfg, ed, data)      # level and spec
        out.update(faction=faction, race_key=race, class_key=klass, level=base["level"], spec=base["spec"])
        return out

    def event_fields(self, cfg, ed, ev, data, creating):
        if "edition" in data or creating:
            ev.region = data.get("region") or ev.region or ed.default_region
            if ev.region not in ed.regions:
                raise Invalid(f"{ed.name} supports regions: {', '.join(ed.regions)}")
            if ed.uses_realms:
                ev.ruleset = None
                ev.realm_slug = (data.get("realm_slug") or ev.realm_slug or None)
            else:
                ev.realm_slug = None
                ev.ruleset = data.get("ruleset") or ev.ruleset or ed.default_ruleset
                if ev.ruleset not in ed.rulesets:
                    raise Invalid(f"Ruleset must be one of {', '.join(ed.rulesets)}")
        if data.get("faction") or creating:
            f = data.get("faction") or ev.faction or ed.default_faction
            if f and f not in ed.factions + ("any",):
                raise Invalid("Unknown faction")
            ev.faction = None if f == "any" else f

    def check_join(self, cfg, ev, ch):
        ed = cfg.edition(ev.edition)
        if ch.edition != ev.edition or ch.region != ev.region:
            raise Invalid(f"This event is for {ed.name} ({ev.region.upper()}); pick a character from there.")
        if ed.uses_realms:
            if ev.realm_slug and ch.realm_slug != ev.realm_slug:
                raise Invalid("This event is on a different realm.")
        elif ev.ruleset and ch.ruleset != ev.ruleset:
            raise Invalid(f"This event is on the {ed.ruleset_label(ev.ruleset)} ruleset; "
                          "pick a character from that ruleset.")
        if ev.faction and ch.faction != ev.faction:
            raise Invalid(f"This event is {ev.faction.title()} only.")

    def fit_problems(self, cfg, ev, ch):
        ed = cfg.edition(ev.edition)
        if ch.edition != ev.edition:
            other = cfg.editions.get(ch.edition)
            return [f"{other.name if other else ch.edition}, not {ed.name}"]
        out = []
        if ch.region != ev.region:
            out.append(f"{ch.region.upper()} region, not {ev.region.upper()}")
        if ed.uses_realms:
            if ev.realm_slug and ch.realm_slug != ev.realm_slug:
                out.append(f"realm {ch.realm_slug or 'not set'}, not {ev.realm_slug}")
        elif ev.ruleset and ch.ruleset != ev.ruleset:
            out.append(f"{ed.ruleset_label(ch.ruleset) or 'No'} ruleset, not {ed.ruleset_label(ev.ruleset)}")
        if ev.faction and ch.faction != ev.faction:
            out.append(f"{ch.faction.title()}, not {ev.faction.title()}")
        return out

    def requirement(self, cfg, ev):
        ed = cfg.edition(ev.edition)
        out = f"{ev.faction.title() + ' ' if ev.faction else ''}{ed.name} characters ({ev.region.upper()})"
        if ed.uses_realms and ev.realm_slug:
            out += f" on {ev.realm_slug}"
        elif not ed.uses_realms and ev.ruleset:
            out += f" on the {ed.ruleset_label(ev.ruleset)} ruleset"
        return out

    def where(self, cfg, ch):
        ed = cfg.editions.get(ch.edition)
        if ed is None:
            return ch.edition
        extra = (ch.realm_name or ch.realm_slug) if ed.uses_realms else ed.ruleset_label(ch.ruleset)
        return f"{ed.name}, {extra}" if extra else ed.name
