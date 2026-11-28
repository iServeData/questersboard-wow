"""What core reads about imported character details (packs.Profiles), answered by this package's modules."""

from __future__ import annotations

from questersboard.packs import Profiles


class WowProfiles(Profiles):
    def profile(self, s, character_id):
        from questersboard_wow.models import CharacterProfile
        return s.get(CharacterProfile, character_id)

    def with_profiles(self, s, member_id=None):
        from . import domain
        return domain.with_profiles(s, member_id)

    def effective_share(self, prof, ch, group):
        from . import domain
        return domain.effective_share(prof, ch, group)

    def viewer_guilds(self, s, member_id):
        from . import domain
        return domain.viewer_guilds(s, member_id)

    def visible_groups(self, prof, ch, viewer_id, vguilds):
        from . import domain
        return domain.visible_groups(prof, ch, viewer_id, vguilds)

    def shared_with_members(self, s, cfg, actor):
        from . import domain
        return domain.shared_with_members(s, cfg, actor)

    def guild_roster(self, s, cfg, actor, edition, region, guild_id):
        from . import domain
        return domain.guild_roster(s, cfg, actor, edition, region, guild_id)

    def filter_rows(self, rows, f):
        from . import domain
        return domain.filter_rows(rows, f)

    def tooltip_lines(self, tip):
        from ..items.domain import tooltip_lines
        return tooltip_lines(tip)

    def item_name(self, data):
        from . import domain
        return domain._label(data)

    def forget_character(self, s, character_id):
        from . import domain
        domain.drop_for_character(s, character_id)

    def guild_links(self, s, member_id):
        from . import domain
        return domain.my_guild_links(s, member_id)

    def portrait_state(self, groups, visible=None):
        from . import domain
        return domain.portrait_state(groups, visible)
