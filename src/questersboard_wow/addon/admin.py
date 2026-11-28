"""The addon-announce-test admin command (moved from core's command line)."""

from __future__ import annotations

from . import announce as aa


def add_commands(sub) -> None:
    sub.add_parser("addon-announce-test", help="show the next add-on version card as text (posts nothing)") \
        .set_defaults(fn=cmd_addon_announce_test)


def cmd_addon_announce_test(args):
    """Show the add-on version card the next daily check would post ([addon_page.announce]), as plain text.
    Read-only: nothing is posted or recorded."""
    from questersboard.cli import _cfg, _db
    cfg = _cfg(args)
    an = cfg["addon_page"]["announce"]
    print(f"[addon_page.announce] is {'on' if an['enabled'] else 'off'}; channel "
          f"{an['channel_id'] or '(none)'}; checked daily at {an['time']} {an['timezone']}")
    try:
        db = _db(cfg, "app")
        with db.tx() as s:
            out = aa.preview(s, cfg)
    except Exception as exc:  # noqa: BLE001 - e.g. migration 0022 not run yet
        print(f"(couldn't read the versions posted so far: {type(exc).__name__}; showing it as a first post)")
        out = aa.preview(None, cfg)
    print(out)
    return 0
