"""FIXTURE demo data for a preview or prototype copy of QuestersBoard: WoW characters, events, a story,
board posts and progress. Never run on a live community; core's reset command refuses to.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import text

CAPS = ("event_creator", "event_moderator", "exclusive_designator", "chronicle_editor", "chronicle_reviewer",
        "trusted_author", "admin")


def seed(db, cfg, actor) -> None:
    """FIXTURE characters, events, a published story and board posts. ``actor(n, *caps, name=)`` comes from core."""
    import importlib

    from questersboard.domain import chronicle, events, roster, signups

    from .catalog import domain as catalog
    org = actor(1, *CAPS, name="PreviewOrganizer")
    rev = actor(2, "chronicle_reviewer", name="ReviewerFixture")
    members = [actor(10 + i, name=f"Player{i}") for i in range(6)]
    mods = [importlib.import_module(f"questersboard.domain.{m}") for m in
            ("events", "signups", "scheduling", "chronicle", "projections", "roster", "recurrence", "outbox")]
    real_now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    def set_now(t):
        for m in mods:
            if hasattr(m, "now"):
                m.now = (lambda tt=t: tt)

    hz = "America/Los_Angeles"
    chars = [("Gorrek", "orc", "warrior", ["tank", "damage"], "tank", True),
             ("Moonwhisper", "tauren", "druid", ["healer", "tank"], "healer", True),
             ("Zultani", "troll", "priest", ["healer"], "healer", False),
             ("Skarn", "undead", "rogue", ["damage"], "damage", True),
             ("Embervale", "undead", "mage", ["damage"], "damage", True),
             ("Vashka", "troll", "hunter", ["damage"], "damage", False)]
    with db.tx() as s:
        for ed in cfg.editions:
            catalog.seed_edition(s, cfg, ed)
        mychar = roster.add_character(s, cfg, org, dict(edition="forever", ruleset="pvp", faction="horde",
                                                         name="Hollowfang", race_key="orc", class_key="hunter",
                                                         eligible_roles=["damage"], preferred_role="damage"))
        cids = []
        for a, (nm, race, klass, roles, pref, _c) in zip(members, chars):
            cids.append(roster.add_character(s, cfg, a, dict(edition="forever", ruleset="pvp", faction="horde",
                                                             name=nm, race_key=race, class_key=klass,
                                                             eligible_roles=roles, preferred_role=pref)).id)

        # past event with a published story
        t0 = real_now - timedelta(days=3, hours=3)
        set_now(t0 - timedelta(days=1))
        past = events.create_draft(s, cfg, org, dict(
            edition="forever", ruleset="pvp", faction="horde", title="Wailing Caverns first clear",
            activity_type="dungeon", start_at=t0, end_at=t0 + timedelta(hours=2), timezone=hz,
            roles=[{"key": "tank", "label": "Tank", "quantity": 1}, {"key": "healer", "label": "Healer", "quantity": 1},
                   {"key": "damage", "label": "Damage", "quantity": 3}],
            description="FIXTURE: first guild dungeon after launch."))
        events.publish(s, cfg, org, past.id)
        for a, cid, (nm, _r, _k, _roles, pref, consent) in zip(members, cids, chars):
            signups.join(s, cfg, a, past.id, cid, role_key=pref, recognition=consent)
        set_now(t0 + timedelta(minutes=5))
        events.start(s, cfg, org, past.id)
        set_now(t0 + timedelta(hours=2, minutes=10))
        events.end(s, cfg, org, past.id)
        ids = dict(s.execute(text("select discord_id, id from members")).all())
        events.record_attendance(s, cfg, org, past.id, {ids[a.discord_id]: "attended" for a in members[:5]}
                                 | {ids[members[5].discord_id]: "absent"})
        e = s.execute(text("select id from chronicle_entries where event_id=:e"), {"e": past.id}).scalar()
        chronicle.save(s, cfg, org, e, {
            "title": "Wailing Caverns first clear", "outcome": "completed",
            "attempted": "Clear Wailing Caverns with a fresh group the week after launch.",
            "happened": "Gorrek held aggro through the long serpent pulls while Moonwhisper and our other "
                        "healer kept everyone standing. We wiped once at Lord Serpentis, regrouped, and cleared "
                        "the rest without losing anyone.",
            "moments": "Skarn found the hidden path above the waterfall. Mutanus went down on the first try."})
        if chronicle.submit(s, cfg, org, e).state == "pending_review":   # organizer is a trusted author here
            chronicle.review(s, cfg, rev, e, "approve")
        mine = chronicle.start_story(s, cfg, members[0], past.id)       # an attendee's own story
        chronicle.save(s, cfg, members[0], mine.id, {
            "happened": "Tanking the serpent pulls was chaos in the best way. I lost aggro once and "
                        "Moonwhisper saved me with a last-second heal.",
            "moments": "Hearing the whole group cheer when Mutanus dropped."})
        chronicle.submit(s, cfg, members[0], mine.id)
        chronicle.review(s, cfg, rev, mine.id, "approve")

        # upcoming events
        set_now(real_now)
        base = (real_now + timedelta(days=1)).astimezone(timezone(timedelta(hours=-8))).replace(hour=19) \
            .astimezone(timezone.utc)
        up1 = events.create_draft(s, cfg, org, dict(
            edition="forever", ruleset="pvp", faction="horde", title="Barrens questing night",
            activity_type="quest", start_at=base, end_at=base + timedelta(hours=2), timezone=hz,
            activity_location={"label": "The Barrens", "zone": "The Barrens"},
            muster_location={"label": "Crossroads inn"},
            roles=[{"key": "tank", "label": "Tank", "quantity": 1}, {"key": "healer", "label": "Healer", "quantity": 1},
                   {"key": "damage", "label": "Damage", "quantity": 3}],
            description="FIXTURE: relaxed levelling for new players. Bring hearthstones."))
        events.publish(s, cfg, org, up1.id)
        signups.join(s, cfg, members[0], up1.id, cids[0], role_key="tank")
        signups.join(s, cfg, members[3], up1.id, cids[3], role_key="damage")
        b2 = base + timedelta(days=2)
        up2 = events.create_draft(s, cfg, org, dict(
            edition="forever", ruleset="pvp", faction="horde", title="Shadowfang Keep",
            activity_type="dungeon", start_at=b2, end_at=b2 + timedelta(hours=2, minutes=30), timezone=hz,
            signup_policy="approval", guide_limit=1,
            roles=[{"key": "tank", "label": "Tank", "quantity": 1}, {"key": "healer", "label": "Healer", "quantity": 1},
                   {"key": "damage", "label": "Damage", "quantity": 3}],
            description="FIXTURE: approval required, level 20+."))
        from questersboard.domain import dungeons
        sk = dungeons.match(s, "forever", "Shadowfang Keep")
        if sk:
            dungeons.set_planned(s, cfg, up2, [sk[0]])
        events.publish(s, cfg, org, up2.id)
        signups.join(s, cfg, members[1], up2.id, cids[1], role_key="healer")
        signups.join(s, cfg, org, up2.id, mychar.id, role_key="damage")
        b3 = base + timedelta(days=5)
        events.create_draft(s, cfg, org, dict(
            edition="forever", ruleset="pvp", faction="horde", title="Crossroads RP evening",
            activity_type="rp", start_at=b3, end_at=b3 + timedelta(hours=2), timezone=hz,
            description="FIXTURE: draft, not yet published."))
    for m in mods:
        if hasattr(m, "now"):
            from questersboard.domain import timeutil
            m.now = timeutil.now
    seed_boards(db, cfg, org, members, mychar.id, cids, real_now)
    if cfg["progression"]["enabled"]:
        seed_progression(db, cfg, org, members, past.id)


def seed_progression(db, cfg, org, members: list, past_id: int) -> None:
    """FIXTURE progress: the dungeon is ticked as cleared, an attendee confirms it happened, and a few
    labelled admin credits stand in for earlier history so the pages have something to show."""
    from questersboard.domain import corrections, dungeons, progression
    with db.tx() as s:
        ids = dict(s.execute(text("select discord_id, id from members")).all())
        hit = dungeons.match(s, "forever", "Wailing Caverns") or (dungeons.catalog(s, "forever") or [(None,)])[0]
        if hit[0]:
            dungeons.record_clears(s, cfg, org, past_id, [hit[0]])
        corrections.confirm_happened(s, cfg, members[1], past_id)
        me = ids[org.discord_id]
        for target, n in (("adventurer", 11), ("striker", 9), ("many_banners", 3), ("pathfinder", 4)):
            corrections.adjust(s, cfg, "preview", None, me, "credit", target, n, "FIXTURE: earlier runs")
        for key, _label in dungeons.catalog(s, "forever")[:4]:
            corrections.adjust(s, cfg, "preview", None, me, "credit", f"dungeon:forever:{key}", 1,
                               "FIXTURE: earlier runs")
        seed_boss_kills(s, cfg, me, past_id, hit[0])
        progression.apply_now(s, cfg)


def seed_boss_kills(s, cfg, member_id: int, past_id: int, seen_key) -> None:
    """FIXTURE boss kill counts, as if Blizzard's statistics page had been read for one verified character."""
    from questersboard.domain import timeutil
    from questersboard.models import Character

    from .kills import domain as boss_kills
    from .models import BlizzardEventKill, BlizzardKillCount
    if not boss_kills.on(cfg):
        return
    ch = s.scalars(text("select id from characters where member_id=:m and archived_at is null order by id limit 1"),
                   {"m": member_id}).first()
    if ch is None:
        return
    c = s.get(Character, ch)
    c.verification = "ownership_verified"
    now = timeutil.now()
    for sid, name, n, days in ((15027, "Fixture Bazzalan kills (Ragefire Chasm)", 6, 3),
                               (1092, "Fixture Arugal kills (Shadowfang Keep)", 1, 9)):
        s.add(BlizzardKillCount(character_id=ch, stat_id=sid, member_id=member_id, edition=c.edition, name=name,
                                quantity=n, last_kill_at=now - timedelta(days=days), updated_at=now))
    if seen_key:
        s.add(BlizzardEventKill(event_id=past_id, member_id=member_id, dungeon_key=seen_key, character_id=ch))
    s.flush()


