"""WoW reference data: the seed files of races, classes, combos and locations, and loading them.

Reading the options back is core's (questersboard.domain.options); its functions are re-exported here."""

from __future__ import annotations

import re
import tomllib
from importlib import resources

from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from questersboard.config import Config
from questersboard.domain.options import (_norm, label, options, race_class_allowed, race_class_map,  # noqa: F401
                                           races_for_class, resolve, split_race_class)
from questersboard.models import ReferenceOption


def load_seed(name: str) -> dict:
    return tomllib.loads(resources.files("questersboard_wow.catalog").joinpath(f"{name}.toml").read_text())


def seed_edition(s: Session, cfg: Config, edition_key: str) -> int:
    """Insert packaged seed rows for an edition (never overwrites Blizzard-imported rows). A seed place
    that is no longer listed (a dungeon split into wings) is retired: it stops being offered, and
    events and clears that already used it keep it. Listing it again brings it back."""
    ed = cfg.edition(edition_key)
    if not ed.catalog:
        return 0
    data = load_seed(ed.catalog)
    src = data.get("source_url")
    rows = []
    for c in data["classes"]:
        rows.append(dict(edition=ed.key, kind="class", key=c, label=data["class_labels"][c], parent_key="",
                         source="seed", source_ref=src, verification="unverified", data={}))
    for faction, races in data["races"].items():
        for rk, r in races.items():
            rows.append(dict(edition=ed.key, kind="race", key=rk, label=r["label"], parent_key=faction,
                             source="seed", source_ref=src, verification="unverified", data={}))
            for c in r["classes"]:
                rows.append(dict(edition=ed.key, kind="race_class", key=f"{rk}:{c}", label=f"{r['label']} {c}",
                                 parent_key=faction, source="seed", source_ref=src, verification="unverified",
                                 data={}))
    skip = {str(x).casefold() for x in data.get("skip_locations", [])}
    for lname in data.get("locations", []):
        for cat, labels in load_seed(lname).items():
            if not isinstance(labels, list):
                continue
            for lbl in labels:
                if lbl.casefold() in skip:
                    continue
                key = re.sub(r"[^a-z0-9]+", "_", lbl.lower()).strip("_")[:60]
                rows.append(dict(edition=ed.key, kind="location", key=key, label=lbl, parent_key=cat,
                                 source="seed", source_ref=src, verification="unverified", data={"category": cat}))
    n = 0
    for row in rows:
        # Seed rows pick up label fixes from a newer seed; Blizzard-imported rows are never touched.
        ins = insert(ReferenceOption).values(**row)
        stmt = (ins.on_conflict_do_update(
            constraint="ux_ref_key", set_={"label": ins.excluded.label, "source_ref": ins.excluded.source_ref,
                                           "retired_at": None},
            where=(ReferenceOption.source == "seed") & ((ReferenceOption.label != ins.excluded.label)
                                                        | ReferenceOption.retired_at.is_not(None)))
            .returning(ReferenceOption.id))
        # count RETURNING rows: rowcount is -1 for this statement with SQLAlchemy 2.1 + psycopg
        n += len(s.execute(stmt).all())
    listed = {r["key"] for r in rows if r["kind"] == "location"}
    if not listed:
        return n
    gone = s.execute(update(ReferenceOption).where(
        ReferenceOption.edition == ed.key, ReferenceOption.kind == "location", ReferenceOption.source == "seed",
        ReferenceOption.retired_at.is_(None), ReferenceOption.key.not_in(listed))
        .values(retired_at=func.now()).returning(ReferenceOption.id)).all()
    return n + len(gone)
