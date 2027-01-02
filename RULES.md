# Rules the tools follow

This is the rulebook behind `sw_review.py` and `team_optimizer.py`, in plain words. Where a rule is a number you might
disagree with, it is a setting (`python tools/sw_review.py --list-settings`, or the "settings" key of a team file).
Game mechanics here are restated in our own words; see the credits in the README.

## 1. Judging a rune box

**Your account sets the standard.** Runes are judged against the runes the account actually uses, slot by slot, not
against a universal bar.

What counts as in use:
- Runes saved in decks, arena defense, siege defense and RTA (World Arena) rune builds.
- Favorited World Arena units and their runes.
- A unit wearing fewer than 6 runes is not really used: its runes count as spare unless a saved deck or RTA build
  uses them.
- The rune box itself is partly storage and says nothing about use.
- A locked rune is a soft keep: flagged for a look, never told to sell. Locks can be out of date.

Default verdict lines:
- **Good spare**: at or above the in-use median efficiency for its slot, or 18+ speed.
- **Likely sell**: finished (+12 or more), below the bottom 10% of in-use runes for its slot, and under 12 speed.

**Always sell**
- Slot 2 with a flat HP / ATK / DEF main stat.
- A finished slot 4 or 6 with a flat main stat, unless it has 24+ speed.
- A finished slot 1 / 3 / 5 with none of SPD, CR or HP% (Rage, Blade and Fatal are judged on damage rolls instead).
- 5-star and lower runes.
- Fatal with an HP% or DEF% main stat.
- Weak sets (Focus, Enhance, Tolerance, Determination, Accuracy) under 18 speed. Strong accounts often keep nothing
  under 24 speed for these.

## 2. Efficiency and rune score

Efficiency follows the common SWGT-style formula: each substat as a share of its max roll, the main stat by grade,
divided by 2.8. Flat HP / ATK / DEF substats count at half weight.

- **Current**: as the rune stands, gems and grinds included.
- **Max (rolls)**: current + 0.2 for each upgrade roll left before +12.
- **Max Hero / Max Legend**: every grindable line at that grade's max grind and an existing gem raised to that grade's
  max gem (no new gem is invented). Ancient runes use the bigger ancient gem and grind ranges. Their starting rolls
  are bigger too, but their upgrade rolls are normal size.
- **With held grinds**: the best grindstone you actually own for each line (set-specific, Immemorial fits any set,
  ancient runes need ancient materials), at the middle of its range, only where it beats the current grind.

**Rune score**, for sorting sell candidates:

```
ROUND(((HP% + ATK% + DEF% + ACC% + RES%) / 40 + (SPD + CR) / 30 + CD / 35
       + HP / 1875 * 0.35 + (ATK + DEF) / 100 * 0.35) * 100)
```

(flat HP, ATK, DEF are flat substat values; % stats are substat percentages.)

## 3. What stats are worth

- Grindable stats (SPD, HP%, ATK%, DEF%) are the most valuable substats.
- Among the rest, CR and ACC are high value. RES counts in full only on a build that reaches 100. Everywhere else a RES
  substat counts at half weight (settings `RES_TARGET` and `RES_WEIGHT`; the half is this tool's number).
- CD is worth much less outside damage dealers, since it needs CR and scales off other stats. CD substats count at
  half weight on every set except the damage sets. A slot 4 CD main stat counts in full. CD counts in full on runes
  worn by a main damage dealer, whatever the set.
- CR benchmarks: 70 for a working bruiser, 85 for a sure crit with element advantage, 100 for endgame RTA and nukers. 70 is
  also a sure crit once a teammate's CRIT Rate buff is up.
- Violent siege bruisers and defenders that rely on crits are finished at 85 to 100 CR with only 50 to 65 CD (as the
  monster screen shows it). A CD slot 4 can work too.
- Damage over time teams with Haegang, and Lamiella with Amber, want no bonus crit rate. CR and CD count as zero on monsters
  that only play in those teams.
- Bombs scale off the planter's ATK. They can't crit or glance and ignore DEF and the elemental matchup, so CR and CD do nothing
  for bomb damage. ATK is read when the bomb is planted, and Brand on the target raises it. There are no crushing hits.
- Continuous damage takes 5% of the target's max HP per effect at the start of each of its turns. Shields soak it, Sath doubles
  it, and Groa passes half of it on to every other enemy (not in boss battles). A target holds 10 effects
  at most. A skill that blows them up deals every turn they have left. The final
  Abyss bosses and Trial of Ascension bosses are immune; Abyss mid-bosses such as Kuhn are not.
- Stat-granting passives and HP-scaling skills use the unit's base stats, not its runed totals.
- In RTA, DEF counts at 38.5% when scoring bulk (a DEF% roll is worth about 0.9 of an HP% roll). Units whose skills
  scale on DEF keep full DEF value.
- Sonia's skill 2 (Guard Crush) ignores DEF only when the target's DEF is 60% of her ATK or less. A unit is
  Sonia-proof when its combat DEF is above 60% of the enemy Sonia's unbuffed combat ATK (unit option `sonia_proof`,
  default 3,000 ATK). It is an RTA option: once she has an ATK buff nothing stays out of range, and siege traps are
  other units. A DEF break on the target still lets her through. Idea from Mark Nachazel's
  [Sonia proof calculator](https://github.com/marknach/sonia-proof-calculator).

## 4. Sets

- **Intangible** is premium: it can stand in for any set, so it is weighed against every set. One per build. It
  completes a set only when it is the build's only broken set (4 Fatal + 1 Blade + 1 Intangible completes Blade;
  3 Blade + 1 Guard + 1 Will + 1 Intangible completes nothing).
