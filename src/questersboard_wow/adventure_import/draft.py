"""Draft from my log: plain facts from the writer's own Adventure Chronicler log for the story's empty boxes.

Only on request (the Draft from my log button beside the story editor). The page carries the draft and the
browser puts it in the empty boxes; nothing is saved until the writer presses Save, and Undo empties what it
filled. No AI and nothing leaves the server: the text is built here, from what the log recorded, with no
guessing. It never fills the Outcome, attendance, clears, achievements or XP. Into The story it puts only the
writer's own notes (2.23.0), and only when asked.

The boxes it can fill (the editor's field names):
  attempted  The plan: the quests already in the log when recording started.
  happened   What happened: how long it was recorded, the places, quests accepted and turned in, bosses
             defeated, battlegrounds and deaths; only what the log marked confirmed or seen.
  moments    Best moments: quests turned in, bosses defeated, battlegrounds won, items received and bookmarks,
             with 24-hour times in the writer's time zone; anything the log was less sure of keeps its
             word ("probably", "uncertain").
  body       The story: the writer's own notes, oldest first, with their times or without (2.23.0).
With several logs on a story, the draft is made from them all together (domain.combined).
"""

from __future__ import annotations

from datetime import datetime, timezone

from questersboard.domain.timeutil import zone

from .domain import CERTAINTY

FIELDS = ("attempted", "happened", "moments")
MAX_NAMES = 8         # names listed in one sentence before "and N more"
MAX_MOMENTS = 15      # lines in Best moments


def _names(names: list[str]) -> str:
    """"A", "A and B", "A, B and C", or the first MAX_NAMES and "N more"."""
    names = [n for n in names if n]
    if len(names) > MAX_NAMES:
        more = len(names) - MAX_NAMES
        names = names[:MAX_NAMES] + [f"{more} more"]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


def _distinct(seq):
    return list(dict.fromkeys(x for x in seq if x))


def _quest(d: dict) -> str:
    return d.get("title") or (f"quest {d['quest_id']}" if d.get("quest_id") is not None else "")


