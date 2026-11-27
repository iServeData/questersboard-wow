"""The news-test-post admin command (moved from core's command line)."""

from __future__ import annotations

import sys

from . import domain as bnews


def add_commands(sub) -> None:
    nt = sub.add_parser("news-test-post", help="post one Blizzard news card to its channel (dry run unless --yes)")
    nt.add_argument("--maintenance", action="store_true", help="the next maintenance reminder instead of the newest item")
    nt.add_argument("--hotfix", action="store_true", help="the newest hotfix")
    nt.add_argument("--article", action="store_true", help="the newest announcement")
    nt.add_argument("--yes", action="store_true")
    nt.set_defaults(fn=cmd_news_test_post)


def cmd_news_test_post(args):
    """Post one Blizzard news card to [blizzard_news] channel_id on request, to check the channel: the newest
    Blizzard News item again, or (--maintenance) the reminder card for the next maintenance window. The
    worker posts it within a minute. Dry run unless --yes."""
    from questersboard.cli import _cfg, _db
    cfg = _cfg(args)
    bn = cfg.raw.get("blizzard_news") or {}           # absent when the WoW package is switched off
    if not bn.get("enabled") or not bn.get("channel_id"):
        print("Blizzard news is off or has no channel_id; run deploy/enable_blizzard_news.sh first", file=sys.stderr)
        return 1
    kind = "hotfix" if args.hotfix else "article" if args.article else ""
    if args.maintenance and kind:
        print("pick one of --maintenance, --hotfix and --article", file=sys.stderr)
        return 2
    db = _db(cfg, "app")
    with db.tx() as s:
        if not args.yes:
            if args.maintenance:
                win = bnews.next_window(cfg, None, bnews.blizzard_window(s, cfg))
                what = f"the maintenance reminder for {bnews.window_text(cfg, *win)}" if win else None
            else:
                nid = bnews.newest_id(s, kind)
                t = bnews.get(s, nid)["title"] if nid else None
                what = f"the newest Blizzard News {kind or 'item'}: {t}" if t else None
            if what is None:
                print("nothing to post yet (no Blizzard News item read, or maintenance is off)")
                return 1
            print(f"dry run: would post {what} to channel {bn['channel_id']}. Re-run with --yes to post it.")
            return 0
        row = bnews.post_again(s, cfg, args.maintenance, kind)
    if row is None:
        print(f"nothing to post yet (no Blizzard News {kind or 'item'} read, or maintenance is off)")
        return 1
    print(f"queued: {row['title']} to channel {bn['channel_id']}; the worker posts it within a minute")
    return 0