- **Damage sets** (Rage, Blade, Fatal, Swift, Vampire) want CR, CD, ATK%, ACC and SPD; flat ATK is fine. CD keeps full
  value. Fatal does not pair with HP% or DEF%. Fatal and Swift suit bombers (ATK, ACC, some speed). Swift also serves
  speed supports, so a Swift rune is kept if it works either way.
- **HP / DEF-scaling damage dealers** are built as bruisers even in RTA: about +20k bonus HP for DEF scalers, more for
  HP scalers. Their runes are judged as tank runes with some damage on top, CD at half weight.
- **PvP bruisers and defenders** in siege want Violent plus a complete second set: Will, Nemesis, Destroy, Revenge or Shield.
  Exceptions: monsters hurt by extra turns (Rina), triple Revenge (Chacha, Jultan), Despair on monsters that strip everyone. In PvP
  a complete second set is worth losing some stats. In PvE stats come first.
- **RTA core monsters** want Will first, except the fastest Swift monster. Nemesis or Revenge is fine on a support or stripper.
  Monsters that go second don't need Will.
- **Swift for speed races**: only the fastest set decides who goes first, and it can move between speed supports. Judge other
  Swift runes for nukers, or as Swift + Will in RTA.
- **One best damage set** goes to a slow nuker such as Lushen: 100 CR, then CD and ATK, no speed needed.
- Gaps are weighed by the siege and arena teams the account can field. Haegang teams need Will with Violent or Despair at 286
  combat speed; Lamiella teams are fine at 239.
- **Fight** (and Determination, Enhance) works like a leader skill: every completed set applies to the whole team and
  stacks. Fight is farmed to need: having no spare Fight is normal, not a gap.

**Reappraisal bases** (kept even when they look weak): Legend original grade only, sets Violent / Will / Swift /
Despair, innate CR or ACC (RES maybe). Never a SPD innate (SPD is better as a grindable substat). Intangible can't be
reappraised.

**Slot 2 SPD runes** are good with many grindable lines, or with strong rolls (about 2.5+) into CR or ACC. Strong
RES rolls count only when the rune fits a build that reaches 100 RES. They are compared against the slot 2 SPD runes in use at their max grind potential.

## 5. Gems and grinds

- A rune in use is a gem/grind candidate when it is under 100% now but reaches 100% at Max Hero or Max Legend.
- "Gem out" a dead line on a finished, ungemmed rune (a flat stat, or CD outside damage sets).
- Exception: on a slow nuker (an ATK damage dealer with 85+ CR and at most 25 speed from runes, such as Lushen) flat ATK is a good gem, in place
  of a SPD, HP or DEF line.
- "Regem" when a Legend gem would add about 3% efficiency or more. Regemming a line to the same stat keeps its grind.
- Grinding or gemming speed on a rune shared by speed-tuned decks changes every one of those tunes: the review warns.

## 6. Accuracy, resistance and glancing

- A debuff lands if the skill's chance procs and then beats resistance: resist chance = max(15%, target RES - ACC).
  RES caps at 100%, so 85% ACC is the useful maximum.
- When the enemy's RES isn't known, aim for: rift beasts 0, Rift Raid level 5 15, Labyrinth bosses on Hell 40, ToA 45, ToA Hell 55, Hall
  of Magic and Elemental Halls 60, PvP 85.
