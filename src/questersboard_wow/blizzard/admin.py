"""The blizzard and refresh-details admin commands (moved from core's command line)."""

from __future__ import annotations


def add_commands(sub) -> None:
    b = sub.add_parser("blizzard")
    b.add_argument("action", choices=("probe", "import-reference", "probe-character", "probe-media", "probe-item",
                                       "probe-quest"))
    b.add_argument("edition")
    b.add_argument("--region")
    b.add_argument("--name", help="probe-character / probe-media: the character's name (Forever: first name and surname); probe-item: the item's name (searched in EDITION, then [item_links] fallbacks)")
    b.add_argument("--id", type=int, help="probe-quest: the quest ID (e.g. from an Adventure log entry)")
    b.add_argument("--realm", help="probe-character / probe-media: realm, for editions that use realms")
    b.add_argument("--detail", help="probe-character: show one page's structure (e.g. specializations); probe-media: recipes = only the recipe checks")
    b.add_argument("--all", action="store_true", help="probe-character with --detail: list every item on that page, not just the first two")
    b.set_defaults(fn=cmd_blizzard)
    rd = sub.add_parser("refresh-details", help="refresh everyone's Blizzard details and checks (dry run unless --yes)")
    rd.add_argument("--yes", action="store_true")
    rd.add_argument("--scheduled", action="store_true",
                    help="timer mode: refresh only when [blizzard] auto_refresh_hours says it's due")
    rd.add_argument("--next", action="store_true", help="show the schedule and the next timed run, then exit")
    rd.set_defaults(fn=cmd_refresh_details)


