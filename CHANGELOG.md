# Changelog

What changed for people who use or build on the tools, newest first. For the full detail behind a line, open the pull
request in brackets. For how the code fits together, see [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

**Which version do I have?** The first numbered heading in your copy of this file.

**What the numbers mean.** The tools are still before 1.0, so any version can change results. The middle number goes up
when builds, verdicts or kill chances can come out differently, or when something new is added. The last number goes up for
small fixes. Versions 0.1.0 to 0.5.0 were numbered afterwards from the project's history, one per day of work. Dates are New
Zealand time.

## [Unreleased]

- **Added:** this changelog, with version numbers, and a [walkthrough of the code](docs/HOW-IT-WORKS.md) with an example
  team you can run. ([#24])
- **Added:** the report says how much speed each monster can lose before the move order of a wave-by-wave plan changes.
  ([#25])
- **Added:** for a boss kill with nobody named, the report also says how often the boss dies in time when monsters pick skills
  at random, as they do on auto. The kill chance itself doesn't change. ([#29])
- **Added:** a [kit folder](kit/README.md) with the full kit as a zip and the guide to artifact lines. ([#31])
- **Added:** "Damage first" for tanks and bruisers (`"damage_first": true`): when damage and bulk compete, damage wins. For
  monsters such as Tarnisha, where extra damage is worth more than a little more bulk. ([#31])
- **Added:** "Built to face" an element for tanks and bruisers (`"vs_element": "Fire"`). Artifact lines against that element count
  in full and the other elements' don't count. ([#31])
- **Added:** "Built to kill" an element for any monster (`"attack_element": "Wind"`), with a weight for monsters that also fight
  other elements (`"attack_weight": 50`). Planned kills keep their real enemy. ([#31])
- **Added:** the number of spare artifacts to keep is a setting for each kind of line (damage dealt, damage taken, skill accuracy,
  bomb and so on), and each element and type can keep more or fewer. The report shows how many each setting kept. Before, there
  were two numbers for everything (`ARTS_MANY` and `ARTS_FEW`); they still work and set the new ones together. ([#32])
- **Added:** the left (element) and right (type) artifact can each be picked for damage or bulk on their own, and the right one also
  for accuracy, weighed by how much it helps debuffs land. ([#31])
- **Added:** bombs. They deal attack times the skill's multiplier, raised by skill-ups and the Bomb DMG artifact line, with no crit,
  DEF, element or glancing. Bombers are built for attack (crit counts for nothing), and a planned kill counts a bomb when the
  enemy has taken enough turns (`"enemy_turns"` on a hit, or the simulated turn order) or when a skill sets it off (Seara,
  Zibrolta, Carrack). Brand on the target raises them. Bombs whose size isn't in the monster data
  need `"bomb_mult"`. ([#33])
- **Added:** built-in bomb sizes for John's skill 3 (4.5 times attack) and Figaro's passive (5 times attack, from one player's test). ([#34])
- **Added:** continuous damage in planned kills: 5% of max HP per effect on each enemy turn, as often as it lands, at most 10
  effects. Shields soak it, Sath doubles it, and Groa's spread hits the rest of the wave outside boss battles.
  Blowing it up deals all the turns it has left. Final Abyss bosses and Trial of Ascension bosses are immune. ([#33])
- **Added:** a deep search (`"search": "deep"`, or "Deep" under Search in the Team builder). After the normal search it looks for the
  very best build of every monster, tries trades between teammates, and says how much better each build could still get. It
  takes minutes per monster, so the normal search stays the default. ([#36])
- **Changed:** the deep search now proves the best runes for most bruisers, in seconds where it used to run out of time, and it
  finds better builds for monsters that only just reach their speed minimum. ([#38])
- **Added:** when a deep search still runs out of time, the result card says why and offers to search that one monster again:
  for longer, or for longer with its main stats kept. Team files can set the time per monster (`"deep_seconds"`) and a build to
  start from (`"deep_start"`). ([#38])
- **Changed:** artifact verdicts now count rolls in the lines a monster really wants. Efficiency, score and grade no longer decide,
  so many verdicts come out differently. New verdicts: surplus, and likely sell as a duplicate. ([#31])
- **Changed:** the artifact numbers in the review settings are new. Your saved changes to the old ones are dropped. ([#31])
- **Changed:** builds for additional damage now count how many times each skill hits, so single-hit monsters get less out of those
  lines and may pick other damage instead. ([#31])
- **Changed:** in teams with planned kills, tanks and speed supports keep the gear from most of their saved decks, unless a
  swap makes a kill more likely. You can turn this off for the team or for one monster. ([#25])
- **Changed:** teams with planned kills get a quick search first, then a wider one only for the monsters whose kill misses.
  ([#25], [#26])
- **Changed:** when several artifacts leave every planned kill as likely, damage dealers get the ones that do more in runs
  where DEF break misses or lands late. You can turn this off with `"break_miss": false` in the team file. ([#28])
- **Changed:** Liam's skill 3 ignores all DEF once the target has lost 60% of its HP. It was 58%. ([#27])
- **Changed:** the rune review counts RES substats at half weight, except on builds that reach 100 RES and spares that fit one.
  Strong RES rolls no longer make a slot 2 SPD rune a good spare on their own. ([#30])
- **Changed:** CR and CD count as zero on monsters that only play in Haegang damage over time teams or with Lamiella and Amber. ([#30])
- **Changed:** flat ATK is suggested as a gem on slow nukers such as Lushen. ([#30])
- **Changed:** the "Tank healer" and "Speed booster" styles no longer aim for 70 RES, and the Team builder's debuffer preset
  asks for the accuracy its content needs. ([#30])
- **Added:** the review counts RTA builds with Will and lists Violent siege defenders without a complete second set. ([#30])
- **Added:** "Stats and sets to aim for" in the Team builder for siege, RTA, arena, raids, rift beasts, Labyrinth and ToA. ([#30])
- **Fixed:** Teshar's Tempest, the second hit on every enemy after his own attack, now counts in planned kills. ([#27])
- **Fixed:** an ATK buff given to one ally was left out when a teammate who buffs everyone had not moved yet. ([#27])
- **Fixed:** the "Pure" enemies in Spiritual Realm have no element. ([#27])
- **Changed:** Chilling's speed grows by 15 for each buff on him in the simulated turn order: his own speed and crit buffs,
  teammates' buffs that always land, Will and Shield sets. The turn order lists the change. His damage doesn't count it, and
  neither do stolen buffs. `atb_sim.py` also no longer gives him a permanent speed buff. ([#35])

## [0.5.0] (2026-12-25)

- **Added:** when a planned kill works with one of a monster's skills but not the other, the team is built again for the
  skill that fails. The new build is kept only if every kill still works. Such runs take longer. ([#21])
- **Added:** plans where one kill starts after another on the same wave, such as a side crystal and then the boss. ([#21])
- **Added:** a skill can be left short of max on purpose, for teams that need its longer cooldown. ([#21])
- **Added:** a warning when a wave waits for teammates it doesn't need before its finisher moves. ([#21])
- **Added:** a warning when a logged team used a different awakening of a monster than yours. ([#22])
- **Added:** "What to watch for" tips for each Cairos dungeon in the Team builder. ([#23])
- **Changed:** Brand from a multi-hit skill now helps the later hits of that same skill. ([#21])
- **Fixed:** Spiritual Realm halved your crit rate on every wave. It is now only the boss wave, so builds there need less
  crit rate. This is worked out from how clearing teams are built, not from the skill text. ([#23])
- **Fixed:** damage boosts made hits on Giant's Keep golems read too high. ([#23])

## [0.4.0] (2026-12-24)

This version changes most kill chances, because damage was checked against real hits.

- **Added:** Boomerang Warrior and Chakram Dancer attack together in planned kills without being listed. ([#12])
- **Added:** allies called by Team Up skills, such as Icaru's and Raoq's, count in planned kills. ([#20])
- **Added:** extra turns and full attack bars follow each skill's text, including Kyle's and Dhalsim's two moves. ([#18])
- **Added:** a Homunculus uses the skills yours has learned. ([#12])
- **Added:** a planned kill with nobody named takes its attackers from the simulated turn order. ([#14])
- **Added:** kill checks make sure Julie is back at full HP before a wave she opens, counting reflect damage, healing between
  waves and Shield sets. ([#16])
- **Added:** the report says when finished builds break the planned move order, when a monster moves again before the enemy,
  when another skill would do better, and why a reading may be cautious. ([#15], [#17], [#19])
- **Changed:** each damage dealer is scored against the enemy it is planned to kill, and on the chance of the kill when it has
  to kill alone. Dungeon teams can get different builds than before. ([#14])
- **Changed:** Fight sets on supports count for what they give the damage dealers in PvE. ([#14])
- **Changed:** damage for Liam's skill 3, Agrius, Female Warrior, co-op attacks, and skills that grow with buffs, debuffs or
  their own crit damage. ([#12])
- **Changed:** siege and guild war include the guild flag's +25% crit damage. ([#12])
- **Changed:** Dimension Hole level 5 uses stats measured in real runs. Most HP there is 15 to 35% lower. ([#12])
- **Fixed:** fewer false "no build" results when two tight minimums meet. ([#14])

## [0.3.0] (2026-12-23)

- **Added:** planned kills find the teammates that can break DEF, and count the break only as often as it lands and only
  for hits after it. A break you set by hand is marked as assumed. ([#6])
- **Added:** each result card shows all six runes and both artifacts, where each one is now, and which saved build it is
  compared with. You can switch that build. ([#7])
- **Added:** a Sonia-proof option for RTA, which keeps a monster's DEF too high for Sonia's skill 2 to ignore. ([#3])
- **Added:** more boss mechanics for Necropolis, Spiritual Realm, Steel Fortress, rift beasts and Sacreon. ([#10])
- **Added:** buff block as a planned debuff, which stops the Steel Fortress boss getting its shield and buffs back. ([#11])
- **Added:** monsters in storage and base 2 to 3 star monsters count as owned when you load a logged team. ([#10])
- **Added:** a "For site owners" section and rules for fetching data politely in the README. ([#2])
- **Changed:** builds are scored against full DEF unless someone is planned to break it. ([#6])
- **Changed:** Brand and damage taken effects add together before the 70% cap, instead of multiplying. ([#10])
- **Changed:** Restore relics count only on monsters that heal or shield. ([#10])
- **Changed:** every swing of a DEF breaker rolls again, and the report shows what happens when the first one misses. ([#8])
- **Fixed:** a planned kill on a wave enemy took on the boss's passives. ([#10])

## [0.2.0] (2026-12-22)

- **Added:** big RTA boxes are easy to move around: favorites first, groups by element, search, filters, and a "Favorites
  only" button. ([#4])
- **Added:** build styles, a way to pick a direction such as "Tanky bruiser" instead of typing numbers. ([#4])
- **Added:** a move order panel at the top of Monsters, a jump bar, and one button that adds a planned kill for each wave. ([#5])
- **Changed:** outside RTA, teammates with the same speed move in team slot order, so a speed gap of 0 is allowed. ([#5])
- **Fixed:** a high-priority monster could take a speed that left the next one in the move order with no possible build. ([#5])

## [0.1.0] (2026-12-21)

First public version. ([#1])

- Rune and artifact review with a verdict and reason for every piece.
- Team optimizer with speed rules, turn order, debuff odds, planned kills and a success rate.
- Attack bar simulator, and a Team builder page that runs everything in the browser.
- Monster data from SWARFARM, and enemy stats from SWGT.
- Tests on a made-up account, and an MIT license.

[Unreleased]: https://github.com/ZanReed/SW-Account-Manager/compare/4a4221ee5addd90032ef9bdc405663b2211fd3eb...main
[0.5.0]: https://github.com/ZanReed/SW-Account-Manager/compare/c60fde47c14604c7d8da245671acc3bcc8d19d54...4a4221ee5addd90032ef9bdc405663b2211fd3eb
[0.4.0]: https://github.com/ZanReed/SW-Account-Manager/compare/90706ae7dfd73eada983ffd1bdff7f803c4cbc5f...c60fde47c14604c7d8da245671acc3bcc8d19d54
[0.3.0]: https://github.com/ZanReed/SW-Account-Manager/compare/3366a6f0bb7d7348a419a1f42724da6eb3a4a65f...90706ae7dfd73eada983ffd1bdff7f803c4cbc5f
[0.2.0]: https://github.com/ZanReed/SW-Account-Manager/compare/495cb47036e721706f779bf68ddbddc85e7a591a...3366a6f0bb7d7348a419a1f42724da6eb3a4a65f
[0.1.0]: https://github.com/ZanReed/SW-Account-Manager/tree/495cb47036e721706f779bf68ddbddc85e7a591a
[#1]: https://github.com/ZanReed/SW-Account-Manager/pull/1
[#2]: https://github.com/ZanReed/SW-Account-Manager/pull/2
[#3]: https://github.com/ZanReed/SW-Account-Manager/pull/3
[#4]: https://github.com/ZanReed/SW-Account-Manager/pull/4
[#5]: https://github.com/ZanReed/SW-Account-Manager/pull/5
[#6]: https://github.com/ZanReed/SW-Account-Manager/pull/6
[#7]: https://github.com/ZanReed/SW-Account-Manager/pull/7
[#8]: https://github.com/ZanReed/SW-Account-Manager/pull/8
[#10]: https://github.com/ZanReed/SW-Account-Manager/pull/10
[#11]: https://github.com/ZanReed/SW-Account-Manager/pull/11
[#12]: https://github.com/ZanReed/SW-Account-Manager/pull/12
[#14]: https://github.com/ZanReed/SW-Account-Manager/pull/14
[#15]: https://github.com/ZanReed/SW-Account-Manager/pull/15
[#16]: https://github.com/ZanReed/SW-Account-Manager/pull/16
[#17]: https://github.com/ZanReed/SW-Account-Manager/pull/17
[#18]: https://github.com/ZanReed/SW-Account-Manager/pull/18
[#19]: https://github.com/ZanReed/SW-Account-Manager/pull/19
[#20]: https://github.com/ZanReed/SW-Account-Manager/pull/20
[#21]: https://github.com/ZanReed/SW-Account-Manager/pull/21
[#22]: https://github.com/ZanReed/SW-Account-Manager/pull/22
[#23]: https://github.com/ZanReed/SW-Account-Manager/pull/23
[#24]: https://github.com/ZanReed/SW-Account-Manager/pull/24
[#25]: https://github.com/ZanReed/SW-Account-Manager/pull/25
[#26]: https://github.com/ZanReed/SW-Account-Manager/pull/26
[#27]: https://github.com/ZanReed/SW-Account-Manager/pull/27
[#28]: https://github.com/ZanReed/SW-Account-Manager/pull/28
[#29]: https://github.com/ZanReed/SW-Account-Manager/pull/29
[#30]: https://github.com/ZanReed/SW-Account-Manager/pull/30
[#31]: https://github.com/ZanReed/SW-Account-Manager/pull/31
[#32]: https://github.com/ZanReed/SW-Account-Manager/pull/32
[#33]: https://github.com/ZanReed/SW-Account-Manager/pull/33
[#34]: https://github.com/ZanReed/SW-Account-Manager/pull/34
[#35]: https://github.com/ZanReed/SW-Account-Manager/pull/35
[#36]: https://github.com/ZanReed/SW-Account-Manager/pull/36
[#38]: https://github.com/ZanReed/SW-Account-Manager/pull/38