- Siege bruisers and defenders are fine with 20 to 40 ACC unless the enemy runs resistance. Strippers, damage over time and
  cleave debuffers still want 85.
- A glancing hit stops debuffs and attack bar reduction, except Despair's stun, whose chance is halved instead.
- Only non-damaging skills can't glance. Strips and cooldown resets never fail to a glance.

## 7. Speed and turn order

- Combat speed = base + rune speed + base x (lead + tower + Swift). Tick brackets at 7% per tick: 6 ticks = 239,
  5 = 286, 4 = 358, 3 = 477.
- Speed buff % = 30% x (1 + Speed Increasing Effect %), cut to a whole number. The buffed speed itself is not rounded
  for turn order.
- Chilling gains about 15 speed for each buff on him, before the speed buff multiplies: his own skill 2 (speed and crit rate)
  is worth (speed + 30) x 1.3. Will and Shield count from the start of the battle, so he moves earlier than his listed speed.
- Towers apply in RTA too, speed totem included.
- RTA speed leads aren't guaranteed (bans, leader pick): a team must move in the planned order with towers only and
  with towers plus its lead.
- The attack bar simulator gives each monster one move per tick; a fill goes to the lowest-bar ally (whole-percent
  compare, ties to the later slot); overfill above 100% moves first.

## 8. PvE teams

Judge a team as a **safe team** or a **speed team**. A safe team wins by staying alive: it needs enough effective HP, speed, CR
and ACC, and enemies are allowed to move. For solo Rift Raid level 5 a safe start is about 220k effective HP and 1,600 DEF in front,
120k behind, 220+ speed on healers and cleansers, and 15 ACC on debuffers. The rest of this section is about speed teams.

- A team works only if every planned kill happens on your builds. A missed kill is a miss, not "close enough".
- Damage varies about +-3% on a bell curve; a one-shot must survive the low roll (expected x 0.97 >= enemy HP).
  Multi-hit chains roll each hit separately.
- A team passes at 99%+ reliability. Then the optimizer hunts held grinds, gems and swaps that lower the fail chance.
- If an opening AoE leaves clean-up to another AoE, it must take over 70% of each enemy's HP.
- Random and multi-move kills are checked in the worst case (every pull and attack order), never on averages.
- Enemies should never move in a good speed team. A crystal turn in Giants is a failed run.
- Content bonuses on top of max buildings: 41% ATK and 20% HP/DEF base, 46/25 in Cairos, 46/40 in guild content. Guild content also adds +25% crit damage (Flag of Rage), for 50% with the crit damage tower.
- Boss passives the optimizer models: Giants golems' damage reduction under 50% HP (checked between hits of a
  multi-hit skill) and Fend Off counters; Necropolis reflect, Soul Barrier, the boss's revive (Fallen Immortal) and
  attack bar effects off on its wave (The Time of the Dead); Spiritual Realm halved CR and debuffs that land only on
  crits; Steel Fortress Steel Will and its shield; rift beasts' +50% damage from one element; Dimension Hole Guardian
  phases as separate waves and Sacreon's element switch; and others listed in `team_optimizer.py` (`target` keys).
- Julie's skill 3 hits 6 times, and her AI is sure to use it, only at full HP. Reflect damage from Necropolis golems has to be
  healed back before the next wave she opens: clearing a wave heals 20% of max HP (team key `wave_heal`), and the tool counts Shield sets at 15% of the wearer's base HP.
- Extra turns and full attack bars follow the skill's text. Sure ones always count. "If the enemy dies" counts where a planned
  kill ends on that move, "if it crits" at 100% crit rate, "at full HP" until the first enemy turn. Chance-based ones and ones
  that depend on the enemy are left out unless the player switches them on (unit key `extra_turns`).
- Kyle and Dhalsim (Water) attack twice per turn and deal +100% on a turn they get without having been attacked since the last.
  Either skill can come out on auto, so every mix is tried and the weakest one counts. Whether the +100% also applies on their
  first turn of a battle is not settled, so it is left out there (unit key `first_turn_bonus`).
- Spiritual Realm halves CRIT Rate on the boss wave only. Element advantage (+15%), a CRIT Rate buff (+30%) and +5% per buff
  gained are added after the halving. Waves 1 to 3 use the full rate.
