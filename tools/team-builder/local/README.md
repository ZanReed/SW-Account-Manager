# Local-only data

`build.py` reads two optional files from this folder. They are not in the repository because they are scraped
from third-party sites.

- `pve.json`: enemy stats per dungeon and stage, for the PvE pickers. Shape:
  `{"cairos": {"Giant's Keep": {"Abyss Hard": [{"w": 1, "n": "Water Golem", "el": "Water", "boss": false,
  "hp": 35610, "def": 1224, "spd": 119, "res": 50, "c": 2, "p": {"low_hp_reduction": [0.5, 40]}}]}},
  "dimhole": {...}, "raid": {...}}` (`w` wave, `c` count, `p` enemy passives as the optimizer's target keys).
- `logged.json`: reference teams for the "logged teams" picker, keyed by dungeon.

Without them the page still works: PvE modes ask for boss DEF, HP and element by hand.