def seed_boards(db, cfg, org, members: list, mychar: int, cids: list, real_now) -> None:
    """FIXTURE posts on the Adventure Board and Profession help, with FIXTURE Blizzard profession data."""
    from questersboard.domain import boards

    from .models import CharacterProfile
    hz = "America/Los_Angeles"
    day = (real_now + timedelta(days=2)).astimezone(timezone(timedelta(hours=-8))).replace(hour=19) \
        .astimezone(timezone.utc)
    lw = {"name": "Leatherworking", "skill": 165, "recipes": [{"name": "Heavy Armor Kit", "id": 1},
                                                             {"name": "Guardian Belt", "id": 2}]}
    with db.tx() as s:
        for cid, prof in ((cids[0], lw), (mychar, {"name": "Leatherworking", "skill": 120,
                                                    "recipes": [{"name": "Heavy Armor Kit", "id": 1}]})):
            s.execute(text("update characters set verification='ownership_verified' where id=:i"), {"i": cid})
            ch = s.execute(text("select member_id, edition, region from characters where id=:i"), {"i": cid}).one()
            s.add(CharacterProfile(character_id=cid, member_id=ch[0], edition=ch[1], region=ch[2],
                                   groups={"professions": [prof]}, shares={"professions": "members"}))
        # FIXTURE portrait (the preview serves a stand-in picture for it), shared with members
        s.execute(text("update characters set verification='ownership_verified' where id=:i"), {"i": cids[1]})
        ch = s.execute(text("select member_id, edition, region from characters where id=:i"), {"i": cids[1]}).one()
        s.add(CharacterProfile(character_id=cids[1], member_id=ch[0], edition=ch[1], region=ch[2],
                               groups={"portrait": [{"key": "avatar", "url": "https://render.worldofwarcraft.com/"
                                                     "forever-us/character/fixture-avatar.jpg"}]},
                               shares={"portrait": "members"}))
        s.flush()
        a = boards.create(s, cfg, members[1], "adventure", dict(
            kind="need_help", character_id=cids[1], title="Wailing Caverns, first clear", activity_type="dungeon",
            body="FIXTURE: never been inside. Happy to go slow and learn the pulls.", timezone=hz,
            windows=[(day, day + timedelta(hours=2)), (day + timedelta(days=1), day + timedelta(days=1, hours=3))],
            tags=["First-timers welcome", "Explanations wanted"]))
        boards.respond(s, cfg, members[2], str(a.public_id), "need")
        boards.respond(s, cfg, members[3], str(a.public_id), "help")
        co = boards.create(s, cfg, members[4], "adventure", dict(
            kind="company", character_id=cids[4], title="Questing in the Barrens, levels 14 to 18",
            activity_type="quest", body="FIXTURE: chatty questing, voice optional.", timezone=hz,
            windows=[(day + timedelta(hours=1), day + timedelta(hours=3)),
                     (day + timedelta(days=1, hours=1), day + timedelta(days=1, hours=4)),
                     (day + timedelta(days=2), day + timedelta(days=2, hours=2))], tags=["Social", "Relaxed pace"]))
        boards.respond(s, cfg, members[1], str(co.public_id), "need", windows=["1", "2"])
        boards.respond(s, cfg, members[2], str(co.public_id), "need", windows=["1"])
        # FIXTURE levels, so the Looking for a group post's level range has something to check
        for cid, lv in zip([mychar, *cids], (17, 16, 15, 18, 16, 17, 30)):
            s.execute(text("update characters set level=:l where id=:i"), {"l": lv, "i": cid})
        from questersboard.domain import dungeons
        rfc = dungeons.match(s, "forever", "Ragefire Chasm")
        g = boards.create(s, cfg, members[1], "adventure", dict(
            kind="company", character_id=cids[1], title="Ragefire Chasm, quick run", activity_type="dungeon",
            body="FIXTURE: one run before dinner.", timezone=hz, when="now", now_hours=2,
            dungeon_key=rfc[0] if rfc else "", level_min=13, level_max=18, role_tank=1, role_healer=1,
            role_damage=3, poster_role="healer", guide_limit=1 if rfc else 0, tags=["Short session"]))
        boards.respond(s, cfg, members[0], str(g.public_id), "need", role_key="tank", character_id=cids[0])
        boards.respond(s, cfg, members[3], str(g.public_id), "need", role_key="damage", character_id=cids[3])
        boards.create(s, cfg, org, "adventure", dict(
            kind="offer_help", character_id=mychar, title="Happy to run Ragefire Chasm for anyone new",
            activity_type="dungeon", timezone=hz, tags=["Explanations provided"]))
        boards.create(s, cfg, members[2], "profession", dict(
            kind="need_crafted", character_id=cids[2], title="Heavy Armor Kit", body="FIXTURE: two please, I have leather."))
        boards.create(s, cfg, members[0], "profession", dict(kind="can_craft", character_id=cids[0],
                                                              recipe_name="Guardian Belt", body="Bring 4 heavy leather.",
                                                              fee="mats_fee", fee_gold="1", fee_silver="50"))
        q = boards.create(s, cfg, members[5], "profession", dict(
            kind="recipe", character_id=cids[5], profession="Leatherworking", title="Pattern: Barbaric Gloves"))
        boards.respond(s, cfg, members[0], str(q.public_id), "answer", note="FIXTURE: sold by the leatherworking supplier in the Crossroads.")
        boards.create(s, cfg, members[3], "profession", dict(
            kind="farm", character_id=cids[3], profession="Skinning", title="Skinning 150 to 200 in the Barrens"))