def cmd_blizzard(args):
    import json
    import sys

    from questersboard.cli import _cfg, _db
    cfg = _cfg(args)
    if args.action == "probe-character":
        from questersboard_wow.blizzard.client import ApiError, Blizzard, Unsupported
        if not args.name:
            print("usage: questersboard-admin blizzard probe-character EDITION --name \"First Last\" [--region us]",
                  file=sys.stderr)
            return 2
        region = args.region or cfg.edition(args.edition).default_region
        try:
            rows = Blizzard(cfg).probe_character(args.edition, region, args.name, args.realm, args.detail,
                                                 full=getattr(args, "all", False))
        except (Unsupported, ApiError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        print(f"{args.edition} {region.upper()} {rows[0]['namespace']}  (read-only; nothing saved)")
        for r in rows:
            print(f"  {r['page']:<16} {r['status']:<6} {r['shape']}")
            for line in r.get("tree") or []:
                print(f"      {line}")
        ok = sum(r["status"] == "200" for r in rows)
        print(f"{ok} of {len(rows)} pages answered. 404 = not served for this character (or not public yet).")
        if args.detail and not any(r.get("tree") for r in rows):
            print(f"note: no structure shown for --detail {args.detail} (page not answered, or not allowed).")
        return 0
    if args.action == "probe-media":
        from questersboard_wow.blizzard.client import ApiError, Blizzard, Unsupported
        if not args.name:
            print("usage: questersboard-admin blizzard probe-media EDITION --name \"First Last\" [--region us]",
                  file=sys.stderr)
            return 2
        region = args.region or cfg.edition(args.edition).default_region
        try:
            rows = Blizzard(cfg).probe_media(args.edition, region, args.name, args.realm)
        except (Unsupported, ApiError) as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        if args.detail == "recipes":           # just the known-recipe checks, for a short answer
            first = next((i for i, r in enumerate(rows) if r["check"] == "professions"), len(rows))
            last = next((i for i, r in enumerate(rows) if r["check"] == "talent-tree-index"), len(rows))
            rows = rows[first:last]
        print(f"{args.edition} {region.upper()}  icons, tooltips, talent trees and recipes  (read-only; nothing saved)")
        for r in rows:
            print(f"  {r['check']:<22} {r['status']:<6} {r['namespace']} {r['path']}")
            if r.get("shape"):
                print(f"      {r['shape']}")
            for line in r.get("tree") or []:
                print(f"      {line}")
        ok = sum(r["status"] == "200" for r in rows)
        print(f"{ok} of {len(rows)} checks answered. 404 = Blizzard doesn't serve it for this edition.")
        return 0
    if args.action == "probe-quest":
        import json as _json
        from questersboard_wow.adventure_lookup import domain as adventure_lookup
        from questersboard_wow.blizzard.client import ApiError, Blizzard
        if not args.id or args.id <= 0:
            print("usage: questersboard-admin blizzard probe-quest EDITION --id QUEST_ID [--region us]",
                  file=sys.stderr)
            return 2
        ed = cfg.edition(args.edition)
        region = args.region or ed.default_region
        sns = ed.namespace("static", region)
        if not sns:
            print(f"{args.edition} has no static namespace for {region}", file=sys.stderr)
            return 2
        try:
            st, body = Blizzard(cfg).get(None, region, f"/data/wow/quest/{args.id}", sns, 0)
        except ApiError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        print(f"{args.edition} {region.upper()} {sns} /data/wow/quest/{args.id}: {st}  (read-only; nothing saved)")
        print(f"  config api_status quests = {ed.capability('quests')!r}")
        if st != 200 or not isinstance(body, dict):
            print("  no quest answer (404 = Blizzard doesn't serve this quest for this edition)")
            return 1

        def shape(x, depth=0):
            if isinstance(x, dict):
                return {k: shape(v, depth + 1) for k, v in x.items() if k != "_links"} if depth < 3 else "{...}"
            if isinstance(x, list):
                return [shape(x[0], depth + 1), f"... {len(x)} items"] if x else []
            return type(x).__name__
        print("  structure (types only):")
        print("    " + _json.dumps(shape(body), indent=2).replace("\n", "\n    "))
        print("  what the Look up section would show:")
        print("    " + _json.dumps(adventure_lookup.parse_quest(body), indent=2, ensure_ascii=False)
              .replace("\n", "\n    "))
        return 0
    if args.action == "probe-item":
        import json as _json
        from questersboard_wow.items import domain as item_links   # split phase 4 moves this command
        from questersboard_wow.blizzard.client import ApiError, Blizzard
        if not args.name:
            print("usage: questersboard-admin blizzard probe-item EDITION --name \"Item Name\" [--region us]",
                  file=sys.stderr)
            return 2
        cfg.edition(args.edition)                   # unknown edition: a clear error
        trace: list = []
        try:
            item = item_links.find_any(None, Blizzard(cfg), cfg, 0, args.name, args.edition, trace)
        except ApiError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        print(f"item search for {args.name!r}: {args.edition} first, then [item_links] fallbacks  "
              "(read-only; nothing saved)")
        for e in trace:
            print(f"  {e['name']!r} in {e['edition']} {e['region'].upper()} {e['namespace'] or '(no static namespace)'}")
            for t in e["pages"]:
                if t.get("error"):
                    print(f"    page {t['page']}: not answered ({t['error']})")
                else:
                    print(f"    page {t['page']} of {t['page_count']}: {t['results']} results, "
                          f"exact matches {t['exact'] or 'none'}")
            if not e["pages"]:
                print("    not searched (no static namespace)")
        if item is None:
            print("no card: no item with exactly that name in any of them")
            return 1
        print(f"chosen item {item['id']} ({item.get('quality') or 'no quality'}) "
              f"from {next((e['edition'] for e in trace if e['found'] == item['id']), '?')}; the card:")
        print(_json.dumps(item_links.card(item), indent=2, ensure_ascii=False))
        return 0
    from questersboard_wow.blizzard.client import Blizzard
    db = _db(cfg, "app")
    bz = Blizzard(cfg)
    with db.tx() as s:
        if args.action == "probe":
            res = bz.probe(s, args.edition, args.region or cfg.edition(args.edition).default_region)
        else:
            res = bz.import_reference(s, args.edition, args.region or cfg.edition(args.edition).default_region)
    print(json.dumps(res, indent=2))
    print("note: a probe shows what the API serves today; edit api_status in config.toml yourself.")
    return 0


def cmd_refresh_details(args):
    """Refresh everyone's Blizzard data on their behalf, as if each owner pressed Refresh from Blizzard:
    imported details come in again with the same groups and sharing, and characters with only a Blizzard
    check keep it (and the verified mark) fresh. A character Blizzard no longer has loses its Blizzard data
    (Blizzard's API terms). Self-reported characters are left alone; nothing is posted to Discord.
    Dry run unless --yes. --scheduled (the questersboard-refresh timer, every hour) only runs when
    [blizzard] auto_refresh_hours says it's due: from midnight server time, every that many hours."""
    import time

    from questersboard.cli import _cfg, _db
    from datetime import datetime
    from sqlalchemy import text as sql
    from questersboard_wow.profiles import domain as profiles
    from questersboard.domain.errors import Invalid, NotFound
    from questersboard.domain.timeutil import now
    from questersboard_wow.blizzard.client import ApiError, Blizzard, Unsupported
    cfg = _cfg(args)
    if args.next:
        every = int(cfg["blizzard"].get("auto_refresh_hours", 4) or 0)
        if not every or not cfg["blizzard"]["enabled"]:
            print("automatic refresh is off")
        else:
            at = profiles.auto_refresh_next(cfg, datetime.now().astimezone())
            print(f"every {every} hour(s) from midnight server time; next run {at:%Y-%m-%d %H:%M %Z}")
        return 0
    if args.scheduled:
        every = int(cfg["blizzard"].get("auto_refresh_hours", 4) or 0)
        hour = datetime.now().astimezone().hour          # server local time
        if not cfg["blizzard"]["enabled"] or not profiles.auto_refresh_due(cfg, hour):
            print("automatic refresh is off" if not every or not cfg["blizzard"]["enabled"]
                  else f"not due: runs every {every} hour(s) from midnight server time", flush=True)
            return 0
    db = _db(cfg, "app")
    with db.tx() as s:
        rows = profiles.auto_refresh_list(s, cfg)
    owners = len({m for _c, _n, m, _p in rows})
    details = sum(1 for r in rows if r[3])
    if not (args.yes or args.scheduled):
        for cid, name, _m, has in rows:
            print(f"  #{cid} {name}" + ("" if has else " (Blizzard check only)"))
        print(f"dry run: {len(rows)} character(s) of {owners} member(s) would be refreshed from Blizzard "
              f"({details} with imported details). Re-run with --yes to refresh them.")
        return 0
    with db.engine.connect() as lock:       # one run at a time (timer and a manual run can't overlap)
        if not lock.execute(sql("SELECT pg_try_advisory_lock(:k)"), {"k": REFRESH_LOCK}).scalar():
            print("another refresh is already running; nothing done", flush=True)
            return 0
        try:
            bz = Blizzard(cfg)
            bz.fresh_profiles_after = now()   # read character pages afresh, not from the cache
            pause = float(cfg["blizzard"].get("operator_refresh_pause_seconds", 1))
            counts = {"refreshed": 0, "checked": 0, "removed": 0}
            failed = []
            for i, (cid, name, _m, _has) in enumerate(rows):
                if i and pause:
                    time.sleep(pause)
                try:
                    with db.tx() as s:
                        got = profiles.auto_refresh_one(s, cfg, bz, cid)
                    counts[got] += 1
                    print(f"  {got:<9} #{cid} {name}", flush=True)
                except (Invalid, NotFound, ApiError, Unsupported) as exc:
                    failed.append(name)
                    print(f"  failed    #{cid} {name}: {exc}", flush=True)
            print(f"refreshed {counts['refreshed']}, checked {counts['checked']}, removed {counts['removed']} "
                  f"of {len(rows)} character(s)" + (f"; {len(failed)} failed (kept as they were)" if failed else ""),
                  flush=True)
        finally:
            lock.execute(sql("SELECT pg_advisory_unlock(:k)"), {"k": REFRESH_LOCK})
    return 1 if failed and len(failed) == len(rows) else 0


REFRESH_LOCK = 7_321_004      # pg advisory lock key for refresh-details
