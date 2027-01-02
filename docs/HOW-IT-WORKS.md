# How the code works

A guided read of the code, from your export file to a finished report. It is for anyone who wants to check how a number
was made, or change how it is made. You need to know the game. You don't need to know Python well, but it helps for the
code links.

- What the rules are, and why: [RULES.md](../RULES.md).
- How to run the tools: [README.md](../README.md).
- What changed and when: [CHANGELOG.md](../CHANGELOG.md).

Functions are named instead of line numbers, because line numbers move. To find one:
`grep -n "def beam" tools/team_optimizer.py`. The numbers in the examples are from 27 December 2026 and will drift as
the tools improve.

**Contents**

1. [The short version](#1-the-short-version)
2. [Which file does what](#2-which-file-does-what)
3. [One team, from start to finish](#3-one-team-from-start-to-finish)
4. [The rune review](#4-the-rune-review)
5. [The browser app](#5-the-browser-app)
6. [Where the game data comes from](#6-where-the-game-data-comes-from)
7. [How the tests keep it honest](#7-how-the-tests-keep-it-honest)
8. [I want to change something: where do I look?](#8-i-want-to-change-something-where-do-i-look)
9. [Things in the code that will confuse you](#9-things-in-the-code-that-will-confuse-you)
10. [What it does not do](#10-what-it-does-not-do)

## 1. The short version

There are two tools, and one web page that runs both.

- **The rune review** (`sw_review.py`) reads your export, works out how good the runes you *actually use* are, and judges
  every other rune against that.
- **The team optimizer** (`team_optimizer.py`) reads your export and a description of a team. It picks runes, artifacts
  and relics for each monster, one monster at a time. It then plays the opening moves and rolls each planned kill 20,000
  times to say how often the plan works.

Everything runs on your own machine. The optimizer never uses the network.

```mermaid
flowchart TD
    E[SWEX export] --> R[sw_review.py]
    E --> A[Account: usable runes, artifacts, relics]
    T[Team file] --> U[Unit and Ctx: each monster, plus team settings]
    M[Monster data] --> U
    M --> R
    A --> S
    U --> S[Search: best build for one monster at a time]
    S --> P[Second passes: retry, trade-back, aura sets]
    P --> O[Turn order simulation]
    O --> K[Kill checks: 20,000 rolls per planned kill]
    K -->|a kill misses, or supports can keep their gear| S
    K --> W[Report]
    R --> V[Verdict for every rune and artifact]
    V --> H[Report]
```

## 2. Which file does what

| File | Job | Start reading at |
| --- | --- | --- |
| `tools/team_optimizer.py` | Picks builds and checks PvE plans | `main`, then `optimise` and `_optimise` |
| `tools/sw_review.py` | Judges runes and artifacts | `main`, then `Review.runes` and `Review.judge` |
| `tools/atb_sim.py` | Attack bar simulator you can run by itself | `simulate_plan` |
| `tools/sw_html.py` | Turns results into offline web pages. It makes no judgments | `write_review`, `write_team` |
| `tools/swarfarm_update.py` | Refreshes monster data. The only Python file that uses the network | `Client`, `fetch_missing` |
| `tools/team-builder/app.html` | The browser app: form, results and a small Python driver | `teamFile`, `start_run`, `onMsg` |
| `tools/team-builder/build.py` | Packs the app, tools and data into one page | top to bottom, about 100 lines |

`team_optimizer.py` is the big one, at over 4,000 lines. The start of the file is mostly tables of game facts, such as
which skills ignore DEF, always crit or give an extra turn. The logic starts at the "monster data" heading. The function
at its centre, `_optimise`, builds and checks the team once. It is long but runs in the order of steps 1 to 8 below. The
short `optimise` around it decides whether to run it again (step 9).

## 3. One team, from start to finish

The rest of this section follows one real run, on the made-up test account that ships with the repository. You can run
it yourself in under a minute:

```sh
python tools/team_optimizer.py tests/fixtures/synthetic-export.json --team docs/example-team.json --out my-report
```

The team is Bernard, Galleon and Julie. The plan is for Julie's skill 3 to kill a Water Golem in wave 1 after Galleon
breaks its DEF. The important parts of [example-team.json](example-team.json):

```json
"turn_order": ["Bernard", "Galleon", "Julie"],
"units": [
  {"name": "Bernard", "awaken": 2, "goal": "speed"},
  {"name": "Galleon", "goal": "bruiser", "floors": {"ACC": 35, "CR": 0}, "acc_skill": 3},
  {"name": "Julie", "goal": "damage", "skill": 3}
],
"kill_checks": [{"name": "Wave 1 golem",
  "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50, "low_hp_reduction": [0.5, 40]},
  "attackers": [{"unit": "Julie", "skill": 3}],
  "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break"}]}]
```

`low_hp_reduction: [0.5, 40]` is the golem's passive: it takes 40% less damage while under 50% HP. Every key a team file
can use is listed in `TEAM_HELP`, which `--help` prints.

### Step 1: read the export (`Account`)

`Account` turns the raw export into lists the search can use.

- **Runes:** only 6-star runes at +12 or higher are kept (`Account._addr`). Others could still change with upgrades, so
  they have no final stats to score. In the example, 229 of 420 runes qualify.
- **Artifacts:** level 12 or higher.
- **Relics:** all of them. A relic can sit on many monsters at once, so relics never run out.
- **Who uses what:** `Account.use` remembers which decks, RTA builds and siege defenses each piece belongs to. By default
  the search may take a rune from any monster. In content where monsters share one rune pool, such as RTA, the team
  file's `pool` key keeps runes that others in that pool use off limits.

Each rune becomes one row of 11 numbers: HP, HP%, ATK, ATK%, DEF, DEF%, SPD, CR, CD, RES, ACC. Main stat, innate,
substats and grinds are all added into that row. A six-rune build is then just the sum of six rows, which is what makes
the search fast.

### Step 2: understand the monsters and the team (`Unit`, `Ctx`)

`Unit` finds each monster in your export and attaches its base stats and skills. If you own several copies, it prefers
the one with the higher awakening, then stars, level and use in decks. Skills are treated as fully skilled up unless the
team file says otherwise.

`Ctx` holds what the whole team shares: content type, towers and buildings, leader skill, the default enemy, and passives
that help teammates.

Two things are worked out *before* any runes are picked, because they change which runes are best:

- **Which enemy each damage dealer is scored against** (`plan_targets`). Julie is planned to kill the golem, so she is
  scored against its DEF and HP and not against some other boss.
- **How often DEF break will be up** (`plan_def_break`). Galleon's skill 3 has a 75% rate, which skill-ups raise to 100%.
  With his 35 ACC minimum against 50 RES, resistance is at its lowest possible 15%. So Julie's build score counts DEF
  break 85% of the time. If nobody is planned to break DEF, builds are scored against full DEF.

### Step 3: turn a build into a score (`make_fn`)

This is the heart of the optimizer. `make_fn` returns a function, called `fn` in the code, that takes thousands of builds
at once. For each build it gives a score and says whether it is allowed. It has three parts.

**Stats** (`stats`, inside `make_fn`). Base stats plus runes, sets, artifacts, relic, buildings, leader skill and
teammates' aura sets. `set_flags`, `two_set_counts` and `intangible_usable` decide which sets are complete, including the
rule that an Intangible rune only completes a set when it is the build's only broken one.

**Damage** (`damage`, inside `make_fn`). Here is one critical hit of Julie's skill 3, using her final build:

| Step | Value |
| --- | --- |
| ATK, from the stats above | 3,046 |
| ATK buff: 50%, raised 6% by an artifact line, rounded down to 53% | x 1.53 |
| Skill multiplier per hit | x 1.2 |
| Crit: 1 + 189% crit damage + 15% from skill-ups | x 3.04 |
| Golem DEF: 1,224 cut by 70% is 367, then 1000 / (1140 + 3.5 x 367) | x 0.412 |
| **Skill damage for one hit** | **about 7,009** |
| Artifact additional damage, which ignores DEF | + 1,275 |
| **Total for one hit** | **about 8,284** |

The skill hits six times, and the loop checks the enemy's HP before each hit. Three hits take the golem under half HP, so
its passive cuts hits 4 to 6 to about 4,970 each. Six crits add up to 39,763, which beats its 35,610 HP. Simply
multiplying one hit by six would give 49,704, about 25% too much. That is why damage is worked out hit by hit.

**Score** (`fn`, at the end of `make_fn`). It depends on the monster's goal:

| Goal | Score |
| --- | --- |
| `speed` | Combat speed first. Bulk only breaks ties |
| `damage` | Expected damage of the chosen skill |
| `bruiser` | Damage multiplied by bulk |
| `tank` | Bulk (`ehp`: HP and DEF combined, plus damage reduction) |

When one monster has to make a planned kill alone, as Julie does here, extra average damage past the kill is nearly
worthless. The score then switches to the *chance* of the kill (`kill_value`).

A build is not allowed if it misses a minimum from the team file, uses a set you ruled out, or falls outside its speed
range. Softer wishes, such as build styles, lower the score instead of forbidding the build.

### Step 4: search the runes (`beam`, `refine`)

With 229 runes, Julie alone has about 2.9 billion possible builds. A real account has far more. So the search narrows
them in three moves.

1. **Drop runes that can't win** (`pareto`). Within each slot and set, a rune that is equal or worse than another in every
   stat that matters is removed. For Julie, this cuts 229 candidates to 173. On a big account, each set then keeps
   only its best runes per slot.
2. **Fill slots one at a time, keeping only the best** (`beam`). This is called a beam search. After slot 1 it has 29
   partial builds, and slot 2 makes about 700. From there it keeps only the best of each group, and throws the rest away.
   - Partial builds are compared as if every empty slot got the best value of every stat. This is too generous on
     purpose, so a build is only ruled out when it truly can't meet a limit.
   - Partial builds with different set counts are kept in separate groups. Without that, a half-finished Violent set
     would lose to a pile of strong broken runes and never get finished.
3. **Try swaps** (`refine`). Take the winner, and test replacing every one or two runes. Repeat until nothing improves.

How much is kept depends on the run (`search_width`). When the team has planned kills, the first search is a quick one:

| Search | Best runes per set and slot | Partial builds per group | Partial builds in all |
| --- | --- | --- | --- |
| Quick: the first search when there are planned kills | 20 | 150 | 5,000 |
| Normal: teams without planned kills | 80 | 600 | 20,000 |
| Wide: only for a monster whose planned kill misses (step 9) | 240 | 1,800 | 60,000 |

This finds a very good build, not a guaranteed best one. A test compares the normal search with checking every
combination on six small random boxes, and it must find the best score there to within 0.2%.

The **deep search** closes that gap when the player asks for it (step 9).

If no build passes the limits, the search runs once more, steered toward the limits instead of the score. Only after
that does it say "no build".

**Artifacts and relics** (`pick_arts`, `pick_relic`). Runes and artifacts affect each other, so they take turns. Pick
runes, then the best artifacts for those runes, then runes again with those artifacts, up to three rounds. It stops early
when nothing changes.

### Step 5: respect the speed order (`build_once`, inside `_optimise`)

Before each search, the code works out the speed range that monster is allowed:

- **From monsters already built.** Galleon must be slower than Bernard's 262, so at most 261.
- **From monsters not built yet.** `chain_lo` and `chain_hi` keep room for them, so a fast early pick doesn't leave the
  next monster an impossible gap.
- **From attack bar boosts.** Bernard fills everyone's attack bar by 34.5% and gives a speed buff. `min_speed_at` finds
  how slow Galleon can be and still move right behind him, before an enemy as fast as Bernard. The answer is 184, so
  Galleon's range is 184 to 261.

### Step 6: build the whole team

Monsters are built one at a time, and a rune that has been taken is gone. That makes the order matter: highest `priority`
first, then the order in the file. Several passes repair the damage a fixed order can do.

1. **First pass** (`build_pass`). Bernard and Galleon get builds, and Galleon ends at 185 speed. Now Julie is stuck. To
   move right after him behind Bernard's boost she needs at least 187, but the default gap of 5 allows her 180 at most.
   No build can do both.
2. **Retry with the failures first.** The team is built again starting with Julie, and this time all three get a build.
   The second try is kept only if more monsters end up with one.
3. **Trade-back** (only when `trade_back` is on). Each monster is rebuilt as if it could take any teammate's runes. The
   monsters it took from are rebuilt too. The trade is kept only if the team gains and nobody loses too much.
4. **Aura sets.** Fight and similar sets help the whole team, but early monsters were scored before later ones completed
   theirs. So every finished build is scored again with the final team's sets.

The retry has a cost you can see in this report. Built first, Julie was only held to the speed of monsters that existed
at that point, which was none. The report says the order holds against the golem's 119 speed, but breaks if an enemy has
210. The tool prints that instead of hiding it.

### Step 7: play the opening moves (`turn_sim`, `atb_simulate`)

With the final speeds known, the attack bars are simulated tick by tick. In Cairos dungeons every monster gains 7% of its
combat speed each tick. When someone reaches 100%, the highest bar moves, and its skill's effects apply. The result for
the example:

> 1\. Bernard S3, 2. Galleon S3, 3. Julie S3, 4. Bernard S2, 5. Water Golem (ENEMY), 6. Galleon S2

This list decides what counts in the next step. `time_debuffs` and `time_buffs` compare it with the plan. A DEF break only
helps hits that come after it, and a buff only helps while it lasts. When a dungeon is planned wave by wave, bars reset
between waves and cooldowns carry over. Buffs are counted for Chilling, who gains speed with each one (`SPD_PER_BUFF`).

For those wave-by-wave plans, `speed_slack` then plays the moves again with one monster a little slower each time, up to 10
speed. The report says how much speed each monster can lose before the order changes. A monster with none to spare breaks
the plan with one wrong rune.

### Step 8: roll the kills (`kill_checks`)

Each planned kill is played 20,000 times (`KILL_SAMPLES`). In every run:

- each debuff lands or gets resisted,
- each hit rolls for a glancing hit, then for a crit,
- each hit's skill damage rolls 3% up or down, on a bell-shaped curve,
- the enemy's own mechanics apply, such as shields, barriers and revives.

The chance of the kill is the share of runs where the enemy's HP runs out. In the example:

> Julie S3 deal about 35,323 (unlucky 1 in 100: 21,310) against 35,610 HP: happens 70.1% of the time.

The report also explains why. With DEF break the kill happens 82.7% of the time, and without it never. Since the DEF break
only lands about 85% of the time, that leaves about 70%.

Compare that with the average: 35,323 damage against 35,610 HP looks like a near miss every time. Rolling every hit shows
it is really a kill about seven times out of ten. This is why the tool never judges a plan on average damage.

The chances of all planned kills are multiplied into one success rate. Under 99% (`RELIABLE_RATE`), the team is marked as
not reliable. Where something is random and can't be known, such as which ally joins a team-up attack, the kill is judged
on the worst case.

### Step 9: go back and improve (`optimise`)

One run of steps 2 to 8 is not always the end. `optimise` looks at the kill chances and may build again, in this order. Every
new version has to prove itself against the old one, or it is thrown away.

1. **Search wider where a kill misses** (`widen_pass`). A wide search can take minutes per monster, so it is only spent on
   the one or two monsters whose kill is under 99%. If more monsters miss, or some have no build, they get the normal
   search instead. Everyone else keeps their build. The monster may keep the speed it had, even outside its speed range,
   as long as the simulated moves stay the same. A kill that fails only because of the move order is skipped, since more
   damage can't fix that.
2. **Check the weaker skill** (`weaker_skill_pass`). On auto, a monster may use either skill. If a kill works with one skill
   but not the other, the team is built again for the skill that fails. The new build is kept only if every kill still
   works.
   With `"search": "deep"`, the deep search comes next (`deep_pass`, see below).
3. **Prepare for a missed DEF break** (`break_miss_pass`). The runs that fail are mostly the ones where DEF break misses or
   lands late. Between artifacts that leave every planned kill as sure, a damage dealer gets the ones that do more in those
   runs. The gain must be at least 3%, and no smaller than what a normal run loses.
4. **Give supports their usual gear back** (`usual_gear_pass`). For tanks and speed supports, it tries the runes and
   artifacts they carry in most of their saved decks, then the artifacts alone. The gear is kept only when no planned kill
   gets less sure, the moves stay the same and every minimum holds. That saves you from moving gear for nothing.

Passes 3 and 4 change the gear of a finished team and hold everything else still. `held_attempt` does that and refuses any
change that breaks something.

One last check only adds a line to the report. When a boss kill names no attackers, the plan assumes every monster uses its
highest ready skill. In auto, most monsters pick at random, so `random_skill_check` replays the boss 60 times with random
picks. It reports how often the boss still dies in time, and which first pick costs the most. The kill chance itself stays
the same.

In the example, two of these passes do something you can see in the report:

- *"Wider search for Julie: all planned kills together went from 68.2% to 70.1%."* The wide search found her a new
  slot 5 and slot 6 rune. Her average damage went *down* a little, from 35,431 to 35,323, but the kill happens more often.
  That is the kill-chance score from step 3 at work.
- *"Usual gear kept: Bernard (artifacts)."* The search had picked two artifacts from storage for him. His usual ones do the
  job just as well: his speed is the same, and the kill stays at 70.1%.

#### The deep search (`deep_pass`, `deep_gear`, `ExactRunes`)

The normal search can lose the best build on the way. The deep search starts from its result and keeps it unless the team as a
whole gets better. It has three layers:

- **Runes for one monster** (`ExactRunes`). Runes that another rune of the same set and slot beats or ties on every stat go
  first. Then the search turns the score into a question of weight: give every stat a price, and a build that beats the best
  one so far must be worth at least a certain amount at those prices. Partial builds that can't reach that amount, even with
  the most valuable runes left, are dropped. This is safe, unlike the beam. When nothing is left, the build in hand is proven
  to be the best. If that takes too long, the same sum gives a limit, such as "other runes could add at most 1%".
  `climb` first runs this with amounts that are only very likely right. That takes seconds and nearly always finds the best
  build. `solve` then makes the amounts certain (`level_min`), which is what the proof needs.
- **Artifacts and relic** (`deep_gear`). Runes and artifacts take turns again, and then the next best artifact and relic
  combinations each get their own best runes. This part is not proven: the limit is for the runes, with the artifacts and
  relic held. The time that is left goes to the proof. If it runs out, `deep_wide` says what made the search long and which main
  stats to fix, and the builder offers that as a button. In tests the cause was nearly always a speed minimum that the build
  only just reached.
- **The team** (the deep section in `_optimise`). Each monster is built from the runes its teammates leave. Then each one gets
  first pick of everything, which shows how far it is from the best it could ever have. If that is worth it, it takes those
  runes, and the monsters it took them from are built again. The trade stands when the changes add up to a gain and nobody
  loses more than the limit for trades. A monster built for speed never loses speed this way.

With planned kills, the deep result is kept only when the kills are at least as sure as before.

When `upgrade_hunt` is on, the report also tries the grindstones and gems you own on the chosen runes, and lists the ones
that raise the success rate most. It leaves speed alone on runes that several decks share.

### Step 10: write the report (`write_report`)

It writes `team-report.md`, `team-runes.csv`, `team-report.json` and `team-report.html`. Along the way, every step has
added plain sentences to a list called `notes`: assumptions, broken rules and things not counted. If the tool guessed
something, it should be in that list. Please keep that habit when you add code.

## 4. The rune review

`sw_review.py` answers a different question: which runes are worth keeping? It has no search and needs only the Python
standard library.

1. **Find what you use** (`Review.saved_builds`). Runes in decks, arena and siege defense, RTA builds, and on favorited
   World Arena monsters. A build counts only if it has all six runes. If the export has almost no saved builds, every
   fully runed monster counts instead, and the summary says so.
2. **Measure every rune** (`Review.norm`, `Review.effs`, `Review.rscore`). Efficiency now, with all upgrades, with the best
   grinds and gems, and with the grinds you own. Also the rune score.
3. **Set your standard** (`Review.runes`). For each slot, take the efficiency of the runes in use and find the bottom 10%,
   the bottom 25% and the median.
4. **Judge the rest** (`Review.judge`). It is a list of rules read from top to bottom, and the first one that fits wins:
   always-sell rules, then reappraisal bases, unfinished runes, slot 2 speed, damage sets, weak sets, and last the
   comparison with your standard. Swift and Vampire runes get a second look as damage runes. A locked rune is marked for a
   check, never as a plain sell.
5. **Do the same for artifacts** (`Review.artifacts`). `Review.profile` works out which artifact lines each monster wants
   from its stats and skills. Spare artifacts are then matched to the monsters they fit best. Of each line,
   only the best few per element or type are kept: `spare_cap` adds the line's `SPARE_` setting to the one of the element or type.

An example from the test account, a +15 Guard slot 2 DEF% rune with HP% 8+5, SPD 4, HP 1,044 and DEF 17:

| Part | Share of its maximum | Counts as |
| --- | --- | --- |
| Main stat of a 6-star rune | full | 1.000 |
| HP% 13 | 13 / 40 | 0.325 |
| SPD 4 | 4 / 30 | 0.133 |
| HP 1,044 | 1,044 / 1,875, at half weight | 0.278 |
| DEF 17 | 17 / 100, at half weight | 0.085 |
| **Total, divided by 2.8** | | **65%** |

On that account, the bottom 10% line for slot 2 is 67%. The rune is below it and has little speed, so the verdict is
LIKELY SELL, and the reason column says exactly that. On a weaker account the same rune could be a keeper.

Every cut-off is in the `SETTINGS` table at the top of the file. `--list-settings` prints them, and `--preset strict` or
`--set GOOD_SPEED=20` changes them without touching the code.

## 5. The browser app

The page runs the same Python files as the command line, so there is no second version of the maths to keep in step.

1. `build.py` puts the two tools, `sw_html.py`, the monster data and the enemy stats inside `app.html`, as one file.
2. When you pick monsters and settings, `teamFile` (JavaScript) writes a normal team file. You can see and edit it on the
   page, and it works on the command line too.
3. `start_run` sends it to a background worker, so the page doesn't freeze. The worker loads
   [Pyodide](https://pyodide.org), which is Python compiled for browsers, and calls `optimise` or the review.
4. `onMsg` receives the results and draws the cards, turn order and kill chances.

The page's "Quick" setting is the same search with a narrower beam: at most 200 partial builds per group instead of 600.

The Python inside `app.html` (the `BASE`, `REVIEW` and `TEAM` strings) is only the driver. It also compares each new build
with the builds you already have. If you're changing game logic, you want `team_optimizer.py`, not this.

## 6. Where the game data comes from

| File | Holds | Made by |
| --- | --- | --- |
| `tools/team-data.json.gz` | Base stats, skills with damage formulas, skill-ups and leader skills, for the optimizer | `team_optimizer.py build-data` |
| `tools/monster-data.json.gz` | A smaller version with names and skill flags, for the review | `swarfarm_update.py` |
| `tools/team-builder/pve.json` | Enemy and boss stats for each wave | Kept by hand. Credits are in the README |

The first two come from SWARFARM. Its data doesn't cover everything a skill's text says, so the rest is in tables near the
top of `team_optimizer.py`: `IGNORE_DEF_RULES`, `ALWAYS_CRIT`, `SKILL_CRIT`, `DMG_PER_DEBUFF`, `EXTRA_TURN` and others. If a
monster's damage looks wrong, check those tables first.

Damage formulas are text, such as `1.2*{ATK}`, and `eval_mult` reads them. A formula it can't read is reported, never
silently counted as zero.

When you run the review from the command line without `--offline`, it looks up monsters missing from its data on SWARFARM.
If the last check is 60 or more days old, it also reads SWGT's balance patch list. The limits it keeps to are in
`swarfarm_update.py`.

## 7. How the tests keep it honest

- **`tests/test_rune_builder.py`** (a few seconds) checks single rules against known answers: speed rounding, the damage
  formula, sets, efficiency, and the search against trying every combination.
- **`tests/test_fixture.py`** (a couple of minutes) runs whole reviews and teams on a made-up account.
- **`tests/page_smoke.mjs`** opens the built page in a real browser and runs a team.

All three run on every pull request. Most checks were added with the bug they prevent, so reading a test is often the
quickest way to learn why a strange-looking line exists.

## 8. I want to change something: where do I look?

| Change | Place |
| --- | --- |
| A keep or sell cut-off | `SETTINGS` in `sw_review.py` |
| A keep or sell rule | `Review.judge` in `sw_review.py` |
| Which artifact lines a monster wants | `Review.profile` in `sw_review.py` |
| An optimizer number, such as the 99% line | `SETTINGS` in `team_optimizer.py` |
| A skill that ignores DEF, always crits or scales in an unusual way | The tables near the top of `team_optimizer.py` |
| The damage formula, or an enemy passive that changes damage per hit | `damage`, inside `make_fn` |
| An enemy mechanic that spans several hits, such as a shield or revive | `kill_checks` |
| Extra turns, attack bar effects | `atb_simulate`, **and** the same code in `atb_sim.py` |
| A new goal or a different score | The end of `fn`, inside `make_fn`, and the stats it cares about in `fn.dims` |
| How wide the search is | `search_width`, `SEARCH_QUICK` and `SEARCH_WIDE` in `team_optimizer.py` |
| How long the deep search may take | `DEEP_SECONDS` and `DEEP_PAIRS` in `SETTINGS` |
| Artifacts for runs where DEF break misses | `break_miss_pass` in `team_optimizer.py` |
| When supports keep their own gear | `usual_gear_pass` in `team_optimizer.py` |
| A build style | `STYLES` in `team_optimizer.py` |
| Enemy stats | `pve.json` |
| The look of a report | `sw_html.py` |
| The page's form or result cards | `app.html`, then run `build.py` |

Then add a check to the tests, and read [CONTRIBUTING.md](../CONTRIBUTING.md) before you open a pull request.

## 9. Things in the code that will confuse you

- **`-1e18` means "not allowed".** Builds that break a rule get this score so they always lose.
- **`fn.partial`** is on while the beam is judging an unfinished build. Maximum speeds are skipped then, because the
  missing slots are filled with best-case values.
- **`fn.dims`** lists the stats that matter for this monster. A stat missing from it is ignored when runes are dropped in
  `pareto`. If you add something to the score, add its stat here, or good runes will be thrown away early.
- **Names ending in `_`**, such as `tg_`, are short-lived local values, not something special in Python.
- **Keys starting with `_`**, such as `_auto_atk`, are notes the code leaves for itself in the team file. Don't write them
  in your own files.
- **"+" keys**, such as `DEF+`, mean the green number on the monster screen. Without the plus it is the full combat stat.
- **Combat speed and in-game speed are different.** `spd` includes base, towers and leader skill. The report's "In-game
  SPD" is only runes plus the Swift bonus, which is the number players quote.
- **A score is for comparing builds of one monster.** Don't compare scores between monsters or goals. The log can also show
  a higher score than the report: 52,928 and 34,479 for Julie. The first includes the kill-chance bonus that picks the
  runes, and the second is plain damage.
- **The attack bar code exists twice**, in `atb_sim.py` and `team_optimizer.py`, so each file works by itself. A test fails
  if the two copies differ.
- **Dates and names in comments** show when a rule was confirmed and by whom.

## 10. What it does not do

- It doesn't promise the single best build. See step 4. The deep search can prove it for one monster's runes, not for a whole
  team.
- It doesn't simulate whole fights. Enemies take turns in the turn order, but their skills are not played.
- Violent procs are not counted in the turn order.
- Speed buffs a monster gives itself through a passive are not in the optimizer's turn order.
- It assumes monsters are fully skilled up, unless the team file says otherwise.
- Passives with no published numbers are left out, and the report names them.

If a result doesn't match what you see in the game, please open an issue with the team file and what happened. Don't attach
your export, because it identifies your account.