- A planned kill is quoted by the chance that it happens before any enemy turn. "Every enemy dies in the end" is not a kill plan.
- On auto a monster may use either skill, so a kill made by one monster should work with S1 and S2. When one of them fails, the
  tool builds again for that one and keeps the other as a minimum (`weaker_skill`).
- Tanks and other supports keep the gear they use in most saved decks as long as no planned kill gets less sure,
  the move order holds and every minimum is met (`usual_gear`). Moving runes and artifacts for no extra kill is wasted effort.
- Between artifacts that leave every planned kill as sure, a damage dealer gets the ones that do more in the runs where DEF break
  misses or lands on the last hit (`break_miss`). Those are the runs that fail, and additional damage helps there because it
  ignores DEF. The gain has to be at least 3% and no smaller than what a normal run loses.
- A boss kill that names no attackers assumes everyone uses the highest ready skill. In auto most monsters pick at random, so the
  tool also plays the boss with random picks and reports how often it dies before the enemy turn after the planned kill, how
  often by the planned move, and which first pick costs the most (`random_skills`). It is a report and does not change the odds.
- The report says how much speed each monster can lose before the moves up to a planned kill change. A plan with none to
  spare breaks with one wrong rune.
- With planned kills the search is quick first, then wider for the monsters of a kill that misses (`search`).
- Only Julie (at full HP), Clara and Zerath are sure to open with their wave attack.
- A logged move order is only copied from the same awakening of each monster, and only if the first monster makes the kill that
  order relies on. Otherwise the monster that finishes the wave moves second.
- A one-shot is not always needed. If a teammate can finish what is left before the enemy moves, the others keep their long
  cooldowns for the bosses.
- Passives with no published size (Lucifer's Red Battlefield) are not counted, and the report says so.
- Teshar's Tempest is a second attack on all enemies after his own (3.7 x ATK). Enemies he does not aim at take only that hit,
  so plan them as a kill with his skill 3.
- Damage-taken effects add together before the 70% cap: Brand +25%, Mirinae +30%, element damage taken and the
  target's reductions. Dr. Matteo's x1.2 multiplies on top and leaves artifact additional damage alone. Fixed damage
  is not raised by the artifact "damage dealt on [element]" line.

## 9. Artifacts and relics

- Judge an artifact by the rolls in the one or two lines a monster really wants. Efficiency, score and grade don't decide: a
  green one with a roll in the right line beats a Legend without one. Most lines do nothing for a given monster.
- The bar is the account's own quality in that line. Starting out, one or two rolls are worth keeping. Spares that are as good
  as what is worn but outclassed by better ones with the same line are marked as surplus.
- Lines only a few monsters want (Bomb, co-op, many skill lines): keep only the best few per element or type.
  The review keeps 2 per line there and 5 per widely wanted line. Each kind of line, element and type has its own number
  (the `SPARE_` settings).
- Key for many: damage dealt on and taken from an element, additional damage by SPD, HP and ATK on multi-hit skills, and CRIT
  DMG of the main attack skill on Attack types. ATK UP effect is key on the type side when the team brings the buff.
- Skill Accuracy is key when one skill needs it. A monster that needs accuracy on every skill gets it from runes.
- Never key: Life Drain, CRIT DMG taken, own-turn single-target CRIT DMG, and the lines that no longer drop (stats by lost HP,
  HP and attack bar when revived).
- The main stat comes after the lines, except that a nuker's type artifact wants ATK. On the element side the right main stat is
  worth about 2 to 3% of an element line.
- Artifact lines are scored as the sum of all lines, not the best single line. Additional damage lines ignore DEF
  for the added part; units that deal damage mainly through artifacts get artifacts picked for that.
- Every hit carries the additional damage, so multi-hit skills get the most from those lines. Single-hit monsters can still
  want them when any extra damage beats a little more bulk (Tarnisha): that is the player's choice, `damage_first`.
- A tank built to face one element (siege, a boss) wants "damage taken from" that element; lines for other elements do
  nothing there (`vs_element`). What it is built to kill is a separate choice, for any monster: `attack_element`, with
  `attack_weight` for one that also fights other elements.
- The left (element) and right (type) artifact can serve different purposes. On crowd control monsters the right one often
  goes to skill accuracy while the left one carries damage or bulk (`left_artifact`, `right_artifact`).
- ATK relics go only on units dealing ATK-based damage. Supports and tanks get HP relics.

## 10. Data

- Monster and skill data: SWARFARM. `swarfarm_update.py` refreshes only what changed.
- Box space and rune economy are the player's call; the tools don't weigh them.
