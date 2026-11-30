# QuestersBoard WoW package

The World of Warcraft game package for QuestersBoard, a Discord-connected
roster, event scheduler and moderated Chronicle for gaming communities.

QuestersBoard core runs any game. This package brings World of Warcraft to it:

- **The game:** editions, regions, rulesets and realms, races, classes, roles and the seed catalogs.
- **Who can join:** the faction, ruleset and realm rules for events.
- **Blizzard data:** character details, Battle.net links, item cards, boss kills, dungeon clears and
  Blizzard news.
- **Adventure Chronicler:** the add-on page, its version card and the import of its adventure logs into
  Chronicle stories.

## Requirements

- QuestersBoard core with package interface 1.13 or later. Core is licensed separately and isn't part of
  this repository.
- Your own Blizzard API client. Each community registers its own client and accepts
  [Blizzard's Developer API Terms of Use](https://www.blizzard.com/legal/a2989b50-5f16-43b1-abec-2ae17cc09dd6/blizzard-developer-api-terms-of-use).

## Install

Install it into core's environment, then switch it on in core's config:

```sh
pip install .
```

```toml
[packs]
enabled = ["wow"]
```

The `[blizzard]` settings and each edition's Blizzard details are described in core's example config.
Keep the client ID and secret in core's encrypted credentials, never in the config file.

## Licence

Copyright (c) 2026 iServeData.

AGPL-3.0, with an added permission to run it combined with QuestersBoard core. See [LICENSE](LICENSE).

World of Warcraft, Battle.net and Blizzard are trademarks of Blizzard Entertainment, Inc. This package
isn't made, endorsed or supported by Blizzard Entertainment.
