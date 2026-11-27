"""The refresh-item-cards admin command (moved from core's command line)."""

from __future__ import annotations

from sqlalchemy import text


def add_commands(sub) -> None:
    ri = sub.add_parser("refresh-item-cards", help="look up recent item cards again and edit them in place "
                        "(dry run unless --yes)")
    ri.add_argument("--hours", type=float, default=24, help="cards posted in the last this many hours (default 24)")
    ri.add_argument("--yes", action="store_true")
    ri.set_defaults(fn=cmd_refresh_item_cards)


def cmd_refresh_item_cards(args):
    """Look up the names in recent item cards again and edit those cards in place (after an upgrade, or
    once Blizzard adds an item that wasn't found). Nothing new is posted. Dry run unless --yes."""
    from questersboard.cli import _cfg, _db
    from questersboard.domain import outbox
    cfg = _cfg(args)
    db = _db(cfg, "app")
    with db.tx() as s:
        rows = list(s.execute(text(
            "SELECT DISTINCT ON (key) key, payload->'names' AS names FROM outbox "
            "WHERE kind = 'item_links.post' AND done_at IS NOT NULL AND payload ? 'card_id' "
            "AND done_at > now() - make_interval(secs => :secs) ORDER BY key, id DESC"),
            {"secs": float(args.hours) * 3600}))
        for r in rows:
            print("  " + ", ".join(f"[{n}]" for n in (r.names or [])))
        if not args.yes:
            print(f"dry run: {len(rows)} card message(s) from the last {args.hours:g} hours would be looked up "
                  "again and edited. Re-run with --yes to queue the updates.")
            return 0
        for r in rows:
            outbox.enqueue(s, "item_links.refresh", r.key, {"key": r.key})
    print(f"queued {len(rows)} card update(s); the worker applies them within a minute.")
    return 0
