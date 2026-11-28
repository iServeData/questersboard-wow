"""The WoW package's own tables. They share core's metadata so one Alembic history covers both;
the tables were created by core migrations 0001 to 0023, and new changes to them go on the package's
own migration branch (questersboard_wow/migrations)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from questersboard.models import Base, _now

class BattlenetLink(Base):
    __tablename__ = "battlenet_links"
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), primary_key=True)
    region: Mapped[str] = mapped_column(String(4), primary_key=True)
    snapshot_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # Fernet(field-key)
    linked_at: Mapped[datetime] = _now()

class CharacterProfile(Base):
    """Details imported from Blizzard's character pages, by group (gear, talents, professions...).
    groups = {group: data}; shares = {group: private | guild | members}. Sharing beyond private only
    counts while the character is ownership_verified (checked when shown, not stored). Deleted with the
    character, when it's archived or its identity changes, on erasure, and after data_ttl_days."""
    __tablename__ = "character_profiles"
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), nullable=False, index=True)
    edition: Mapped[str] = mapped_column(String(32), nullable=False)
    region: Mapped[str] = mapped_column(String(4), nullable=False)
    guild_id: Mapped[str | None] = mapped_column(String(64))
    guild_name: Mapped[str | None] = mapped_column(String(96))
    groups: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    shares: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    fetched_at: Mapped[datetime] = _now()
    __table_args__ = (Index("ix_char_profile_guild", "edition", "region", "guild_id"),)

class ApiCache(Base):
    __tablename__ = "api_cache"
    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    status: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    fetched_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

class ApiProbe(Base):
    __tablename__ = "api_probes"
    edition: Mapped[str] = mapped_column(String(32), primary_key=True)
    region: Mapped[str] = mapped_column(String(4), primary_key=True)
    capability: Mapped[str] = mapped_column(String(16), primary_key=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    probed_at: Mapped[datetime] = _now()

class BlizzardKillCount(Base):
    """The last boss kill counts Blizzard's statistics page showed for one character (Dungeons & Raids,
    Boss Kills). Read at each refresh of a Battle.net-verified character; a count is that many clears of
    the dungeon the boss belongs to (the WoW package's catalog/boss_kills.toml). Deleted with the character,
    on erasure and when Blizzard no longer has the character."""
    __tablename__ = "blizzard_kill_counts"
    character_id: Mapped[int] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True)
    stat_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), nullable=False, index=True)
    edition: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_kill_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _now()
    __table_args__ = (CheckConstraint("quantity >= 0", name="ck_blizzard_kill_counts_quantity"),)

class BlizzardEventKill(Base):
    """A boss kill Blizzard dated inside an event the member was part of: the event's host checklist starts
    with that dungeon ticked, and once the event credits the dungeon the kill is counted once, not twice."""
    __tablename__ = "blizzard_event_kills"
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id", ondelete="CASCADE"), primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"), primary_key=True)
    dungeon_key: Mapped[str] = mapped_column(String(96), primary_key=True)
    character_id: Mapped[int | None] = mapped_column(ForeignKey("characters.id", ondelete="SET NULL"))
    seen_at: Mapped[datetime] = _now()
