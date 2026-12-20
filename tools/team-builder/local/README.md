# Local-only data

`build.py` reads two optional files from this folder. They are gitignored.

- `pve.json`: replaces `../pve.json` (enemy stats per dungeon and stage, for the PvE pickers). Shape:
  `{"cairos": {"Giant's Keep": {"Abyss Hard": [{"w": 1, "n": "Water Golem", "el": "Water", "boss": false,
  "hp": 35610, "def": 1224, "spd": 119, "res": 50, "c": 2, "p": {"low_hp_reduction": [0.5, 40]}}]}},
  "dimhole": {...}, "raid": {...}}` (`w` wave, `c` count, `p` enemy passives as the optimizer's target keys).
- `logged.json`: reference teams for the "logged teams" picker, keyed by dungeon.

Without `logged.json` the logged-teams picker is hidden. Without any enemy data, PvE modes ask for boss DEF, HP and
element by hand.
