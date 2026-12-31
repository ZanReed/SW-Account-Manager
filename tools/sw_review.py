#!/usr/bin/env python3
"""Summoners War rune and artifact review from a SWEX JSON export.

Usage:
    python sw_review.py <your-swex-export.json> [--out <folder>] [--data <monster-data.json.gz>] [--offline]

If the export has monsters the data file doesn't know (new releases), it looks up only those
on SWARFARM (a few polite requests, see swarfarm_update.py) and writes an updated
monster-data.json.gz and review-tools.zip to the output folder. --offline skips that.

It writes, into the output folder (default: rune-review-output next to the export,
or /mnt/user-data/outputs/rune-review when that folder exists):
    rune-review.html                 the whole review as one offline page (needs sw_html.py next to this script)
    summary.md                       key numbers for the written report
    rune-verdicts.csv                every rune: verdict, reason, rune score, current/max efficiencies
    gem-grind-targets.csv            in-use runes: current, max rolls, Max Hero, Max Legend, with grinds held, gem advice
    artifact-verdicts.csv            every spare artifact: verdict, artifact score, efficiency, best-fit monster
    artifact-upgrades.csv            spare-for-equipped artifact swaps
    monster-artifact-preferences.csv artifact lines each built monster wants / avoids

Standard library only. The monster data file (names, skills) is optional; without it
monsters are shown by id and artifact lines are weighted from builds alone.
Rules follow the kit's project instructions; change constants below to change a rule.
Skill values: the review reads only skill flags (damage, heal, debuff, ATB boost, speed buff), not
skill-up amounts. Code that adds them must assume units in use are max skilled (maybe not 2A units)
and stack them as the game does: heal, shield, buff and attack bar skill-ups = base x (1 + sum), so
30% ATB with +5%, +10% = 34.5%; harmful effect rate = base + sum; Damage +X% = added to CRIT DMG.
"""
import argparse, csv, glob, gzip, json, os, statistics, sys
from collections import Counter, defaultdict