def _hours(sec: int) -> str:
    h, m = divmod(max(0, sec) // 60, 60)
    return f"{h} h {m} min" if h else f"{m} min"


def _cut(text: str, max_chars: int) -> str:
    """Keeps whole lines (or whole sentences) within the box's limit."""
    if len(text) <= max_chars:
        return text
    out = ""
    for line in text.split("\n"):
        nxt = (out + "\n" + line) if out else line
        if len(nxt) > max_chars:
            break
        out = nxt
    return out or text[:max_chars].rsplit(" ", 1)[0]


def plan(log: dict) -> str:
    quests, listed = [], 0
    for o in log.get("observations") or []:
        if o["type"] == "quest.snapshot":
            d = o["data"]
            quests = [_quest(q) for q in d.get("quests") or []]
            listed = d.get("listed") or len(quests)
            break
    quests = _distinct(quests)
    if not quests:
        return ""
    more = max(0, listed - len(quests))
    tail = f", and {more} more" if more else ""
    return f"Quests in my log at the start: {_names(quests)}{tail}."


SURE = ("confirmed", "seen", None)   # What happened states these plainly; "probably" and "uncertain" stay out


def happened(log: dict) -> str:
    obs = [o for o in log.get("observations") or [] if o.get("certainty") in SURE]
    s_ = log.get("session") or {}
    parts = []
    zones = _distinct(o["data"].get("zone") or o["data"].get("map") for o in obs if o["type"] == "zone.enter")
    length = ""
    if isinstance(s_.get("recorded_seconds"), int):       # several logs: their own lengths added up
        length = "Recorded " + _hours(s_["recorded_seconds"])
    elif isinstance(s_.get("started_at"), int) and isinstance(s_.get("ended_at"), int):
        length = "Recorded " + _hours(s_["ended_at"] - s_["started_at"])
    if length and zones:
        parts.append(f"{length} in {_names(zones)}.")
    elif length:
        parts.append(length + ".")
    elif zones:
        parts.append(f"Went to {_names(zones)}.")
    inst = _distinct(((o["data"].get("instance") or {}).get("name")) for o in obs if o["type"] == "instance.enter")
    if inst:
        parts.append(f"Entered {_names(inst)}.")
    accepted = _distinct(_quest(o["data"]) for o in obs if o["type"] == "quest.accepted")
    turned = _distinct(_quest(o["data"]) for o in obs if o["type"] == "quest.turned_in")
    if accepted and turned:
        parts.append(f"Accepted {len(accepted)} quest{'s' if len(accepted) != 1 else ''} and turned in "
                     f"{len(turned)}: {_names(turned)}.")
    elif turned:
        parts.append(f"Turned in {len(turned)} quest{'s' if len(turned) != 1 else ''}: {_names(turned)}.")
    elif accepted:
        parts.append(f"Accepted {len(accepted)} quest{'s' if len(accepted) != 1 else ''}: {_names(accepted)}.")
    ends = [o for o in obs if o["type"] == "encounter.end"]
    beaten = _distinct(o["data"].get("name") for o in ends if o["data"].get("result") == "success")
    if beaten:
        parts.append(f"Defeated {_names(beaten)}.")
    missed = sum(1 for o in ends if o["data"].get("result") == "wipe_or_reset")
    if missed:
        parts.append(f"Wiped or reset {_times(missed)}.")
    bg = [o["data"].get("outcome") for o in obs if o["type"] == "pvp.battleground_result"]
    won, lost = bg.count("won"), bg.count("lost")
    if won or lost:
        bits = ([f"won {won}"] if won else []) + ([f"lost {lost}"] if lost else [])
        parts.append(f"Battlegrounds: {' and '.join(bits)}.")
    deaths = [o["data"].get("zone") for o in obs if o["type"] == "player.death"]
    if deaths:
        where = _distinct(deaths)
        one_place = len(where) == 1 and all(deaths)
        parts.append(f"Died {_times(len(deaths))}" + (f" in {where[0]}." if one_place else "."))
    return " ".join(parts)


def moments(log: dict, tz: str) -> str:
    tzinfo = zone(tz)
    rows = []
    titles = {o["data"]["quest_id"]: o["data"]["title"] for o in log.get("observations") or []
              if o["data"].get("quest_id") is not None and o["data"].get("title")}
    for o in log.get("observations") or []:
        d, typ = o["data"], o["type"]
        text = None
        if typ == "quest.turned_in" and _quest(d):
            text = "Turned in " + _quest(d)
        elif typ == "encounter.end" and d.get("result") == "success" and d.get("name"):
            text = "Defeated " + d["name"]
        elif typ == "pvp.battleground_result" and d.get("outcome") == "won":
            text = "Won " + (d.get("name") or "a battleground")
        elif typ == "item.received" and (d.get("name") or d.get("item_id")):
            text = "Received " + (d.get("name") or f"item {d.get('item_id')}")
            if (d.get("count_delta") or 1) > 1:
                text += f" x{d['count_delta']}"
            title = titles.get(d.get("quest_id"))
            if title:
                text += " for " + title
        if text:
            if CERTAINTY.get(o.get("certainty")):
                text += f" ({CERTAINTY[o['certainty']]})"
            rows.append((o["t"], o.get("seq", 0), text))
    for n in log.get("notes") or []:
        if n["kind"] == "bookmark":
            first = (n.get("text") or "").split("\n")[0].strip()[:120]
            rows.append((n["t"], 0, "Bookmark" + (": " + first if first else "")))
    rows.sort()
    if len(rows) > MAX_MOMENTS:
        rows = rows[:MAX_MOMENTS]
    out = []
    for t, _, text in rows:
        when = datetime.fromtimestamp(t, timezone.utc).astimezone(tzinfo).strftime("%H:%M")
        out.append(f"- {when} {text}")
    return "\n".join(out)


def notes(log: dict, tz: str, times: bool = True) -> str:
    """The writer's own notes, oldest first, for The story (2.23.0). Their words, so nothing is guessed;
    each starts with its 24-hour time unless ``times`` is off. Bookmarks stay in Best moments."""
    tzinfo = zone(tz)
    out = []
    mine = [n for n in log.get("notes") or [] if n.get("kind") == "note" and (n.get("text") or "").strip()]
    for n in sorted(mine, key=lambda n: (n["t"], n.get("id", 0))):
        text = n["text"].strip()
        if times:
            when = datetime.fromtimestamp(n["t"], timezone.utc).astimezone(tzinfo).strftime("%H:%M")
            text = f"{when}  {text}"
        out.append(text)
    return "\n\n".join(out)


def draft(log: dict, tz: str, max_chars: int = 8000) -> dict:
    """{"attempted", "happened", "moments", "body", "body_plain"}; a box with nothing to say is "".
    body is the writer's notes with their times, body_plain the same without."""
    if not log:
        return {k: "" for k in FIELDS + ("body", "body_plain")}
    return {"attempted": _cut(plan(log), max_chars), "happened": _cut(happened(log), max_chars),
            "moments": _cut(moments(log, tz), max_chars), "body": _cut(notes(log, tz), max_chars),
            "body_plain": _cut(notes(log, tz, times=False), max_chars)}