# ---------------------------------------------------------------- tunable rules
# Every number the review judges by lives in SETTINGS, with today's rule as its default. Change them with
# --set KEY=VALUE, --settings file.json or --preset name on the command line, or apply_settings({...}) from code.
# Fields: key, default, level (1 = main, 2 = advanced), group, label, what it does, min, max, step, unit.
# unit 'pct' = a share stored as 0-1 and shown as a percent.
SETTINGS = [
    ('GOOD_SPARE_PCT', 0.50, 1, 'Where the lines sit', 'Good spare line', 'A spare at or above this point of the runes you use, slot by slot, is a good spare. 50% is your median.', 0.05, 0.95, 0.05, 'pct'),
    ('REVIEW_PCT', 0.25, 1, 'Where the lines sit', 'Review line', 'A spare under this point of the runes you use, with almost no speed, is flagged for a look.', 0.0, 0.9, 0.05, 'pct'),
    ('LIKELY_SELL_PCT', 0.10, 1, 'Where the lines sit', 'Likely sell line', 'A finished spare under this point of the runes you use, without the speed to save it, is a likely sell.', 0.0, 0.9, 0.05, 'pct'),
    ('GOOD_SPEED', 18, 1, 'Speed that saves a rune', 'Speed that makes any rune a good spare', 'A spare with this much speed is a good spare whatever its efficiency.', 0, 40, 1, 'spd'),
    ('LIKELY_SELL_MAX_SPEED', 12, 1, 'Speed that saves a rune', 'Speed that protects from likely sell', 'A rune with at least this much speed is never a likely sell on efficiency alone.', 0, 40, 1, 'spd'),
    ('REVIEW_MAX_SPEED', 6, 1, 'Speed that saves a rune', 'Speed that protects from review', 'A rune with at least this much speed is not flagged for review on efficiency alone.', 0, 40, 1, 'spd'),
    ('WEAK_SET_MIN_SPEED', 18, 1, 'Always sell', 'Weak sets sold under this speed', 'Focus, Enhance, Tolerance, Determination and Accuracy runes under this speed are sold. Late-game accounts often use 24.', 0, 40, 1, 'spd'),
    ('FLAT_MAIN_MIN_SPEED', 24, 1, 'Always sell', 'Finished flat slot 4/6 sold under this speed', 'A finished slot 4 or 6 rune with a flat HP, ATK or DEF main stat is a likely sell under this speed.', 0, 40, 1, 'spd'),
    ('MIN_STARS', 6, 1, 'Always sell', 'Sell runes under this many stars', 'Runes below this star grade are always sold.', 1, 6, 1, 'stars'),
    ('FIGHT_CAP', 150, 1, 'Sets', 'Fight runes: excessive total', 'Fight is farmed to exact need. Owning more than this many in total is flagged as excessive.', 0, 600, 10, 'runes'),
    ('UPGRADE_MIN_GAIN', 12, 1, 'Artifacts', 'Artifact swap worth suggesting', 'A spare artifact is suggested when it fits a monster this many points better than what it wears.', 1, 60, 1, 'points'),
    ('SLOW_UNIT', 150, 1, 'Artifacts', 'Built slow under this speed', 'Under this speed a monster counts as built slow, so artifact speed lines are worth nothing to it.', 80, 300, 5, 'spd'),

    ('SLOT2_NONGRIND_ROLLS', 2.5, 2, 'Slot 2 SPD and damage sets', 'Slot 2 SPD: rolls into CR or ACC that count', 'A slot 2 SPD rune with this many rolls into CR or ACC is a good spare if its potential is above the review line. Rolls into RES count only when the rune fits one of your builds that reaches the RES target.', 0, 5, 0.5, 'rolls'),
    ('SCALER_TOP_PCT', 0.75, 2, 'Slot 2 SPD and damage sets', 'HP/DEF damage runes: efficiency needed', 'A Rage or Blade rune built around HP% or DEF% is kept only at or above this point of the runes you use.', 0.05, 0.99, 0.05, 'pct'),
    ('TANK_ROLL_MIN', 10, 2, 'Slot 2 SPD and damage sets', 'HP% or DEF% line counts as rolled above', 'An HP% or DEF% substat above this value counts as rolled into, which hurts a damage-set rune.', 4, 40, 1, '%'),
    ('FINISHED_LEVEL', 12, 2, 'What counts', 'Rune is finished at +', 'A rune at this upgrade level or higher has all its substat rolls and is judged as finished.', 0, 15, 3, 'level'),
    ('MIN_SAVED_IN_USE', 36, 2, 'What counts', 'Fewest runes in use to set your standard', 'With fewer runes than this in saved builds, the review falls back to fully runed monsters.', 6, 600, 6, 'runes'),
    ('FLAT_WEIGHT', 0.5, 2, 'How efficiency is counted', 'Weight of flat HP, ATK and DEF lines', 'Flat substats count at this share of a % substat in efficiency.', 0, 1, 0.05, 'weight'),
    ('CD_WEIGHT', 0.5, 2, 'How efficiency is counted', 'Weight of CRIT DMG outside damage dealers', 'CRIT DMG substats count at this share except on damage sets and on main damage dealers.', 0, 1, 0.05, 'weight'),
    ('RES_WEIGHT', 0.5, 2, 'How efficiency is counted', 'Weight of RES outside full RES builds', 'RES substats count at this share, and in full on a build that reaches the RES target or a spare that fits one.', 0, 1, 0.05, 'weight'),
    ('RES_TARGET', 100, 2, 'How efficiency is counted', 'RES a build needs for RES to count in full', 'The resistance on the monster screen, without a leader skill. Lower it if your team adds a RES lead.', 40, 100, 5, '% RES'),
    ('FAT_NUKER_CR', 85, 2, 'Gems and grinds', 'Slow nuker from this crit rate', 'An ATK damage dealer with this much crit rate and almost no speed from runes is a slow nuker (Lushen): flat ATK is a good gem on it.', 50, 100, 5, '% CR'),
    ('FAT_NUKER_MAX_SPEED', 25, 2, 'Gems and grinds', 'Slow nuker up to this much speed from runes', 'A build with more speed than this is taken to need it.', 0, 80, 5, 'spd'),
    ('FIVE_STAR_MAIN', 0.9, 2, 'How efficiency is counted', 'Main stat share of a 5 star rune', 'The main stat of a rune under 6 stars counts at this share of a 6 star main stat.', 0.5, 1, 0.05, 'weight'),
    ('EFF_DIVISOR', 2.8, 2, 'How efficiency is counted', 'Efficiency divisor', 'Efficiency = (main stat + substat shares) divided by this. 2.8 is the standard formula.', 1, 4, 0.1, ''),
    ('ROLL_VALUE', 0.2, 2, 'How efficiency is counted', 'Value of an unrolled upgrade', 'Each upgrade roll still to come adds this much before dividing, for the "max (rolls)" figure.', 0, 0.2, 0.01, ''),
    ('REGEM_MIN_GAIN', 3, 2, 'Gems and grinds', 'Regem worth suggesting', 'Regemming an existing gem is suggested when a Legend gem adds at least this much efficiency.', 0, 20, 0.5, '% eff'),
    ('GEMGRIND_TARGET', 100, 2, 'Gems and grinds', 'Gem/grind candidate target', 'A rune under this efficiency that can reach it with Hero or Legend gems and grinds is flagged as a candidate.', 60, 140, 1, '% eff'),
    ('SCORE_PCT_DIV', 40, 2, 'Rune score', 'Rune score: HP%, ATK%, DEF%, ACC, RES divided by', 'Part of the rune score formula used to rank sell candidates.', 1, 100, 1, ''),
    ('SCORE_SPD_CR_DIV', 30, 2, 'Rune score', 'Rune score: SPD and CR divided by', 'Part of the rune score formula.', 1, 100, 1, ''),
    ('SCORE_CD_DIV', 35, 2, 'Rune score', 'Rune score: CD divided by', 'Part of the rune score formula.', 1, 100, 1, ''),
    ('SCORE_FLAT_HP_DIV', 1875, 2, 'Rune score', 'Rune score: flat HP divided by', 'Part of the rune score formula.', 100, 5000, 25, ''),
    ('SCORE_FLAT_AD_DIV', 100, 2, 'Rune score', 'Rune score: flat ATK and DEF divided by', 'Part of the rune score formula.', 10, 500, 5, ''),
    ('SCORE_FLAT_WEIGHT', 0.35, 2, 'Rune score', 'Rune score: weight of flat stats', 'Part of the rune score formula.', 0, 1, 0.05, 'weight'),
    ('FAST_UNIT', 200, 2, 'Artifacts: who wants what', 'Built fast from this speed', 'At or above this speed a monster counts as built fast, so speed-based artifact lines are worth more to it.', 100, 400, 5, 'spd'),
    ('DD_CR', 70, 2, 'Artifacts: who wants what', 'Damage dealer from this crit rate', 'A monster with at least this crit rate counts as a damage dealer for artifact lines.', 0, 100, 5, '% CR'),
    ('PART_DD_CR', 50, 2, 'Artifacts: who wants what', 'Partial damage dealer from this crit rate', 'Between this and the damage dealer line, crit artifact lines count at 0.4.', 0, 100, 5, '% CR'),
    ('ACC_USER', 25, 2, 'Artifacts: who wants what', 'Accuracy user from this ACC', 'A monster with at least this accuracy gets full value from skill accuracy lines.', 0, 100, 5, '% ACC'),
    ('OBS_FLOOR', 0.7, 2, 'Artifacts: who wants what', 'Lines you already rolled count at least', 'An artifact line the monster already wears with 2+ rolls is weighted at least this much.', 0, 1, 0.05, 'weight'),
    ('AW_CRIT_PART', 0.4, 3, 'Artifact weights', 'Crit lines on a part damage dealer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CRIT_NONE', 0.1, 3, 'Artifact weights', 'Crit lines on a monster that is not a damage dealer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_SPDUP_BOOSTED_DD', 0.1, 3, 'Artifact weights', 'SPD UP effect on a damage dealer in an attack bar boost team', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_SPDUP_OTHER', 0.3, 3, 'Artifact weights', 'SPD UP effect on a monster with no speed buff in its teams', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_LINE_202', 0.3, 3, 'Artifact weights', 'SPD+ per lost HP on monsters that are not slow', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADDSPD_FAST', 0.5, 3, 'Artifact weights', 'Added damage by SPD on a fast monster that is not a damage dealer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADDSPD_MID', 0.3, 3, 'Artifact weights', 'Added damage by SPD on a mid-speed monster', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADD_SECOND', 0.6, 3, 'Artifact weights', 'Added damage by a stat that is close to the main stat', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADD_SECOND_SHARE', 0.7, 3, 'Artifact weights', 'How close a second stat must be to the main stat (share)', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADD_OFFSTAT', 0.15, 3, 'Artifact weights', 'Added damage by a stat the monster does not build', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_S1_SHARE', 0.6, 3, 'Artifact weights', 'Skill 1 lines, as a share of the same line for skills 2 to 4', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CD_ENEMY_HP_GOOD', 0.8, 3, 'Artifact weights', 'Crit damage when the enemy HP is good (before the crit factor)', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CD_ENEMY_HP_BAD', 0.5, 3, 'Artifact weights', 'Crit damage when the enemy HP is bad (before the crit factor)', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CD_SINGLE', 0.6, 3, 'Artifact weights', 'Single-target crit damage on its own turn (before the crit factor)', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ACC_NONUSER', 0.25, 3, 'Artifact weights', 'Accuracy lines on a monster that builds no accuracy', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_HEAL_HEALER', 0.6, 3, 'Artifact weights', 'Recovery lines on a healer that has not rolled them', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_HEAL_SUPPORT', 0.4, 3, 'Artifact weights', 'Recovery lines on a Support monster that is not a healer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_HEAL_OTHER', 0.1, 3, 'Artifact weights', 'Recovery lines on other monsters', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ATKUP_DD', 0.8, 3, 'Artifact weights', 'ATK UP effect on an ATK damage dealer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ATKUP_OTHER', 0.3, 3, 'Artifact weights', 'ATK UP effect on other monsters', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_DEFUP_DEF', 0.6, 3, 'Artifact weights', 'DEF UP effect on a DEF-built monster', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_BOMB_UNROLLED', 0.2, 3, 'Artifact weights', 'Bomb damage on a monster that has not rolled it', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_LINES_208', 0.3, 3, 'Artifact weights', 'Counter and Co-op damage when not already rolled', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CDRECV_DD', 0.3, 3, 'Artifact weights', 'Crit damage received on a damage dealer', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_CDRECV_OTHER', 0.5, 3, 'Artifact weights', 'Crit damage received on other monsters', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_DRAIN_ROLLED', 0.8, 3, 'Artifact weights', 'Life Drain when already rolled', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_DRAIN_UNROLLED', 0.2, 3, 'Artifact weights', 'Life Drain when not rolled', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_LINES_200', 0.3, 3, 'Artifact weights', 'ATK+ and DEF+ per lost HP', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ACC_SKILL_MIN', 15, 3, 'Artifact weights', 'Accuracy a monster needs for full weight on its skill accuracy lines', 'How much this artifact line counts when the review decides which artifact suits a monster.', 0, 85, 1, 'acc'),
    ('AW_ACC_SKILL_LOW', 0.6, 3, 'Artifact weights', 'Skill accuracy lines on a monster under that accuracy', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADD_OFFSTAT_SKILLS', 0.3, 3, 'Artifact weights', 'Added damage by a stat the monster does not build, when its skills deal damage', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADDSPD_MID_SKILLS', 0.5, 3, 'Artifact weights', 'Added damage by SPD on a mid-speed monster with damage skills', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
    ('AW_ADD_NO_DMG', 0.1, 3, 'Artifact weights', 'Added damage lines on a monster with no damage skills', 'How much this artifact line counts when the review decides which artifact suits a monster. 0 = ignored, 1 = full.', 0, 1, 0.05, 'weight'),
]
SETTING_KEYS = {s[0]: s for s in SETTINGS}
for _s in SETTINGS:
    globals()[_s[0]] = _s[1]
# One-tap starting points. "standard" is the rule set as written; the other two are suggested shifts, not rules.
PRESETS = {
    'lenient': dict(GOOD_SPARE_PCT=0.40, REVIEW_PCT=0.15, LIKELY_SELL_PCT=0.05, GOOD_SPEED=15, LIKELY_SELL_MAX_SPEED=9, WEAK_SET_MIN_SPEED=15, FLAT_MAIN_MIN_SPEED=18),
    'standard': {},
    'strict': dict(GOOD_SPARE_PCT=0.60, REVIEW_PCT=0.35, LIKELY_SELL_PCT=0.20, GOOD_SPEED=20, LIKELY_SELL_MAX_SPEED=15, WEAK_SET_MIN_SPEED=24),
}
# Sets farmed to exact need: few or no spares is normal, not a gap. Value = total runes of the set that is
# already excessive (Fight: most players own 70 or fewer, ~150 across all content is an excessive maximum).
FARM_TO_NEED = {'Fight': 150}
CHANGED = {}               # settings that differ from their default in this run (shown in the summary)


def apply_settings(values=None, preset=None):
    """Sets the review's numbers. Starts from the defaults, then the preset, then values ({KEY: number}).
    Unknown keys and values outside a setting's range raise ValueError. Returns the settings that differ from default."""
    g = globals(); new = {s[0]: s[1] for s in SETTINGS}
    if preset:
        if preset not in PRESETS: raise ValueError(f'unknown preset {preset!r}; choose from ' + ', '.join(PRESETS))
        new.update(PRESETS[preset])
    for k, v in (values or {}).items():
        s = SETTING_KEYS.get(k)
        if not s: raise ValueError(f'unknown setting {k!r}')
        try: v = float(v)
        except (TypeError, ValueError): raise ValueError(f'{k} needs a number, got {v!r}')
        if not s[6] <= v <= s[7]: raise ValueError(f'{k} must be between {s[6]:g} and {s[7]:g}, got {v:g}')
        new[k] = int(v) if isinstance(s[1], int) and v == int(v) else v
    if not new['LIKELY_SELL_PCT'] <= new['REVIEW_PCT'] <= new['GOOD_SPARE_PCT']:
        raise ValueError('The three lines must be in order: likely sell at or under review, review at or under good spare.')
    for k, v in new.items(): g[k] = v
    g['SCORE_DIV'] = {2: SCORE_PCT_DIV, 4: SCORE_PCT_DIV, 6: SCORE_PCT_DIV, 12: SCORE_PCT_DIV, 11: SCORE_PCT_DIV, 8: SCORE_SPD_CR_DIV, 9: SCORE_SPD_CR_DIV, 10: SCORE_CD_DIV}
    g['FARM_TO_NEED'] = {'Fight': FIGHT_CAP}
    g['CHANGED'] = {k: v for k, v in new.items() if v != SETTING_KEYS[k][1]}
    return dict(CHANGED)


def settings_schema():
    """The settings as plain data for a form: [{key, default, level, group, label, help, min, max, step, unit}], plus presets."""
    f = ('key', 'default', 'level', 'group', 'label', 'help', 'min', 'max', 'step', 'unit')
    return {'settings': [dict(zip(f, s)) for s in SETTINGS], 'presets': PRESETS}


def pct_name(p):
    """How a point of the in-use runes reads in a sentence: 0.5 = 'median', under that 'bottom 25%', over it 'top 25%'."""
    return 'median' if abs(p - 0.5) < 1e-9 else f'bottom {round(p * 100)}%' if p < 0.5 else f'top {round((1 - p) * 100)}%'


SETS = {1: 'Energy', 2: 'Guard', 3: 'Swift', 4: 'Blade', 5: 'Rage', 6: 'Focus', 7: 'Endure', 8: 'Fatal', 10: 'Despair',
        11: 'Vampire', 13: 'Violent', 14: 'Nemesis', 15: 'Will', 16: 'Shield', 17: 'Revenge', 18: 'Destroy', 19: 'Fight',
        20: 'Determination', 21: 'Enhance', 22: 'Accuracy', 23: 'Tolerance', 24: 'Seal', 25: 'Intangible', 99: 'Immemorial'}
ST = {0: '', 1: 'HP', 2: 'HP%', 3: 'ATK', 4: 'ATK%', 5: 'DEF', 6: 'DEF%', 8: 'SPD', 9: 'CR', 10: 'CD', 11: 'RES', 12: 'ACC'}
STID = {v: k for k, v in ST.items()}
SUBMAX = {1: 1875, 2: 40, 3: 100, 4: 40, 5: 100, 6: 40, 8: 30, 9: 30, 10: 35, 11: 40, 12: 40}
QUAL = {1: 'Normal', 2: 'Magic', 3: 'Rare', 4: 'Hero', 5: 'Legend'}
DAMAGE_SET_IDS = {5, 4, 8, 3, 11}                 # Rage, Blade, Fatal, Swift, Vampire: CD keeps full weight
DMGSETS = {'Rage', 'Blade', 'Fatal'}              # judged on damage rolls only
DUALSETS = {'Swift', 'Vampire'}                   # judged as general runes and as damage runes; keep if either fits
DOTTERS = {'Nora', 'Magnus', '7R1X', 'Moogwang', 'Rica', 'Bloodya', 'Sath', 'Baretta', 'Thrain'}   # damage over time partners for Haegang
INTANGIBLE_ID = 25
SET_ID = {v: k for k, v in SETS.items()}
DEAD = {'Enhance', 'Tolerance', 'Determination', 'Accuracy', 'Focus'}
REAPP_SETS = {'Violent', 'Will', 'Swift', 'Despair'}
REAPP_INNATES = {'CR', 'ACC', 'RES'}
# Ancient runes (Zan 2026-12-10): only the starting roll of a line is higher (6* ancient max minus normal max);
# upgrade rolls use the normal range. Roll counts take that head start off so an ancient rune isn't over-counted.
ANC_START_BONUS = {1: 60, 2: 2, 3: 4, 4: 2, 5: 4, 6: 2, 8: 1, 9: 1, 10: 2, 11: 2, 12: 2}
ROLL_MAX = {1: 375, 2: 8, 3: 20, 4: 8, 5: 20, 6: 8, 8: 6, 9: 6, 10: 7, 11: 8, 12: 8}
def roll_count(x, s):
    """Max-roll equivalents in a substat line (base value, no grind). Gemmed lines are left as they are."""
    v = s['val'] - (ANC_START_BONUS.get(s['stat'], 0) if x.get('anc') and not s.get('gem') else 0)
    return max(0, v) / ROLL_MAX[s['stat']]

DMG_ROLL = {8: 6, 9: 6, 10: 7, 4: 8, 3: 20, 12: 8}  # stat -> max roll, for counting damage rolls
NONGRIND_ROLL = {9: 6, 11: 8, 12: 8}
GRIND_STATS = {1: 550, 2: 10, 3: 30, 4: 10, 5: 30, 6: 10, 8: 5}   # legend grind max (regular)
MAIN_FACTOR = {(8, 5): 39 / 42}
SCORE_DIV = {2: 40, 4: 40, 6: 40, 12: 40, 11: 40, 8: 30, 9: 30, 10: 35}
GRIND = {
    'reg': {'hero': {1: (230, 450), 2: (4, 7), 3: (12, 22), 4: (4, 7), 5: (12, 22), 6: (4, 7), 8: (3, 4)},
            'legend': {1: (430, 550), 2: (5, 10), 3: (18, 30), 4: (5, 10), 5: (18, 30), 6: (5, 10), 8: (4, 5)}},
    'anc': {'hero': {1: (230, 510), 2: (4, 9), 3: (12, 26), 4: (4, 9), 5: (12, 26), 6: (4, 9), 8: (3, 5)},
            'legend': {1: (430, 610), 2: (5, 12), 3: (18, 34), 4: (5, 12), 5: (18, 34), 6: (5, 12), 8: (4, 6)}},
}
GEMMAX = {
    'reg': {'hero': {1: 420, 2: 11, 3: 30, 4: 11, 5: 30, 6: 11, 8: 8, 9: 7, 10: 8, 11: 9, 12: 9},
            'legend': {1: 580, 2: 13, 3: 40, 4: 13, 5: 40, 6: 13, 8: 10, 9: 9, 10: 10, 11: 11, 12: 11}},
    'anc': {'hero': {1: 480, 2: 13, 3: 34, 4: 13, 5: 34, 6: 13, 8: 9, 9: 8, 10: 10, 11: 11, 12: 11},
            'legend': {1: 640, 2: 15, 3: 44, 4: 15, 5: 44, 6: 15, 8: 11, 9: 10, 10: 12, 11: 13, 12: 13}},
}
SET_BONUS = {1: ('HP%', 15), 2: ('DEF%', 15), 4: ('CR', 12), 6: ('ACC', 20), 7: ('RES', 20), 8: ('ATK%', 35), 5: ('CD', 40),
             3: ('SPD%', 25), 21: ('HP%', 8), 22: ('ACC', 10), 23: ('RES', 10)}
FOUR_SETS = {3, 5, 8, 10, 11, 13}


def q(xs, p):
    xs = sorted(xs)
    return xs[int(p * (len(xs) - 1))] if xs else 0


def as_list(v):
    return json.loads(v) if isinstance(v, str) else (v or [])


# ---------------------------------------------------------------- loading
def find_file(name_globs, extra_dirs=()):
    here = os.path.dirname(os.path.abspath(__file__))
    dirs = [here, os.getcwd(), *extra_dirs, '/mnt/project', '/mnt/user-data/uploads', '/mnt/data']
    for d in dirs:
        for g in name_globs:
            hits = sorted(glob.glob(os.path.join(d, g)) + glob.glob(os.path.join(d, '*', g)) + glob.glob(os.path.join(d, '*', '*', g)))
            if hits:
                return hits[0]
    return None


def load_monsters(path):
    if not path:
        return {}
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as f:
        raw = json.load(f)
    raw.pop('_meta', None)
    names = Counter(v[0] for v in raw.values())
    out = {}
    for k, (name, elem, arch, spd, flags, skills) in raw.items():
        out[int(k)] = dict(name=name if names[name] == 1 else f'{elem} {name}', element=elem, archetype=arch, speed=spd,
                           team_spd='T' in flags, booster='B' in flags, self_spd='S' in flags,
                           skills={int(s[0]): dict(dmg='d' in s[1], heal='h' in s[1], deb='x' in s[1], bomb='b' in s[1],
                                                   passive='p' in s[1], sw=s[2], name=s[3]) for s in skills})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('export', help='SWEX JSON export')
    ap.add_argument('--out', help='output folder')
    ap.add_argument('--data', help='monster-data.json.gz (optional)')
    ap.add_argument('--offline', action='store_true', help="don't look up unknown monsters on SWARFARM")
    ap.add_argument('--preset', choices=sorted(PRESETS), help='a starting point for the settings (standard = the rules as written)')
    ap.add_argument('--settings', help='JSON file of {"KEY": number} settings (see --list-settings)')
    ap.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='change one setting; repeat for more')
    ap.add_argument('--list-settings', action='store_true', help='print every adjustable number with its default and range, then stop')
    if '--list-settings' in sys.argv:
        for s in SETTINGS:
            print(f"{s[0]:22} default {s[1]:<6g} range {s[6]:g} to {s[7]:g}  [{'main' if s[2] == 1 else 'advanced'}: {s[3]}] {s[4]}. {s[5]}")
        print('\nPresets: ' + '; '.join(f"{k}: {v or 'the defaults'}" for k, v in PRESETS.items())); return
    a = ap.parse_args()
    vals = json.load(open(a.settings, encoding='utf-8')) if a.settings else {}
    for kv in a.set:
        k, _, v = kv.partition('='); vals[k.strip()] = v.strip()
    try: apply_settings(vals, a.preset)
    except ValueError as e: sys.exit(str(e))
    D = json.load(open(a.export, encoding='utf-8'))
    data_path = a.data or find_file(['monster-data.json.gz', 'monster-data.json'], [os.path.dirname(os.path.abspath(a.export))])
    out = a.out or ('/mnt/user-data/outputs/rune-review' if os.path.isdir('/mnt/user-data/outputs')
                    else os.path.join(os.path.dirname(os.path.abspath(a.export)), 'rune-review-output'))
    os.makedirs(out, exist_ok=True)
    data_note = update_monster_data(D, data_path, out, a.offline)
    if data_note.get('path'):
        data_path = data_note['path']
    MON = load_monsters(data_path)
    R = Review(D, MON)
    R.data_note = data_note.get('lines', [])
    R.runes()
    R.artifacts()
    R.write(out, data_path)
    print(open(os.path.join(out, 'summary.md'), encoding='utf-8').read())
    print(f'\nFiles written to {out}')


def update_monster_data(D, data_path, out, offline):
    """Check the monster data against the export. Only monsters missing from the data are looked up,
    and only on SWARFARM, with the limits in swarfarm_update.py. Returns notes for summary.md."""
    lines = []
    if not data_path:
        return {'lines': ['Monster data file not found: monsters shown by id.']}
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import swarfarm_update as su
    except ImportError:
        return {'lines': ['swarfarm_update.py not found: new monsters can\'t be looked up.']}
    mons, meta = su.load(data_path)
    lines.append(su.status_line(mons, meta))
    log = lambda m: (print(m), lines.append(m))
    changed = False
    ids = {u['unit_master_id'] for u in D.get('unit_list', [])}
    missing = sorted(i for i in ids if str(i) not in mons)
    if missing and offline:
        lines.append(f'{len(missing)} monster(s) in the export are not in the data (offline: not looked up): '
                     + ', '.join(map(str, missing[:20])))
    elif missing:
        changed |= su.fetch_missing(mons, meta, missing, log=log) > 0
        still = [i for i in missing if str(i) not in mons]
        if still:
            lines.append('Not in the data yet (shown by id): ' + ', '.join(map(str, still[:20])))
    since = su.days_since_patch_check(meta)
    if since is not None and since >= su.PATCH_CHECK_DAYS:
        if offline:
            lines.append(f'Balance patches last checked {since} days ago (offline: not checked).')
        else:
            log(f'Balance patches last checked {since} days ago: checking SWGT\'s patch list.')
            rep = su.check_patches(mons, meta, owned=ids, log=log)
            if rep is not None:
                changed = True
                open(os.path.join(out, 'monster-data-changes.md'), 'w', encoding='utf-8').write(
                    f'# Balance patch check ({su.today()})\n\n' + '\n'.join(rep) + '\n')
                lines.append(rep[0] + ' Details: monster-data-changes.md.')
    if not changed:
        return {'lines': lines}
    new_path = os.path.join(out, 'monster-data.json.gz')
    su.save(new_path, mons, meta)
    import zipfile
    here = os.path.dirname(os.path.abspath(__file__))
    with zipfile.ZipFile(os.path.join(out, 'review-tools.zip'), 'w', zipfile.ZIP_DEFLATED) as z:
        # everything the kit's review-tools.zip holds, so the replacement copy doesn't lose the team optimizer
        for f in ('sw_review.py', 'sw_html.py', 'swarfarm_update.py', 'team_optimizer.py', 'team-data.json.gz', 'atb_sim.py', 'test_rune_builder.py'):
            if os.path.exists(os.path.join(here, f)):
                z.write(os.path.join(here, f), f)
        z.write(new_path, 'monster-data.json.gz')
    lines.append('Updated review-tools.zip written: replace your copy with it, so the same lookups and checks are not repeated.')
    return {'lines': lines, 'path': new_path}


class Review:
    def __init__(self, D, MON):
        self.D, self.MON = D, MON
        self.units = {u['unit_id']: u for u in D.get('unit_list', [])}
        for u in self.units.values():
            u['runes'] = as_list(u.get('runes'))
            u['artifacts'] = as_list(u.get('artifacts'))
            u['skills'] = as_list(u.get('skills'))
        self.RAW = {r['rune_id']: dict(r, _owner=None) for r in D.get('runes', [])}
        for u in self.units.values():
            for r in u['runes']:
                self.RAW[r['rune_id']] = dict(r, _owner=u['unit_id'])
        self.locks = {x['rune_id'] for x in D.get('rune_lock_list', [])}
        self.fav = set()
        for e in D.get('favorite_unit_list', []) or []:
            if e.get('type') == 1:
                for part in e.get('unit_id_list', []):
                    self.fav |= set(part if isinstance(part, list) else [part])
        self.saved_builds()

    def mname(self, uid_or_master, is_master=False):
        mid = uid_or_master if is_master else self.units.get(uid_or_master, {}).get('unit_master_id')
        if mid is None:
            return '?'
        m = self.MON.get(mid)
        return m['name'] if m else f'monster {mid}'

    # ------------------------------------------------------------ in use
    def saved_builds(self):
        """Builds saved in decks, arena/siege defense, RTA, plus favorited World Arena units' own runes."""
        D = self.D
        equips = []  # (unit_id, rune ids, artifact ids, team)
        teams = []
        for dk in D.get('deck_list', []) or []:
            eq = dk.get('equip', []) or []
            equips += [(e['unit_id'], e.get('rune_id_list', []), e.get('artifact_id_list', []), f"saved deck (type {dk.get('deck_type', '?')})") for e in eq]
            teams.append([e['unit_id'] for e in eq])
        dd = D.get('defense_deck_info') or {}
        eq = dd.get('equip', []) or []
        equips += [(e['unit_id'], e.get('rune_id_list', []), e.get('artifact_id_list', []), 'arena defense') for e in eq]
        teams.append([e['unit_id'] for e in eq])
        sg = D.get('guildsiege_defense_deck_equip_list') or {}
        for v in (sg.values() if isinstance(sg, dict) else sg):
            eq = v.get('equip', []) or []
            equips += [(e['unit_id'], e.get('rune_id_list', []), e.get('artifact_id_list', []), 'siege defense') for e in eq]
            teams.append([e['unit_id'] for e in eq])
        rta_r, rta_a = defaultdict(list), defaultdict(list)
        for x in D.get('world_arena_rune_equip_list', []) or []:
            rta_r[x['occupied_id']].append(x['rune_id'])
        for x in D.get('world_arena_artifact_equip_list', []) or []:
            rta_a[x['occupied_id']].append(x['artifact_id'])
        for uid in set(rta_r) | set(rta_a):
            equips.append((uid, rta_r.get(uid, []), rta_a.get(uid, []), 'RTA build'))
        for uid in self.fav:
            if uid in self.units:
                u = self.units[uid]
                equips.append((uid, [r['rune_id'] for r in u['runes']], [x['rid'] for x in u['artifacts']], 'favorited World Arena unit'))
        self.teams = [t for t in teams if t]
        # a build is real only if it reaches 6 runes (saved runes + the unit's own runes in empty slots)
        self.builds = defaultdict(list)
        self.used, self.user, self.partial = set(), {}, 0
        self.art_build_units = defaultdict(set)
        self.build_src = defaultdict(list)   # label of each saved build, for the HTML report
        for uid, rids, aids, src in equips:
            if uid not in self.units:
                continue
            rids = [i for i in rids if i in self.RAW]
            slots = {self.RAW[i]['slot_no'] for i in rids}
            full = rids + [r['rune_id'] for r in self.units[uid]['runes'] if r['slot_no'] not in slots]
            for i in aids:
                self.art_build_units[i].add(uid)
            if len({self.RAW[i]['slot_no'] for i in full}) == 6:
                self.builds[uid].append(full)
                self.build_src[uid].append(src)
                self.used.update(full)
                for i in full:
                    self.user.setdefault(i, uid)
            else:
                self.partial += 1
        # Fallback: an export with (almost) no saved decks or RTA builds would leave the account standard at 0 and
        # call every rune a good spare. Then every fully runed monster counts as in use, and the summary says so.
        self.fallback = len(self.used) < MIN_SAVED_IN_USE
        if self.fallback:
            for uid, u in self.units.items():
                own = [r['rune_id'] for r in u['runes']]
                if len({r['slot_no'] for r in u['runes']}) == 6 and not self.builds.get(uid):
                    self.builds[uid].append(own)
                    self.build_src[uid].append('fully runed (no saved decks in this export)')
                    self.used.update(own)
                    for i in own:
                        self.user.setdefault(i, uid)
                    for x in u['artifacts']:
                        self.art_build_units[x['rid']].add(uid)
        # runes shared by several saved builds: a SPD grind/gem on them moves every one of those tunes
        self.rune_builds = Counter(i for blds in self.builds.values() for b in blds for i in set(b))
        self.rune_build_units = defaultdict(set)
        for uid, blds in self.builds.items():
            for b in blds:
                for i in b: self.rune_build_units[i].add(uid)
        # main damage dealers: Attack archetype, or a saved build with a slot 4 CD main stat (e.g. Fight Liam/Raoq)
        self.dd_units = set()
        for uid, blds in self.builds.items():
            m = self.MON.get(self.units[uid]['unit_master_id'])
            if m and m.get('archetype') == 'Attack':
                self.dd_units.add(uid); continue
            if any(self.RAW[i]['slot_no'] == 4 and self.RAW[i]['pri_eff'][0] == 10 for b in blds for i in b):
                self.dd_units.add(uid)
        # HP/DEF-scaling damage units are built as bruisers, not nukers: CD lines on their runes count at half
        # weight whatever the set, and this beats the damage-set / main-damage-dealer rule (Zan 2026-12-15)
        self.tank_units = set()
        for uid in self.builds:
            m = self.MON.get(self.units[uid]['unit_master_id'])
            if m and any(v['dmg'] and ('H' in v['sw'] or 'D' in v['sw']) for v in (m.get('skills') or {}).values()):
                self.tank_units.add(uid)
        self.rule_units()

    def rule_units(self):
        """Which builds RES counts on, which teams don't want crits, and which units are slow nukers."""
        def name(uid):   # without the element some names carry ("Fire Sath")
            m = (self.MON.get(self.units[uid]['unit_master_id']) if uid in self.units else None) or {}
            return m.get('name', '').removeprefix(m.get('element', '') + ' ')
        # RES only pays off at the cap: remember the runes of the builds that get there, and what such a build looks like
        self.res_runes, self.res_fit = set(), set()
        for uid, blds in self.builds.items():
            for b in blds:
                if self.stats(uid, b)['RES'] >= RES_TARGET:
                    self.res_runes |= set(b)
                    sets = {self.RAW[i]['set_id'] for i in b}
                    self.res_fit |= {(st, self.RAW[i]['slot_no'], self.RAW[i]['pri_eff'][0]) for i in b for st in sets}
        # Dot teams (Haegang and dotters) and Lamiella + Amber don't want crits. A unit that also plays in another team keeps them.
        no, yes = set(), set()
        for t in self.teams:
            ns = {name(u) for u in t}
            (no if ('Haegang' in ns and len(ns & DOTTERS) >= 2) or {'Lamiella', 'Amber'} <= ns else yes).update(t)
        rta = {uid for uid, src in self.build_src.items() if any('deck' not in s and 'defense' not in s for s in src)}
        self.nocrit_units = {u for u in no - yes - rta if u in self.builds}
        # fat nuker (Lushen): an ATK damage dealer with almost no speed from runes and the crit rate done
        # Judged per build: the same monster can also have a fast one. Runes shared with any other build are left out.
        self.fat_units, fat, other = set(), set(), set()
        for uid, blds in self.builds.items():
            ok = uid in self.dd_units - self.tank_units - self.nocrit_units
            for b in blds:
                s = self.stats(uid, b)
                if ok and s['SPD'] - self.units[uid]['spd'] <= FAT_NUKER_MAX_SPEED and s['CR'] >= FAT_NUKER_CR and s['rATK'] >= max(s['rHP'], s['rDEF']):
                    self.fat_units.add(uid); fat |= set(b)
                else:
                    other |= set(b)
        self.fat_runes = fat - other

    def res_counts(self, x):
        """RES counts in full on a rune worn in a full RES build, and on a spare with strong RES rolls that fits one."""
        if x['id'] in self.used:
            return x['id'] in self.res_runes
        if not any(s['stat'] == 11 and roll_count(x, s) >= SLOT2_NONGRIND_ROLLS for s in x['subs']):
            return False
        return any(sl == x['slot'] and mn == x['main_id'] and x['set_id'] in (st, INTANGIBLE_ID) for st, sl, mn in self.res_fit)

    # ------------------------------------------------------------ rune maths
    def norm(self, raw):
        r = raw
        anc = r['class'] > 10
        stars = r['class'] - 10 if anc else r['class']
        orig = r['extra'] - 10 if r['extra'] > 10 else r['extra']
        set_name = SETS.get(r['set_id'], str(r['set_id']))
        subs = [dict(stat=s[0], name=ST.get(s[0], '?'), val=s[1], gem=bool(s[2]), grind=(s[3] if len(s) > 3 and s[3] else 0)) for s in r['sec_eff']]
        inn = r['prefix_eff'] if r.get('prefix_eff') and r['prefix_eff'][0] else None
        sv = Counter()
        for s in subs:
            sv[s['stat']] += s['val'] + s['grind']
        spd = sv.get(8, 0) + (inn[1] if inn and inn[0] == 8 else 0)
        x = dict(id=r['rune_id'], raw=r, set=set_name, set_id=r['set_id'], slot=r['slot_no'], stars=stars, anc=anc,
                 lvl=r['upgrade_curr'], main=ST.get(r['pri_eff'][0], '?'), main_id=r['pri_eff'][0], inn=(ST.get(inn[0], '?'), inn[1]) if inn else None,
                 inn_id=inn[0] if inn else None, subs=subs, sv=sv, spd=spd, origq=orig, orig=QUAL.get(orig, str(orig)),
                 owner=r['_owner'], locked=r['rune_id'] in self.locks,
                 # spares could go on a damage dealer, so their CD lines count in full too (judged at their best use)
                 dd=(self.user.get(r['rune_id']) in self.dd_units) or (r['rune_id'] not in self.used),
                 tank=self.user.get(r['rune_id']) in self.tank_units and r['rune_id'] in self.used,
                 nocrit=r['rune_id'] in self.used and self.rune_build_units.get(r['rune_id'], {None}) <= self.nocrit_units,
                 fat=r['rune_id'] in self.fat_runes)
        x['res'] = self.res_counts(x)
        x['score'] = self.rscore(x)
        x.update(self.effs(x))
        return x

    @staticmethod
    def weight(stat, set_id, dd=False, tank=False, res=False, nocrit=False):
        if nocrit and stat in (9, 10): return 0.0    # dot teams and Lamiella + Amber: crits are unwanted
        if stat == 11 and not res: return RES_WEIGHT  # RES is only worth its full value on a build that reaches the cap
        # CD keeps full weight on damage sets and on any rune worn by a main damage dealer (Zan 2026-12-10),
        # except on HP/DEF-scaling units, where CD is always half weight (Zan 2026-12-15)
        if stat == 10 and tank:
            return CD_WEIGHT
        if stat in (1, 3, 5): return FLAT_WEIGHT
        return CD_WEIGHT if (stat == 10 and set_id not in DAMAGE_SET_IDS and not dd) else 1.0

    def wt(self, x, stat):
        return self.weight(stat, x['set_id'], x.get('dd'), x.get('tank'), x.get('res'), x.get('nocrit'))

    def eff_of(self, x, sub_vals):
        ratio = MAIN_FACTOR.get((x['main_id'], x['stars']), 1.0 if x['stars'] == 6 else FIVE_STAR_MAIN)
        if x['inn']:
            ratio += self.wt(x, x['inn_id']) * x['inn'][1] / SUBMAX[x['inn_id']]
        for t, v in sub_vals:
            ratio += self.wt(x, t) * v / SUBMAX[t]
        return ratio / EFF_DIVISOR * 100

    @staticmethod
    def rscore(x):
        t = 0.0
        lines = [(s['stat'], s['val'] + s['grind']) for s in x['subs']]
        if x['inn']:
            lines.append((x['inn_id'], x['inn'][1]))
        for st, v in lines:
            if st in SCORE_DIV:
                t += v / SCORE_DIV[st]
            elif st == 1:
                t += v / SCORE_FLAT_HP_DIV * SCORE_FLAT_WEIGHT
            elif st in (3, 5):
                t += v / SCORE_FLAT_AD_DIV * SCORE_FLAT_WEIGHT
        return round(t * 100)

    def effs(self, x):
        pool = 'anc' if x['anc'] else 'reg'
        cur = self.eff_of(x, [(s['stat'], s['val'] + s['grind']) for s in x['subs']])
        rolls_left = max((12 - x['lvl'] + 2) // 3, 0)
        res = dict(eff=cur, effmax=cur + rolls_left * ROLL_VALUE / EFF_DIVISOR * 100)
        res['pot'] = self.eff_of(x, [(s['stat'], s['val'] + max(s['grind'], GRIND_STATS.get(s['stat'], 0))) for s in x['subs']])
        for g in ('hero', 'legend'):
            vals = []
            for s in x['subs']:
                v = s['val']
                if s['gem'] and s['stat'] in GEMMAX[pool][g]:
                    v = max(v, GEMMAX[pool][g][s['stat']])
                vals.append((s['stat'], v + max(s['grind'], GRIND[pool][g].get(s['stat'], (0, 0))[1])))
            res['max_' + g] = self.eff_of(x, vals)
        vals, steps = [], []
        for s in x['subs']:
            best = s['grind']
            if s['stat'] in GRIND[pool]['hero']:
                g = self.held_grade('grind', pool, x['set_id'], s['stat'])
                if g:
                    lo, hi = GRIND[pool][g][s['stat']]
                    mid = (lo + hi) / 2
                    if mid > s['grind']:
                        best = mid
                        steps.append(f"grind {s['name']} ({g}{' ancient' if x['anc'] else ''}: {s['grind']}->~{mid:g})")
            vals.append((s['stat'], s['val'] + best))
        res['with_held'] = self.eff_of(x, vals)
        res['grind_steps'] = '; '.join(steps)
        gem = ''
        gemmed = [s for s in x['subs'] if s['gem']]
        if gemmed:
            s = gemmed[0]
            cap = GEMMAX[pool]['legend'].get(s['stat'])
            if cap:
                gain = (cap - s['val']) / SUBMAX[s['stat']] / EFF_DIVISOR * 100 * self.wt(x, s['stat'])
                if gain >= REGEM_MIN_GAIN:
                    gem = f"regem {s['name']} ({s['val']} now, legend gem up to {cap}, about +{gain:.0f}% eff)"
        elif x['lvl'] >= FINISHED_LEVEL:
            dead = [s for s in x['subs'] if (s['stat'] in (1, 3, 5) and not (x.get('fat') and s['stat'] == 3)) or (x.get('nocrit') and s['stat'] in (9, 10)) or (s['stat'] == 10 and (x.get('tank') or (x['set_id'] not in DAMAGE_SET_IDS and not x.get('dd'))))]
            if dead:
                d = min(dead, key=lambda s: s['val'] / SUBMAX[s['stat']])
                gem = f"gem out {d['name']} {d['val']} (dead line)"
            # a fat nuker wants no SPD, HP or DEF. Flat ATK can't roll on slot 1 (its main stat) or slot 3.
            if x.get('fat') and x['slot'] not in (1, 3) and x['main_id'] != 3 and not any(s['stat'] == 3 for s in x['subs']):
                off = [s for s in x['subs'] if s['stat'] in (1, 2, 5, 6, 8)]
                if off:
                    d = min(off, key=lambda s: s['val'] / SUBMAX[s['stat']])
                    gem = f"gem {d['name']} {d['val']} into flat ATK (slow nuker: this line does nothing for it)"
        n = self.rune_builds.get(x['id'], 0) if hasattr(self, 'rune_builds') else 0
        touches_spd = ('grind SPD' in res['grind_steps']) or ('SPD' in gem) or any(s['stat'] == 8 and s['grind'] < GRIND_STATS[8] for s in x['subs'])
        who = ', '.join(sorted(self.mname(u) for u in self.rune_build_units.get(x['id'], ()))) if n >= 2 else ''
        res['spd_warn'] = (f"rune is in {n} saved builds ({who}): a SPD grind or gem changes every one of those speed tunes; check them first"
                           if n >= 2 and touches_spd else '')
        res['gem'] = gem
        return res

    def held_grade(self, kind, pool, set_id, stat):
        if not hasattr(self, '_held'):
            self._held = {}
            for c in self.D.get('rune_craft_item_list', []) or []:
                if c.get('amount', 0) <= 0:
                    continue
                t, cid = c['craft_type'], c['craft_type_id']
                grade = {4: 'hero', 5: 'legend', 14: 'hero', 15: 'legend'}.get(cid % 100)
                k = {1: 'gem', 2: 'grind', 3: 'gem', 4: 'grind', 5: 'gem', 6: 'grind'}.get(t)
                if not grade or not k:
                    continue
                key = (k, 'anc' if t in (5, 6) else 'reg', cid // 10000, (cid // 100) % 100)
                if self._held.get(key) != 'legend':
                    self._held[key] = grade
        best = None
        for s in (set_id, 99):
            g = self._held.get((kind, pool, s, stat))
            if g == 'legend':
                return g
            best = best or g
        return best

    @staticmethod
    def dmg_rolls(x):
        t = sum(roll_count(x, s) for s in x['subs'] if s['stat'] in DMG_ROLL)
        if x['inn'] and x['inn_id'] in DMG_ROLL:
            t += max(0, x['inn'][1] - (ANC_START_BONUS.get(x['inn_id'], 0) if x['anc'] else 0)) / DMG_ROLL[x['inn_id']]
        return t

    @staticmethod
    def tank_rolled(x):
        return [s['name'] for s in x['subs'] if s['stat'] in (2, 6) and s['val'] > TANK_ROLL_MIN]

    def where(self, x):
        if x['owner'] is None:
            return 'box'
        u = self.units[x['owner']]
        return f"on {self.mname(x['owner'])} ({len(u['runes'])} runes)"

    # ------------------------------------------------------------ rune review
    def runes(self):
        self.R = [self.norm(r) for r in self.RAW.values()]
        base = [x for x in self.R if x['id'] in self.used]
        self.base = base
        P = {p: {s: q([x['eff'] for x in base if x['slot'] == s], p) for s in range(1, 7)} for p in (LIKELY_SELL_PCT, REVIEW_PCT, GOOD_SPARE_PCT, SCALER_TOP_PCT)}
        dmg_in = [x for x in base if x['set'] in DMGSETS]
        DP = {p: {s: q([self.dmg_rolls(x) for x in dmg_in if x['slot'] == s], p) for s in range(1, 7)} for p in (LIKELY_SELL_PCT, REVIEW_PCT, GOOD_SPARE_PCT)}
        s2 = [x['pot'] for x in base if x['slot'] == 2 and x['main'] == 'SPD']
        S2P = {p: q(s2, p) for p in (LIKELY_SELL_PCT, REVIEW_PCT, GOOD_SPARE_PCT)}
        self.P, self.DP, self.S2P = P, DP, S2P
        RANK = {'SELL': 0, 'LIKELY SELL': 1, 'REVIEW': 2, 'KEEP (middling)': 3, 'GOOD SPARE': 4}
        for x in self.R:
            if x['id'] in self.used:
                x['verdict'] = 'IN USE'
                x['why'] = 'in a saved build on ' + self.mname(self.user[x['id']])
                continue
            v, why = self.judge(x, P, DP, S2P)
            if x['set'] in DUALSETS and x['lvl'] >= FINISHED_LEVEL and not (x['slot'] == 2 and x['main'] == 'SPD') and v in RANK and RANK[v] < 4 \
                    and not any(w.startswith('flat main') for w in why) and x['stars'] >= MIN_STARS:
                d = self.dmg_rolls(x)
                v2 = 'GOOD SPARE' if d >= DP[GOOD_SPARE_PCT][x['slot']] else 'KEEP (middling)' if d >= DP[REVIEW_PCT][x['slot']] \
                    else 'REVIEW' if d >= DP[LIKELY_SELL_PCT][x['slot']] else None
                if v2 and RANK[v2] > RANK[v]:
                    v, why = v2, [f"{x['set']} damage rune: {d:.1f} damage rolls (CR/CD/ATK%/ACC/SPD/ATK)"]
            if x['locked'] and v in ('SELL', 'LIKELY SELL', 'REVIEW'):
                v += ' (locked: check)'
                why.append('locked in game; locks can be out of date')
            if x['owner'] is not None and len(self.units[x['owner']]['runes']) == 6:
                why.insert(0, f'would be {v}')
                v = 'EQUIPPED (no saved build)'
                why.append('worn by a fully runed monster that is not saved in any deck or RTA build; save it in a deck if you use it')
            x['verdict'], x['why'] = v, '; '.join(why)

    def judge(self, x, P, DP, S2P):
        s, fin, sl, why = x['spd'], x['lvl'] >= FINISHED_LEVEL, x['slot'], []
        prem = (set(x['sv']) | ({x['inn_id']} if x['inn'] else set())) & {8, 9, 2}
        if x['stars'] < MIN_STARS:
            return 'SELL', [f'{MIN_STARS - 1}* or lower']
        if sl == 2 and x['main'] in ('HP', 'ATK', 'DEF'):
            return 'SELL', ['flat main on slot 2']
        if sl in (4, 6) and x['main'] in ('HP', 'ATK', 'DEF'):
            # kept only as a purple/orange rune with a speed substat; once finished it needs FLAT_MAIN_MIN_SPEED
            if not (x['origq'] >= 4 and s > 0):
                return 'SELL', ['flat main on slot 4/6 without a speed case']
            if fin and s < FLAT_MAIN_MIN_SPEED:
                return 'LIKELY SELL', [f'flat main on slot 4/6 with {s} speed, under {FLAT_MAIN_MIN_SPEED}']
        if x['set'] == 'Fatal' and x['main'] in ('HP%', 'DEF%'):
            return 'SELL', ['Fatal with HP%/DEF% main']
        if x['set'] in REAPP_SETS and x['origq'] == 5 and x['inn'] and x['inn'][0] in REAPP_INNATES and x['eff'] < P[REVIEW_PCT][sl]:
            return 'KEEP (reapp base)', [f"Legend {x['set']} with {x['inn'][0]} innate: reappraisal base"]
        if not fin:
            return 'FINISH ROLLING', [f"+{x['lvl']}: roll to +12 before judging"]
        if sl == 2 and x['main'] == 'SPD' and not (x['set'] == 'Fatal' and self.tank_rolled(x)):
            nr, nn = max(((roll_count(x, s_), s_['name']) for s_ in x['subs'] if s_['stat'] in NONGRIND_ROLL and (s_['stat'] != 11 or x.get('res'))), default=(0, ''))
            g = sum(1 for s_ in x['subs'] if s_['stat'] in (2, 4, 6))
            pp = x['pot']
            tag = f"slot 2 SPD: {g} % grindable lines, {pp:.0f}% eff with max legend grinds" + (f", {nr:.1f} rolls into {nn}" if nr else '') + \
                  f" (in-use slot 2 SPD: {pct_name(GOOD_SPARE_PCT)} {S2P[GOOD_SPARE_PCT]:.0f}%, {pct_name(REVIEW_PCT)} {S2P[REVIEW_PCT]:.0f}%, {pct_name(LIKELY_SELL_PCT)} {S2P[LIKELY_SELL_PCT]:.0f}%)"
            if pp >= S2P[GOOD_SPARE_PCT] or (nr >= SLOT2_NONGRIND_ROLLS and pp >= S2P[REVIEW_PCT]):
                return 'GOOD SPARE', [tag]
            if pp >= S2P[REVIEW_PCT]:
                return 'KEEP (middling)', [tag]
            if pp >= S2P[LIKELY_SELL_PCT]:
                return 'REVIEW', [tag]
            return 'LIKELY SELL', [tag]
        if x['set'] in DMGSETS:
            d, tr = self.dmg_rolls(x), self.tank_rolled(x)
            if x['set'] == 'Fatal' and tr:
                return 'LIKELY SELL', ['Fatal with rolls into ' + '/'.join(tr)]
            if x['main'] in ('HP%', 'DEF%') or len(tr) >= 2:
                if x['eff'] >= P[SCALER_TOP_PCT][sl]:
                    return 'KEEP (HP/DEF scaler)', [f'HP/DEF damage rune in your {pct_name(SCALER_TOP_PCT)} efficiency']
                return 'LIKELY SELL', ['HP/DEF stats on a damage set without top-tier quality']
            if d < DP[LIKELY_SELL_PCT][sl]:
                return 'LIKELY SELL', [f"{d:.1f} damage rolls, under the {pct_name(LIKELY_SELL_PCT)} of in-use Rage/Blade/Fatal slot {sl} ({DP[LIKELY_SELL_PCT][sl]:.1f})"]
            if d < DP[REVIEW_PCT][sl]:
                return 'REVIEW', [f"{d:.1f} damage rolls, under the {pct_name(REVIEW_PCT)} of in-use Rage/Blade/Fatal slot {sl} ({DP[REVIEW_PCT][sl]:.1f})"]
            if d >= DP[GOOD_SPARE_PCT][sl]:
                return 'GOOD SPARE', [f"{d:.1f} damage rolls"]
            return 'KEEP (middling)', [f"{d:.1f} damage rolls"]
        if sl in (1, 3, 5) and not prem:
            return 'SELL', ['slot 1/3/5 with no SPD, CR or HP%']
        if x['set'] in DEAD and s < WEAK_SET_MIN_SPEED:
            return 'SELL', [f'weak set under {WEAK_SET_MIN_SPEED} speed']
        if x['eff'] < P[LIKELY_SELL_PCT][sl] and s < LIKELY_SELL_MAX_SPEED:
            return 'LIKELY SELL', [f"eff {x['eff']:.0f}% under the {pct_name(LIKELY_SELL_PCT)} of in-use slot {sl} ({P[LIKELY_SELL_PCT][sl]:.0f}%), speed under {LIKELY_SELL_MAX_SPEED}"]
        if x['eff'] < P[REVIEW_PCT][sl] and s < REVIEW_MAX_SPEED:
            return 'REVIEW', [f"eff {x['eff']:.0f}% under the {pct_name(REVIEW_PCT)} of in-use slot {sl} ({P[REVIEW_PCT][sl]:.0f}%), almost no speed"]
        if x['eff'] >= P[GOOD_SPARE_PCT][sl] or s >= GOOD_SPEED:
            return 'GOOD SPARE', [f"eff {x['eff']:.0f}%, speed {s}"]
        return 'KEEP (middling)', []

    # ------------------------------------------------------------ artifacts
    LINES = {
        200: ('ATK+ per lost HP', 14), 201: ('DEF+ per lost HP', 14), 202: ('SPD+ per lost HP', 14), 203: ('SPD under inability', 6),
        204: ('ATK UP effect', 5), 205: ('DEF UP effect', 4), 206: ('SPD UP effect', 6), 207: ('CR UP effect', 6), 208: ('Counter DMG', 4),
        209: ('Co-op DMG', 4), 210: ('Bomb DMG', 4), 211: ('Reflect DMG', 4), 212: ('Crushing hit', 4), 213: ('DMG taken under inability', 4),
        214: ('CRIT DMG received -', 4), 215: ('Life Drain', 8), 216: ('HP when revived', 6), 217: ('ATK bar when revived', 6),
        218: ("Add'l DMG by HP", 0.3), 219: ("Add'l DMG by ATK", 4), 220: ("Add'l DMG by DEF", 4), 221: ("Add'l DMG by SPD", 40),
        222: ('CD+ enemy HP good', 6), 223: ('CD+ enemy HP bad', 12), 224: ('Single-target CD own turn', 4), 225: ('Counter/Co-op DMG', 4),
        226: ('ATK/DEF UP effect', 5), 400: ('S1 CRIT DMG', 6), 401: ('S2 CRIT DMG', 6), 402: ('S3 CRIT DMG', 6), 403: ('S4 CRIT DMG', 6),
        404: ('S1 Recovery', 6), 405: ('S2 Recovery', 6), 406: ('S3 Recovery', 6), 407: ('S1 Accuracy', 6), 408: ('S2 Accuracy', 6),
        409: ('S3 Accuracy', 6), 410: ('S3/4 CRIT DMG', 6), 411: ('First Attack CRIT DMG', 6),
        **{300 + i: (f'DMG on {e}', 5) for i, e in enumerate(['Fire', 'Water', 'Wind', 'Light', 'Dark'])},
        **{305 + i: (f'DMG from {e} -', 6) for i, e in enumerate(['Fire', 'Water', 'Wind', 'Light', 'Dark'])},
    }
    ATTR = {1: 'Water', 2: 'Fire', 3: 'Wind', 4: 'Light', 5: 'Dark', 98: 'Intangible'}
    STYLE = {1: 'Attack', 2: 'Defense', 3: 'HP', 4: 'Support', 98: 'Intangible'}
    ARCH_ID = {'Attack': 1, 'Defense': 2, 'HP': 3, 'Support': 4}
    CRIT = (400, 401, 402, 403, 410, 411)

    def lname(self, i):
        return self.LINES.get(i, (f'line {i}', 1))[0]

    def art_sum(self, a):
        div = {}
        for i, (n, m) in self.LINES.items():
            if m in (4, 5, 6) and i not in (200, 201, 202):
                div[i] = m * 5
        div.update({215: 40, 223: 60, 221: 200, 218: 1.5, 219: 20, 220: 20})
        return sum(s[1] / div[s[0]] for s in a['sec_effects'] if s[0] in div)

    def art_eff(self, a):
        return self.art_sum(a) / 1.6 * 100

    def art_score(self, a):
        return round(self.art_sum(a) * 125)

    def stats(self, uid, ids_):
        u = self.units[uid]
        b = dict(HP=u['con'] * 15, ATK=u['atk'], DEF=u['def'], SPD=u['spd'])
        t, sets = Counter(), Counter()
        for i in set(ids_):
            r = self.RAW[i]
            sets[r['set_id']] += 1
            ls = [tuple(r['pri_eff'][:2])]
            if r.get('prefix_eff') and r['prefix_eff'][0]:
                ls.append(tuple(r['prefix_eff'][:2]))
            ls += [(s[0], s[1] + (s[3] if len(s) > 3 else 0)) for s in r['sec_eff']]
            for st, v in ls:
                t[ST.get(st, '?')] += v
        for sid, n in sets.items():
            if sid in SET_BONUS:
                k, v = SET_BONUS[sid]
                t[k] += v * (n // (4 if sid in FOUR_SETS else 2))
        hp = b['HP'] * (1 + t['HP%'] / 100) + t['HP']
        atk = b['ATK'] * (1 + t['ATK%'] / 100) + t['ATK']
        df = b['DEF'] * (1 + t['DEF%'] / 100) + t['DEF']
        spd = b['SPD'] * (1 + t['SPD%'] / 100) + t['SPD']
        return dict(HP=hp, ATK=atk, DEF=df, SPD=spd, CR=u['critical_rate'] + t['CR'], CD=u['critical_damage'] + t['CD'],
                    ACC=u['accuracy'] + t['ACC'], RES=u['resist'] + t['RES'], rHP=hp / b['HP'] - 1, rATK=atk / b['ATK'] - 1, rDEF=df / b['DEF'] - 1)

    def profile(self, uid, arts, spdteam, boostteam):
        u = self.units[uid]
        b = max(self.builds[uid], key=len)
        s = self.stats(uid, b)
        m = self.MON.get(u['unit_master_id'])
        styles = [a['unit_style'] for a in arts if a['type'] == 2 and a['unit_style'] in (1, 2, 3, 4)]
        arch = m['archetype'] if m and m['archetype'] in self.ARCH_ID else (
            {v: k for k, v in self.ARCH_ID.items()}[Counter(styles).most_common(1)[0][0]] if styles else None)
        obs = {x[0] for a in arts for x in a['sec_effects'] if x[0] in self.LINES and x[1] >= 2 * self.LINES[x[0]][1]}
        speed = 'slow' if s['SPD'] < SLOW_UNIT else 'fast' if s['SPD'] >= FAST_UNIT else 'mid'
        rr = {'HP': s['rHP'], 'ATK': s['rATK'], 'DEF': s['rDEF']}
        prim = max(rr, key=rr.get)
        dd = s['CR'] >= DD_CR
        cw = 1 if dd else AW_CRIT_PART if s['CR'] >= PART_DD_CR else AW_CRIT_NONE
        nsk = len(u['skills'])
        W = {i: 1.0 for i in range(300, 310)}
        name = self.mname(uid)
        buffed = uid in spdteam or (m and m['self_spd'])
        W[206] = 0 if speed == 'slow' or name == 'Leo' else 1 if buffed else AW_SPDUP_BOOSTED_DD if (uid in boostteam and dd) else AW_SPDUP_OTHER
        W[202] = 0 if speed == 'slow' else AW_LINE_202
        W[221] = 0 if speed == 'slow' else (1 if speed == 'fast' and dd else AW_ADDSPD_FAST if speed == 'fast' else AW_ADDSPD_MID)
        for i, k in ((218, 'HP'), (219, 'ATK'), (220, 'DEF')):
            W[i] = 1 if k == prim else AW_ADD_SECOND if rr[k] >= AW_ADD_SECOND_SHARE * rr[prim] else AW_ADD_OFFSTAT
        for i in self.CRIT:
            W[i] = cw * (AW_S1_SHARE if i == 400 else 1)
        W[222], W[223], W[224] = AW_CD_ENEMY_HP_GOOD * cw, AW_CD_ENEMY_HP_BAD * cw, AW_CD_SINGLE * cw
        aw = 1 if s['ACC'] >= ACC_USER else AW_ACC_NONUSER
        W[407], W[408], W[409] = AW_S1_SHARE * aw, aw, aw
        healer = any(i in obs for i in (404, 405, 406))
        for i in (404, 405, 406):
            W[i] = (1 if i in obs else AW_HEAL_HEALER) if healer else (AW_HEAL_SUPPORT if arch == 'Support' else AW_HEAL_OTHER)
        W[204] = W[226] = AW_ATKUP_DD if prim == 'ATK' and dd else AW_ATKUP_OTHER
        W[205] = AW_DEFUP_DEF if prim == 'DEF' else 0
        W[210] = 1 if 210 in obs else AW_BOMB_UNROLLED
        for i in (208, 209, 225):
            W[i] = 1 if i in obs else AW_LINES_208
        W[214] = AW_CDRECV_DD if dd else AW_CDRECV_OTHER
        W[215] = AW_DRAIN_ROLLED if 215 in obs else AW_DRAIN_UNROLLED
        W[200] = W[201] = AW_LINES_200
        for i in (203, 207, 211, 212, 213, 216, 217):
            W[i] = 0
        if nsk < 4:
            W[403] = 0
        if nsk < 3:
            W[402] = W[410] = W[406] = W[409] = 0
        primtxt = prim
        if m and m['skills']:  # skill-based weights
            si = m['skills']
            dmg = lambda sl: si.get(sl, {}).get('dmg', False)
            for sl, i in ((1, 400), (2, 401), (3, 402), (4, 403)):
                W[i] = cw * (AW_S1_SHARE if sl == 1 else 1) if dmg(sl) else 0
            W[410] = cw if (dmg(3) or dmg(4)) else 0
            W[411] = cw if any(dmg(k) for k in si) else 0
            for sl, i in ((1, 404), (2, 405), (3, 406)):
                W[i] = 1 if si.get(sl, {}).get('heal') else 0
            aw = 1 if s['ACC'] >= AW_ACC_SKILL_MIN else AW_ACC_SKILL_LOW
            for sl, i in ((1, 407), (2, 408), (3, 409)):
                W[i] = aw * (AW_S1_SHARE if sl == 1 else 1) if si.get(sl, {}).get('deb') else 0
            sws = Counter(c for v in si.values() for c in v['sw'])
            rr2 = {'H': s['rHP'], 'A': s['rATK'], 'D': s['rDEF']}
            top = max(rr2.values())
            if any(v['dmg'] for v in si.values()):
                for k, i in (('H', 218), ('A', 219), ('D', 220)):
                    W[i] = 1 if (rr2[k] == top or sws.get(k)) else AW_ADD_SECOND if rr2[k] >= AW_ADD_SECOND_SHARE * top else AW_ADD_OFFSTAT_SKILLS
                W[221] = {'slow': 0, 'mid': AW_ADDSPD_MID_SKILLS, 'fast': 1}[speed]
                primtxt = '/'.join(n for k, n in (('H', 'HP'), ('A', 'ATK'), ('D', 'DEF')) if W[{'H': 218, 'A': 219, 'D': 220}[k]] == 1)
            else:
                for i in (218, 219, 220, 221):
                    W[i] = AW_ADD_NO_DMG
                primtxt = 'no damage skills'
            if any(v['bomb'] for v in si.values()):
                W[210] = 1
            healer = any(v['heal'] for v in si.values())
        for i in obs:  # lines the player already chose with 2+ rolls stay at least 0.7
            if W.get(i, 0) < OBS_FLOOR and not (speed == 'slow' and i in (206, 221, 202)):
                W[i] = OBS_FLOOR
        return dict(uid=uid, name=name, elem=u.get('attribute'), arch=arch, s=s, speed=speed, prim=primtxt, dd=dd,
                    acc=s['ACC'] >= ACC_USER, healer=healer, W=W, arts=arts, skills=m['skills'] if m else None)

    def pscore(self, a, W):
        return sum(W.get(x[0], 0) * x[1] / self.LINES.get(x[0], ('', 1))[1] for x in a['sec_effects']) / 8 * 100

    def compat(self, a, p):
        if a['type'] == 1:
            return a['attribute'] in (p['elem'], 98)
        return p['arch'] is not None and a['unit_style'] in (self.ARCH_ID[p['arch']], 98)

    def artifacts(self):
        D = self.D
        ARTS = {x['rid']: dict(x, owner=None) for x in D.get('artifacts', []) or []}
        for u in self.units.values():
            for x in u['artifacts']:
                ARTS[x['rid']] = dict(x, owner=u['unit_id'])
        self.ARTS = ARTS
        # in use = artifacts saved with a unit that has a real 6-rune build
        uarts = defaultdict(set)
        for aid, uids in self.art_build_units.items():
            for uid in uids:
                if aid in ARTS and self.builds.get(uid):
                    uarts[uid].add(aid)
        self.art_used = {i for s in uarts.values() for i in s}
        self.art_stale = {i for i in self.art_build_units if i in ARTS} - self.art_used
        # speed buff teams
        mid = lambda uid: self.units[uid]['unit_master_id'] if uid in self.units else None
        spdteam, boostteam = set(), set()
        for t in self.teams:
            ms = [self.MON.get(mid(u)) for u in t]
            if any(m and m['team_spd'] for m in ms):
                spdteam |= set(t)
            if any(m and m['booster'] for m in ms):
                boostteam |= set(t)
        self.PROF = {uid: self.profile(uid, [ARTS[i] for i in ids], spdteam, boostteam) for uid, ids in uarts.items()}
        key = lambda a: 'Attribute' if a['type'] == 1 else 'Type'
        U = [ARTS[i] for i in self.art_used]
        for a in ARTS.values():
            a['zscore'], a['zeff'] = self.art_score(a), self.art_eff(a)
            fits = [(p['name'], self.pscore(a, p['W'])) for p in self.PROF.values() if a['type'] in (1, 2) and self.compat(a, p)]
            a['bestfit'] = max(fits, key=lambda f: f[1]) if fits else None
            a['fit'] = a['bestfit'][1] if a['bestfit'] else 0
        for a in U:  # in-use artifacts are judged by the monster wearing them
            uid = next(u for u in self.art_build_units[a['rid']] if u in self.PROF)
            a['fit'] = self.pscore(a, self.PROF[uid]['W'])
        self.AP = {k: {p: q([a['fit'] for a in U if key(a) == k], p) for p in (LIKELY_SELL_PCT, REVIEW_PCT, GOOD_SPARE_PCT)} for k in ('Attribute', 'Type')}
        self.AS = {k: {p: q([a['zscore'] for a in U if key(a) == k], p) for p in (LIKELY_SELL_PCT, REVIEW_PCT, GOOD_SPARE_PCT)} for k in ('Attribute', 'Type')}
        spares = [a for a in ARTS.values() if a['rid'] not in self.art_used]
        # swaps
        pairs = []
        for p in self.PROF.values():
            for cur in p['arts']:
                cs = self.pscore(cur, p['W'])
                for a in spares:
                    if a['type'] == cur['type'] and self.compat(a, p):
                        g = self.pscore(a, p['W']) - cs
                        if g >= UPGRADE_MIN_GAIN:
                            pairs.append((g, p['uid'], cur['rid'], a['rid'], cs))
        pairs.sort(reverse=True)
        tu, ts, self.UP = set(), set(), []
        for g, uid, cr, sr, cs in pairs:
            if cr in tu or sr in ts:
                continue
            tu.add(cr); ts.add(sr)
            self.UP.append((g, uid, cr, sr, cs))
        fit = {sr: (self.PROF[uid]['name'], g) for g, uid, cr, sr, cs in self.UP}
        for a in spares:
            k, P, S = key(a), self.AP[key(a)], self.AS[key(a)]
            why = []
            intang = a['attribute'] == 98 or a['unit_style'] == 98
            if a['rid'] in fit:
                v = 'UPGRADE for ' + fit[a['rid']][0]
                why.append(f"+{fit[a['rid']][1]:.0f} points over the piece that monster wears now")
            elif a['zscore'] >= S[GOOD_SPARE_PCT] and (a['fit'] >= P[GOOD_SPARE_PCT] or intang):
                v = 'GOOD SPARE'
                why.append(f"score {a['zscore']} (in-use {pct_name(GOOD_SPARE_PCT)} {S[GOOD_SPARE_PCT]})" + (f", fits {a['bestfit'][0]} at {a['fit']:.0f}%" if a['bestfit'] else ''))
            elif a['fit'] < P[LIKELY_SELL_PCT] and a['zscore'] < S[REVIEW_PCT]:
                v = 'SELL'
                why.append(f"best fit {a['fit']:.0f}% (in-use {pct_name(LIKELY_SELL_PCT)}: {P[LIKELY_SELL_PCT]:.0f}%) and score {a['zscore']} under in-use {pct_name(REVIEW_PCT)} ({S[REVIEW_PCT]})")
            elif a['fit'] < P[LIKELY_SELL_PCT] or a['zscore'] < S[LIKELY_SELL_PCT]:
                v = 'LIKELY SELL'
                why.append(f"best fit {a['fit']:.0f}% / score {a['zscore']}, under the in-use {pct_name(LIKELY_SELL_PCT)} ({P[LIKELY_SELL_PCT]:.0f}% / {S[LIKELY_SELL_PCT]})")
            elif a['fit'] < P[REVIEW_PCT] or a['zscore'] < S[REVIEW_PCT]:
                v = 'REVIEW'
                why.append(f"best fit {a['fit']:.0f}% / score {a['zscore']}, under the in-use {pct_name(REVIEW_PCT)} ({P[REVIEW_PCT]:.0f}% / {S[REVIEW_PCT]})")
            else:
                v = 'KEEP (middling)'
            if a.get('locked') and v in ('SELL', 'LIKELY SELL', 'REVIEW'):
                v += ' (locked: check)'
                why.append('locked in game; locks can be out of date')
            a['verdict'], a['why'] = v, '; '.join(why)
        self.spares = spares

    def art_where(self, a):
        if a['rid'] in self.art_stale:
            return 'saved on a monster with no full rune build (' + ', '.join(sorted(self.mname(u) for u in self.art_build_units[a['rid']])) + ')'
        if not a['owner']:
            return 'box'
        return f"on {self.mname(a['owner'])} ({len(self.units[a['owner']]['runes'])} runes)"

    def ldesc(self, a):
        return ', '.join(f"{self.lname(x[0])} {x[1]:g}" for x in a['sec_effects'])

    # ------------------------------------------------------------ output
    def write(self, out, data_path):
        R = self.R
        order = {'SELL': 0, 'LIKELY SELL': 1, 'REVIEW': 2, 'SELL (locked: check)': 3, 'LIKELY SELL (locked: check)': 4,
                 'REVIEW (locked: check)': 5, 'KEEP (reapp base)': 6, 'FINISH ROLLING': 7, 'KEEP (middling)': 8, 'KEEP (HP/DEF scaler)': 8,
                 'GOOD SPARE': 9, 'EQUIPPED (no saved build)': 10, 'IN USE': 11}
        R.sort(key=lambda x: (order.get(x['verdict'], 9), x['score']))
        subs = lambda x: ([f"{s['name']} {s['val']}" + (f"+{s['grind']}" if s['grind'] else '') + (' (gem)' if s['gem'] else '') for s in x['subs']] + [''] * 4)[:4]
        f1 = lambda v: f'{v:.1f}'
        with open(os.path.join(out, 'rune-verdicts.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['verdict', 'reason', 'where', 'set', 'slot', 'main', 'stars', 'ancient', 'level', 'original grade', 'innate',
                        'sub1', 'sub2', 'sub3', 'sub4', 'total speed', 'rune score', 'current eff %', 'max eff % (rolls left)',
                        'max hero eff %', 'max legend eff %', 'eff % with grinds you hold', 'locked', 'rune id'])
            for x in R:
                w.writerow([x['verdict'], x['why'], self.where(x), x['set'], x['slot'], x['main'], x['stars'], 'yes' if x['anc'] else '', x['lvl'],
                            x['orig'], f"{x['inn'][0]} {x['inn'][1]}" if x['inn'] else '', *subs(x), x['spd'], x['score'], f1(x['eff']),
                            f1(x['effmax']), f1(x['max_hero']), f1(x['max_legend']), f1(x['with_held']), 'yes' if x['locked'] else '', x['id']])
        gg = sorted(self.base, key=lambda x: -(x['max_legend'] - x['eff']))
        with open(os.path.join(out, 'gem-grind-targets.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['monster', 'set', 'slot', 'main', 'ancient', 'level', 'innate', 'sub1', 'sub2', 'sub3', 'sub4', 'current eff %',
                        'max eff % (rolls)', 'max hero eff %', 'max legend eff %', 'gain to max legend', 'eff % with grinds you hold',
                        'flag', 'grind steps (with grinds you hold)', 'gem advice', 'speed tune warning'])
            for x in gg:
                flag = 'gem/grind candidate' if x['eff'] < GEMGRIND_TARGET and max(x['max_hero'], x['max_legend']) >= GEMGRIND_TARGET else ''
                w.writerow([self.mname(self.user[x['id']]), x['set'], x['slot'], x['main'], 'yes' if x['anc'] else '', x['lvl'],
                            f"{x['inn'][0]} {x['inn'][1]}" if x['inn'] else '', *subs(x), f1(x['eff']), f1(x['effmax']), f1(x['max_hero']),
                            f1(x['max_legend']), f1(x['max_legend'] - x['eff']), f1(x['with_held']), flag, x['grind_steps'], x['gem'], x['spd_warn']])
        aorder = {'SELL': 0, 'LIKELY SELL': 1, 'REVIEW': 2}
        sp = sorted(self.spares, key=lambda a: (aorder.get(a['verdict'], 9), a['verdict'], a['zscore']))
        GR = {5: 'Legend', 4: 'Hero', 3: 'Rare', 2: 'Magic', 1: 'Normal'}
        MAIN = {100: 'HP', 101: 'ATK', 102: 'DEF'}
        eo = lambda a: self.ATTR.get(a['attribute']) if a['type'] == 1 else self.STYLE.get(a['unit_style'])
        with open(os.path.join(out, 'artifact-verdicts.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['verdict', 'artifact score', 'efficiency %', 'reason', 'where', 'kind', 'element / archetype', 'main', 'original grade',
                        'line1', 'line2', 'line3', 'line4', 'best fit monster', 'fit score %', 'locked'])
            for a in sp:
                ls = ([f"{self.lname(s[0])} {s[1]:g}" for s in a['sec_effects']] + [''] * 4)[:4]
                bf = a['bestfit']
                w.writerow([a['verdict'], a['zscore'], f1(a['zeff']), a['why'], self.art_where(a), 'Attribute' if a['type'] == 1 else 'Type', eo(a),
                            MAIN.get(a['pri_effect'][0], ''), GR.get(a['natural_rank'], ''), *ls, bf[0] if bf else '', f"{bf[1]:.0f}" if bf else '',
                            'yes' if a.get('locked') else ''])
        with open(os.path.join(out, 'artifact-upgrades.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['monster', 'kind', 'fit now %', 'fit with spare %', 'gain', 'artifact now', 'score now', 'spare to use', 'spare score', 'spare is'])
            for g, uid, cr, sr, cs in self.UP:
                c, s_ = self.ARTS[cr], self.ARTS[sr]
                w.writerow([self.PROF[uid]['name'], 'Attribute' if c['type'] == 1 else 'Type', f"{cs:.0f}", f"{cs + g:.0f}", f"{g:.0f}",
                            self.ldesc(c), c['zscore'], self.ldesc(s_), s_['zscore'], self.art_where(s_)])
        with open(os.path.join(out, 'monster-artifact-preferences.csv'), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['monster', 'element', 'archetype', 'SPD', 'CR', 'CD', 'ACC', 'HP', 'ATK', 'DEF', 'speed read', 'scales off',
                        f'damage dealer (CR {DD_CR:g}+)', 'heals', 'skills', 'wants (0.8+)', 'fine (0.4-0.7)', 'avoid (0.15 or less)'])
            for p in sorted(self.PROF.values(), key=lambda p: p['name']):
                W, s = p['W'], p['s']
                keys = [i for i in W if not 300 <= i < 310 and W[i] is not None]
                srt = sorted(keys, key=lambda i: -W[i])
                sk = ' | '.join(f"S{k} {v['name']}: " + ('damage' if v['dmg'] else 'no damage') + (', heals' if v['heal'] else '') +
                                (', debuffs' if v['deb'] else '') + (', passive' if v['passive'] else '') for k, v in sorted((p['skills'] or {}).items()))
                w.writerow([p['name'], self.ATTR.get(p['elem']), p['arch'] or '?', round(s['SPD']), s['CR'], s['CD'], s['ACC'], round(s['HP']),
                            round(s['ATK']), round(s['DEF']), p['speed'], p['prim'], 'yes' if p['dd'] else 'no', 'yes' if p['healer'] else 'no', sk,
                            '; '.join(self.lname(i) for i in srt if W[i] >= 0.8), '; '.join(self.lname(i) for i in srt if 0.4 <= W[i] < 0.8),
                            '; '.join(self.lname(i) for i in keys if W[i] <= 0.15 and i not in (203, 207, 211, 212, 213, 216, 217))])
        self.summary(out, data_path)
        self.html = None
        try:
            import sw_html
            self.html = sw_html.write_review(self, out)
        except ImportError:
            print('sw_html.py not found next to sw_review.py: skipped rune-review.html (the CSVs and summary are complete)')
        except Exception as e:  # the CSVs are already written; a report bug must not lose them
            print(f'rune-review.html could not be written ({type(e).__name__}: {e}); the CSVs and summary are complete')

    def set_notes(self, good_set):
        """Will on RTA builds, and Violent siege defenders without a complete second set."""
        def done(b, st):   # Intangible completes one set only when it is the build's only broken one; close enough as a count here
            c = Counter(SETS.get(self.RAW[i]['set_id']) for i in set(b))
            return c[st] + c['Intangible'] >= (4 if SET_ID.get(st) in FOUR_SETS else 2) and c[st] > 0
        rta = [b for uid, bl in self.builds.items() for b, src in zip(bl, self.build_src[uid]) if src == 'RTA build']
        L = []
        if rta:
            L.append(f"\nRTA: {sum(1 for b in rta if done(b, 'Will'))} of {len(rta)} RTA builds wear Will, with {good_set['Will']} good Will spares. Core units want Will first, "
                     "except your fastest Swift monster. Supports and strippers can use Nemesis or Revenge, and monsters that go second don't need Will.")
        bare = sorted({self.mname(uid) for uid, bl in self.builds.items() for b, src in zip(bl, self.build_src[uid])
                       if src == 'siege defense' and done(b, 'Violent') and not any(done(b, st) for st in ('Will', 'Nemesis', 'Destroy', 'Revenge', 'Shield'))})
        if bare:
            L.append('\nViolent siege defenders without Will, Nemesis, Destroy, Revenge or Shield as a second set: ' + ', '.join(bare)
                     + '. In PvP a complete second set is worth losing some stats.')
        return L

    def summary(self, out, data_path):
        R, base = self.R, self.base
        wi = self.D.get('wizard_info', {})
        n6 = sum(1 for u in self.units.values() if u.get('class') == 6 and u.get('unit_level') == 40)
        vc = Counter(x['verdict'] for x in R)
        L = ['# Rune review data summary', '',
             f"Account level {wi.get('wizard_level', '?')}, {len(self.units)} monsters ({n6} 6* level 40), {len(R)} runes, "
             f"{len(self.ARTS)} artifacts. Monster data: {'loaded' if self.MON else 'NOT FOUND (names shown as ids, artifact weights from builds only)'}.", '',
             *[f'- {x}' for x in getattr(self, 'data_note', [])], '',
             *(['## Settings changed from the defaults', '', *[f"- {SETTING_KEYS[k][4]}: {(str(round(v * 100)) + '%') if SETTING_KEYS[k][9] == 'pct' else format(v, 'g')} (default {(str(round(SETTING_KEYS[k][1] * 100)) + '%') if SETTING_KEYS[k][9] == 'pct' else format(SETTING_KEYS[k][1], 'g')})" for k, v in CHANGED.items()], ''] if CHANGED else []),
             '## In use', '',
             f"- {len(self.used)} runes in {sum(len(v) for v in self.builds.values())} saved builds on {len(self.builds)} monsters "
             f"(decks, arena and siege defense, RTA, favorited World Arena units). {self.partial} saved builds were left out because they don't reach 6 runes.",
             f"- {len(self.art_used)} artifacts in use; {len(self.art_stale)} saved only on monsters with no full rune build count as spares.",
             *(["- WARNING: this export has almost no saved decks or RTA builds, so every fully runed monster was counted as in use instead. "
                "The account standard is rougher than usual; save your real teams in decks and export again for a sharper review."] if self.fallback else []),
             *([] if len(self.used) >= MIN_SAVED_IN_USE else ["- WARNING: too few runes in use to set an account standard; verdicts based on efficiency are not reliable."]), '',
             '## Account standard (in-use runes, efficiency %)', '', f'| slot | {pct_name(LIKELY_SELL_PCT)} | {pct_name(REVIEW_PCT)} | {pct_name(GOOD_SPARE_PCT)} | in use |', '|---|---|---|---|---|']
        for s in range(1, 7):
            L.append(f"| {s} | {self.P[LIKELY_SELL_PCT][s]:.0f} | {self.P[REVIEW_PCT][s]:.0f} | {self.P[GOOD_SPARE_PCT][s]:.0f} | {sum(1 for x in base if x['slot'] == s)} |")
        L += ['', f"Slot 2 SPD potential (max legend grinds): {pct_name(LIKELY_SELL_PCT)} {self.S2P[LIKELY_SELL_PCT]:.0f}%, {pct_name(REVIEW_PCT)} {self.S2P[REVIEW_PCT]:.0f}%, {pct_name(GOOD_SPARE_PCT)} {self.S2P[GOOD_SPARE_PCT]:.0f}%.",
              '', '## Rune verdicts', '', '| verdict | runes | in box | on monsters |', '|---|---|---|---|']
        for v, n in sorted(vc.items(), key=lambda kv: -kv[1]):
            L.append(f"| {v} | {n} | {sum(1 for x in R if x['verdict'] == v and x['owner'] is None)} | {sum(1 for x in R if x['verdict'] == v and x['owner'] is not None)} |")
        sell = [x for x in R if x['verdict'] == 'SELL']
        L += ['', 'SELL reasons: ' + ', '.join(f'{k} ({n})' for k, n in Counter(x['why'].split(';')[0] for x in sell).most_common()), '',
              '### Lowest-scoring likely sells (rune score)', '']
        for x in sorted([x for x in R if x['verdict'] == 'LIKELY SELL'], key=lambda x: x['score'])[:10]:
            L.append(f"- score {x['score']}, eff {x['eff']:.0f}%: {x['set']} slot {x['slot']} {x['main']} ({self.where(x)}): {x['why']}")
        # gaps
        good = [x for x in R if x['verdict'] == 'GOOD SPARE']
        L += ['', '## Gaps and surplus (good spares vs runes in use)', '', '| set | in use | good spares | spares per 10 in use | note |', '|---|---|---|---|---|']
        inuse_set = Counter(x['set'] for x in base)
        good_set = Counter(x['set'] for x in good)
        for st, n in inuse_set.most_common():
            note = 'farmed to exact need: few or no spares is normal, not a gap' if st in FARM_TO_NEED else ''
            L.append(f"| {st} | {n} | {good_set[st]} | {10 * good_set[st] / n:.1f} | {note} |")
        for st, cap in FARM_TO_NEED.items():
            total = sum(1 for x in R if x['set'] == st)
            spare = sum(1 for x in R if x['set'] == st and x['verdict'] != 'IN USE')
            L.append(f"\n{st}: {total} runes owned, {inuse_set[st]} in use, {spare} not in use. {st} is farmed to exact need, so a lack of spares "
                     f"is not a gap. Most players own 70 or fewer; about {cap} is an excessive maximum across all content"
                     + (f". This account is over that: {st} runes not in use are surplus." if total > cap else '.'))
        L += self.set_notes(good_set)
        extra = [st for st in good_set if st not in inuse_set]
        if extra:
            L.append('\nGood spares in sets with none in use: ' + ', '.join(f'{st} ({good_set[st]})' for st in extra))
        L += ['', '| even-slot main | in use | good spares |', '|---|---|---|']
        for (sl, mn), n in sorted(Counter((x['slot'], x['main']) for x in base if x['slot'] in (2, 4, 6)).items()):
            L.append(f"| slot {sl} {mn} | {n} | {sum(1 for x in good if x['slot'] == sl and x['main'] == mn)} |")
        L += ['', f'Good spares with {GOOD_SPEED}+ speed by slot: ' + ', '.join(f"slot {s}: {sum(1 for x in good if x['slot'] == s and x['spd'] >= GOOD_SPEED)}" for s in range(1, 7))]
        # gem/grind
        cand = [x for x in base if x['eff'] < 100 and max(x['max_hero'], x['max_legend']) >= 100]
        L += ['', '## Gems and grinds (runes in use)', '',
              f"- {len(cand)} gem/grind candidates (under 100% now, 100%+ at Max Hero or Legend).",
              f"- {sum(1 for x in base if x['with_held'] - x['eff'] >= 3)} runes gain 3%+ efficiency with grinds you already hold.",
              f"- {sum(1 for x in base if x['spd_warn'])} in-use runes sit in 2+ saved builds and have a SPD line that could still be ground or gemmed: "
              "grinding or gemming SPD there changes every one of those speed tunes, so check them before doing it (see 'speed tune warning' in gem-grind-targets.csv).",
              f"- CD counts at full weight on {len(self.dd_units - self.tank_units)} main damage dealers (Attack archetype or a slot 4 CD build), whatever their set.",
              f"- CD counts at half weight on {len(self.tank_units)} HP/DEF-scaling units, whatever their set: they are built as bruisers, not nukers.",
              f"- RES counts in full on {len(self.res_runes)} runes, worn in builds with {RES_TARGET:g}+ RES. Everywhere else it counts at {RES_WEIGHT:g}.",
              *([f"- CR and CD count as zero on {', '.join(sorted(self.mname(u) for u in self.nocrit_units))}: their teams (Haegang with dotters, or Lamiella + Amber) don't want crits."] if self.nocrit_units else []),
              *([f"- Slow nukers, where flat ATK is a good gem: {', '.join(sorted(self.mname(u) for u in self.fat_units))}."] if self.fat_units else []),
              f"- Gem advice: {', '.join(f'{k} {n}' for k, n in Counter(x['gem'].split(' ')[0] + ' ' + x['gem'].split(' ')[1] for x in base if x['gem']).most_common()) or 'none'}.",
              '', 'Monsters with the most to gain (sum of Max Legend gain over their runes):', '']
        gain = Counter()
        for x in base:
            gain[self.mname(self.user[x['id']])] += x['max_legend'] - x['eff']
        L += [f"- {m}: +{g:.0f}%" for m, g in gain.most_common(8)]
        L += ['', 'Biggest gains with grinds you hold:', '']
        for x in sorted(base, key=lambda x: -(x['with_held'] - x['eff']))[:8]:
            L.append(f"- {self.mname(self.user[x['id']])} {x['set']} slot {x['slot']} {x['main']}: {x['eff']:.0f}% -> {x['with_held']:.0f}% ({x['grind_steps']})"
                     + (f" WARNING: {x['spd_warn']}" if x['spd_warn'] and 'SPD' in x['grind_steps'] else ''))
        # artifacts
        avc = Counter(a['verdict'] if not a['verdict'].startswith('UPGRADE') else 'UPGRADE for a monster' for a in self.spares)
        L += ['', '## Artifacts', '',
              f"In-use artifact score {pct_name(GOOD_SPARE_PCT)}: attribute {self.AS['Attribute'][GOOD_SPARE_PCT]}, type {self.AS['Type'][GOOD_SPARE_PCT]}. "
              f"In-use fit {pct_name(GOOD_SPARE_PCT)}: attribute {self.AP['Attribute'][GOOD_SPARE_PCT]:.0f}%, type {self.AP['Type'][GOOD_SPARE_PCT]:.0f}%.", '',
              'Spare artifacts: ' + ', '.join(f'{v} {n}' for v, n in avc.most_common()) + '.', '',
              f"{len(self.UP)} upgrade swaps for {len({u[1] for u in self.UP})} monsters. Biggest:", '']
        for g, uid, cr, sr, cs in self.UP[:8]:
            L.append(f"- {self.PROF[uid]['name']}: +{g:.0f} points ({self.ldesc(self.ARTS[cr])} -> {self.ldesc(self.ARTS[sr])})")
        L += ['', '## Files', '', '- rune-review.html: the whole review as one page to open in a browser (works offline; sort, filter, a page per monster)',
              '- rune-verdicts.csv, gem-grind-targets.csv, artifact-verdicts.csv, artifact-upgrades.csv, monster-artifact-preferences.csv']
        with open(os.path.join(out, 'summary.md'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(L) + '\n')


if __name__ == '__main__':
    main()
