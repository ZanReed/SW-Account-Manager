#!/usr/bin/env python3
"""Summoners War team optimizer: best runes and artifacts for a team, from a SWEX JSON export.

Usage:
    python team_optimizer.py <export.json> --team <team.json> [--out <folder>] [--data <team-data.json.gz>]
    python team_optimizer.py <export.json> --example          print an example team file
    python team_optimizer.py build-data <bestiary-monsters.json> <bestiary-skills.json> [-o team-data.json.gz]

Needs numpy. Monster base stats, skills, skill-ups and leader skills come from team-data.json.gz
(built from the SWARFARM bestiary files with build-data) or the two bestiary JSON files themselves.

What it does, for each unit in the order the team file lists them (first listed = first pick of runes):
  * Rune pool: every 6-star rune at +12 or more, on any monster or in storage. Decks can use any rune, so
    taking a rune from another monster is free. Some modes share one rune pool among their units (RTA, siege
    defense, World Guild Battle defense, WGB offense, second awakening dungeons, Hall of Essence farming):
    with "pool" set to one of them, runes other units already use in that pool are off limits. Pools are
    separate from each other: an RTA rune is still free for siege defense.
  * Artifacts: one element artifact (unit's element or Intangible) and one type artifact (unit's archetype
    or Intangible), chosen for the same goal.
  * Goals: "speed" (max combat SPD, ties broken by bulk), "damage" (expected damage of one skill, default
    the strongest), "bruiser" (average damage of the damaging skills x effective HP), "tank" (effective HP).
  * Constraints: allowed 4-sets, slot main stats, stat floors (ACC floor counts the artifact accuracy line of
    acc_skill), absolute speed limits, speed relative to other units, and a turn order behind an attack-bar
    booster. The turn order is checked by a tick-by-tick simulation against an enemy as fast as the booster.
  * Skill-ups: units are assumed max skilled. Attack bar, heal, shield and buff skill-ups multiply
    (30% x 1.15 = 34.5%); harmful effect rate skill-ups add; "Damage +X%" adds to CRIT DMG (damage doc).
  * ACC/RES (Zan): a debuff lands if the skill's chance procs, then the target fails to resist:
    resist = max(15%, target RES - ACC). RES caps at 100%, so 85% ACC is the useful maximum; an ACC floor
    above 85 is noted in the report. Glancing (Zan 2026-12-10): any hit that deals damage can glance
    (Galleon S2 can); a skill that deals no damage cannot (Galleon S3). A glancing hit stops its debuffs
    and its attack bar reduction; Despair's stun chance is halved by the glance instead. Strips and
    cooldown resets never fail to a glance. The optimizer does not simulate debuff landing; set an ACC floor.
  * Buffs: the buff % is cut to a whole number before it applies (Mozes; Zan: correct): SPD UP is
    floor(30 x (1 + SPD UP effect %)) %, so 1-2% of SPD UP effect does nothing. Buffed speed is then
    NOT rounded for turn order (SWGT's method; the card only shows it rounded up).
  * Towers (Zan 2026-12-10): every building applies in RTA too, the speed totem included. Content adds
    its own bonus on top of max buildings (Mozes): Cairos dungeons +5% ATK/HP/DEF, guild content
    (siege, WGB) +5% ATK, +20% HP/DEF and +25% CRIT DMG. Set "content_bonus": false in the team file to leave it out.
  * Damage follows the kit's damage calculation doc: stat pipeline, buffs, crit, target DEF
    1000 / (1140 + 3.5 DEF), DEF break -70%, artifact CRIT DMG / additional damage / element lines.
    Ignore-DEF skills use target DEF 0; fixed damage skips DEF, crit and artifact terms. Enemy-HP CRIT DMG lines are
    applied per hit against the target's remaining HP (target max_hp, default 35,000).
  * Search: beam search over slots that keeps the best partial builds for each set combination, then
    pair-swap local search over the whole pool. Not guaranteed optimal, but checked against brute force.

Writes team-report.md, team-runes.csv, team-report.json and team-report.html (one offline page, needs sw_html.py) to --out (default team-optimizer-output next to the export,
or /mnt/user-data/outputs/team-optimizer when that folder exists).
"""
import random, argparse, csv, gzip, itertools, json, math, os, re, sys, time, warnings
from collections import Counter

try:
    import numpy as np
except ImportError:  # pragma: no cover
    sys.exit('team_optimizer.py needs numpy (pip install numpy)')

# ---------------------------------------------------------------- constants
SETS = {1: 'Energy', 2: 'Guard', 3: 'Swift', 4: 'Blade', 5: 'Rage', 6: 'Focus', 7: 'Endure', 8: 'Fatal', 10: 'Despair',
        11: 'Vampire', 13: 'Violent', 14: 'Nemesis', 15: 'Will', 16: 'Shield', 17: 'Revenge', 18: 'Destroy', 19: 'Fight',
        20: 'Determination', 21: 'Enhance', 22: 'Accuracy', 23: 'Tolerance', 24: 'Seal', 25: 'Intangible', 99: 'Immemorial'}
SETID = {v.lower(): k for k, v in SETS.items()}
FOUR_SETS = {3, 5, 8, 10, 11, 13}
INTANG = 25
ST = {1: 'HP', 2: 'HP%', 3: 'ATK', 4: 'ATK%', 5: 'DEF', 6: 'DEF%', 8: 'SPD', 9: 'CR', 10: 'CD', 11: 'RES', 12: 'ACC'}
STID = {v: k for k, v in ST.items()}
IDX = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 8: 6, 9: 7, 10: 8, 11: 9, 12: 10}
HP, HPP, ATK, ATKP, DEF, DEFP, SPD, CR, CD, RES, ACC = range(11)
ELEM = {1: 'Water', 2: 'Fire', 3: 'Wind', 4: 'Light', 5: 'Dark'}
ELEM_ID = {v: k for k, v in ELEM.items()}
STYLE = {1: 'Attack', 2: 'Defense', 3: 'HP', 4: 'Support'}
ADV = {'Water': 'Fire', 'Fire': 'Wind', 'Wind': 'Water', 'Light': 'Dark', 'Dark': 'Light'}
AMAIN = {100: 'HP', 101: 'ATK', 102: 'DEF'}
ALINE = {204: 'ATK UP effect', 205: 'DEF UP effect', 206: 'SPD UP effect', 207: 'CR UP effect', 214: 'Crit DMG received -',
         215: 'Life Drain', 218: 'Add DMG %HP', 219: 'Add DMG %ATK', 220: 'Add DMG %DEF', 221: 'Add DMG %SPD',
         222: 'CD+ enemy HP good', 223: 'CD+ enemy HP bad', 224: '1-target CD own turn', 226: 'ATK/DEF UP effect',
         300: 'DMG on Fire', 301: 'DMG on Water', 302: 'DMG on Wind', 303: 'DMG on Light', 304: 'DMG on Dark',
         305: 'DMG from Fire -', 306: 'DMG from Water -', 307: 'DMG from Wind -', 308: 'DMG from Light -', 309: 'DMG from Dark -',
         400: 'S1 CD', 401: 'S2 CD', 402: 'S3 CD', 403: 'S4 CD', 404: 'S1 Recovery', 405: 'S2 Recovery', 406: 'S3 Recovery',
         407: 'S1 ACC', 408: 'S2 ACC', 409: 'S3 ACC', 410: 'S3/4 CD', 411: 'First attack CD',
         225: 'Co-op/counter DMG'}
ELEM_DMG_LINE = {'Fire': 300, 'Water': 301, 'Wind': 302, 'Light': 303, 'Dark': 304}
# How much DEF a skill ignores, read from the SWARFARM skill descriptions (2026-12-10). A skill with an 'Ignore DEF' effect
# that is not listed here ignores DEF fully. Rules (passive ones apply to all the monster's attacks):
#   ('lost_hp', lo, hi, no_buff_bonus): share of DEF ignored = target's lost HP fraction, clipped to lo..hi, read before each hit;
#       an optional 5th value = the lost HP share at which DEF is ignored fully
#       + no_buff_bonus when the target has no buffs (target "buffed": false)
#   ('chance', p): ignores DEF on a p chance per hit (expected value)
#   ('boss_spd', g): boss battles only (target "boss": true): share of DEF ignored = (buffed combat SPD - boss SPD) / g, clipped to
#       0..1. "In proportion to the Attack Speed difference" (skill text). Full at a lead of about 200, fitted to Zan's Punisher's
#       Crypt clip (2026-12-24, one kill); agrees with Mozes's "over 375" there (boss 175 SPD). Boss SPD = target "spd"
#       (175 when not given), x0.7 with target "slow": true
#   ('def_ratio', r): full ignore when the target's DEF (after DEF break / DEF buff) is r x the attacker's combat ATK or less
#       (Sonia S2 Guard Crush: "if the target's Defense is 60% or less than your Attack Power"), else none
#   ('cond',): needs a target state the tool doesn't model (debuffed, frozen, attack bar, DEF comparison); off unless the
#       unit sets "ignore_def": true or [skill numbers]
IGNORE_DEF_RULES = {
    'Unlimited Power': ('lost_hp', 0.0, 1.0, 0.0),                       # Liam: "up to 100% the lower the target's current HP"
    "Executioner's Blade": ('lost_hp', 0.0, 1.0, 0.0),                   # "in proportion to the target's destroyed HP"
    'Master of Assassination (Passive)': ('lost_hp', 0.3, 1.0, 0.3),     # at least 30%, up to 100%; +30% vs no buffs
    "Hawk's Eye (Passive)": ('chance', 0.20),                            # 20% (+15% per harmful effect, not modelled)
    'Dark Dragon Attack': ('chance', 0.25),
    'Spear of Penetration (Passive)': ('boss_spd', 200),                 # Agrius
    'Guard Crush': ('def_ratio', 0.6),                                   # Sonia S2: target DEF <= 60% of her ATK (was scored as always)
    'Hyakuretsukyaku': ('cond',), 'Blade Dance of Night': ('cond',), 'Hoyokusen': ('cond',), 'Meteor Strike': ('cond',),
    'Thunder Strike': ('cond',), 'Aggressive Assault': ('cond',), 'Jet Engine (Passive)': ('cond',),
}
# Skills that always land as a critical hit, read from the SWARFARM skill descriptions (2026-12-20, Zan: e.g. Mihyang S2).
# A unit whose scored skills all always crit needs no CRIT Rate: CR stops counting for it and the bruiser CR floor is dropped.
# Assumption: a guaranteed critical hit cannot glance. Unit option "crit" overrides: "always" (every attack crits, e.g. a
# passive whose condition you expect to hold), "never" (the unit is not built to crit: CR and CD count for nothing),
# or a list of skill numbers that always crit.
ALWAYS_CRIT = {'Bear Hunt', 'Concentrated Attack', 'Hell Blow', 'Crushing Blow', 'Crush', "North Star's Wisdom", 'Dagger Dash',
               'Push Through', 'Piercing Dagger', 'Moonlight Flash', 'Justice Strike', 'Power of Destruction', 'Blade Fan',
               'Black Flash: Maximum Power', 'Black Flash: Single Strike', 'Black Flash: Barrage', 'Blazing Flame Punch',
               'Gale Uppercut', 'Pitch-Black Chain Attack', 'Summary Justice'}
# Skill names shared by family members where only some always crit: name -> the monsters whose version does.
ALWAYS_CRIT_ONLY = {'Blade Fan': {'Mihyang'}, 'Justice Strike': {'Josephine'}}
ALWAYS_CRIT_PASSIVE = {'Full of Spirit (Passive)'}   # every attack of the unit crits (Dokkaebi Lord, Wind)
# Guaranteed crit only under a condition the tool doesn't model (target state, speed or stat comparison, element):
# not applied by default, named in the report so the player can set "crit": "always" when the condition will hold.
COND_CRIT = {'Deadly Swing', 'Crush Iceberg', 'Nightmare', 'Killing Wave', 'Squall', 'Fiery Breath', 'Storm of Midnight',
             'Dice Madness', 'Fiery Path (Passive)', 'Burst Cannon', 'Head to Head (Passive)', "Tiger's Appearance (Passive)",
             'Dark Guardian (Passive)', 'Fire Strike', 'Flame Strike', 'The Light Thunderer', 'Lady of Space and Time (Passive)',
             'Speed Difference (Passive)', 'Paranoia', 'Divergent Fist', 'Shockwave Fist', 'Sharp Intuition (Passive)',
             'Giant Killer (Passive)'}
# Teammates whose passive changes the team's numbers. Applied when the monster is in the team file's units or listed in
# the team's "allies" (teammates not being optimized in this run). Zan 2026-12-10: Miriam's passive works like buff-effect
# artifact lines on the whole team.
# Hard stat rules per monster, added to every team (Zan 2026-12-10). Keys like the unit "floors"; "DEF+" etc. are the
# monster screen's green bonus (runes, rune sets and artifacts; before towers, buildings, leader and content bonuses).
# Monsters whose AI always uses its AoE when it is ready (Zan 2026-12-24); everyone else in auto picks a skill at random.
SURE_SKILL = {'Julie': 3, 'Clara': 3, 'Zerath': 3}
# Skills that need their user at full HP (Zan 2026-12-24): Julie S3 hits 6 times, and her AI is only sure to use it, at full HP.
# A reflect passive (Necropolis Dark Golems) takes HP off her on one wave, so she has to be healed back up for the next.
FULL_HP_SKILL = {'Julie': 3}
# The team is healed by 20% of max HP each time a wave is cleared (confirmed by Zan 2026-12-24; it also fits 20 logged
# Necropolis builds). Team key "wave_heal" changes it.
WAVE_HEAL = 20.0
SHIELD_SET = 0.15   # a Shield set gives every ally a shield of 15% of the wearer's base HP at the start of battle
UNIT_FLOORS = {'Icaru': {'DEF+': 2381}}   # Mozes runs Icaru at +2381 DEF on every team
# Sonia-proof builds (2026-12-21, Zan's ask, idea from Mark Nachazel's Sonia proof calculator,
# https://github.com/marknach/sonia-proof-calculator). Sonia's S2 Guard Crush ignores DEF when the target's DEF is 60% or
# less of her ATK, so a unit is Sonia-proof once its combat DEF is above 60% of the enemy Sonia's combat ATK.
# Unit key "sonia_proof": true (assume SONIA_PROOF_ATK) | a number (the enemy Sonia's combat ATK) |
# {"atk_plus": 2100, "lead": 0} (her monster-screen +ATK and an ATK leader %, enemy towers at max).
# RTA only (Zan 2026-12-21): once Sonia has an ATK buff no unit can be kept out of range, and siege traps are other units
# (e.g. Water Rigna / Ciri), so the key is ignored outside content "rta". The threshold is against her unbuffed ATK.
SONIA_BASE_ATK = 867            # Sonia (Wind Desert Queen) level 40 base ATK, SWARFARM
GUARD_CRUSH_RATIO = 0.6
SONIA_PROOF_ATK = 3000          # default enemy Sonia combat ATK (Zan 2026-12-21: 3,000 for now)

def sonia_atk(ctx, v):
    """The enemy Sonia's combat ATK for a "sonia_proof" value."""
    if v is True: return float(SONIA_PROOF_ATK)
    if isinstance(v, (int, float)) and not isinstance(v, bool): return float(v)
    if isinstance(v, dict):
        if v.get('atk') is not None: return float(v['atk'])
        cb = getattr(ctx, 'content_bonus', {}) or {}
        pct = MAX_BUILDINGS['atk'] + MAX_BUILDINGS['element_atk'] + cb.get('atk', 0) + float(v.get('lead') or 0)
        return SONIA_BASE_ATK * (1 + pct / 100) + float(v.get('atk_plus') or 0)
    sys.exit(f'"sonia_proof" must be true, a number (enemy Sonia combat ATK) or {{"atk_plus": N, "lead": pct}}, not {v!r}')

def sonia_proof_def(ctx, v):
    """Lowest whole combat DEF that is above 60% of the enemy Sonia's combat ATK."""
    return math.floor(GUARD_CRUSH_RATIO * sonia_atk(ctx, v) + 1e-9) + 1

def ignore_def_atk(v):
    """"ignore_def_vs": target DEF (or {"def": N}) -> the combat ATK a DEF-ratio skill (Guard Crush) needs to ignore it."""
    d = float(v.get('def') if isinstance(v, dict) else v)
    return math.ceil(d / GUARD_CRUSH_RATIO - 1e-9)
RTA_DEF_WEIGHT = 0.25 * 1 + 0.45 * 0.3 + 0.30 * 0   # = 0.385, see ehp() in make_fn (Zan 2026-12-16)
# The optimizer's judgment numbers, adjustable with team "settings": {KEY: number} (the rest of the numbers in this file
# are game facts, or already team / unit keys). Same shape as sw_review.SETTINGS:
# (key, default, level 1 main / 2 advanced, group, label, help, min, max, step, unit)
SETTINGS = [
    ('RTA_DEF_WEIGHT', 0.385, 1, 'How builds are scored', 'Value of DEF in RTA', 'In RTA, DEF counts at this share when bulk is scored (DEF breaks, DEF ignore and fixed damage make it worth less). Units whose skills scale on DEF keep full value.', 0.1, 1, 0.005, 'pct'),
    ('BRUISER_CR_FLOOR', 70, 1, 'How builds are scored', 'Crit rate a bruiser must reach', 'The bruiser goal builds to at least this crit rate unless the monster has its own crit limit or an always-crit skill.', 0, 100, 1, '% CR'),
    ('FIGHT_SUPPORT_VALUE', 0.10, 1, 'How builds are scored', 'Value of a Fight set on a support', 'In PvE teams with damage dealers, each completed Fight set raises a tank, bruiser or support score by this share, because it raises the whole team\'s ATK.', 0, 1, 0.01, 'pct'),
    ('RELIABLE_RATE', 0.99, 1, 'Success rate', 'Success rate a reliable team needs', 'A team under this expected success rate is marked as not reliable.', 0.5, 1, 0.005, 'pct'),
    ('TRADE_MIN_GAIN', 1.0, 1, 'Second pass', 'Gain a trade must bring', 'A rune trade between monsters is kept only when the changes add up to more than this.', 0, 20, 0.5, '%'),
    ('TRADE_MAX_LOSS', 5.0, 1, 'Second pass', 'Most one monster may lose in a trade', 'A trade is dropped when any monster would lose more than this (scaled by priority).', 0, 50, 0.5, '%'),
    ('DAMAGE_ROLL', 0.03, 2, 'Success rate', 'Damage roll, up or down', 'Each hit rolls this much above or below its expected damage, on a bell curve.', 0, 0.1, 0.005, 'pct'),
    ('KILL_SAMPLES', 20000, 2, 'Success rate', 'Runs simulated per planned kill', 'More runs give a steadier success rate and take longer.', 1000, 200000, 1000, 'runs'),
    ('KILL_DEFAULT_RES', 50, 2, 'Success rate', 'Enemy resistance when a planned kill names none', 'Abyss Hard enemies have 50.', 0, 100, 5, '% RES'),
    ('DEBUFF_DEFAULT_RES', 15, 2, 'Success rate', 'Enemy resistance for debuff odds when none is given', '15 is an enemy with no resistance built.', 0, 100, 5, '% RES'),
    ('STYLE_LEAN', 0.5, 2, 'Build styles', 'How hard "Lean" pushes toward a style target', 'A build missing a target by 10% loses this x 10% of its score (Lean strength).', 0, 5, 0.1, 'x'),
    ('STYLE_FIRM', 1.5, 2, 'Build styles', 'How hard "Firm" pushes toward a style target', 'A build missing a target by 10% loses this x 10% of its score (Firm strength, the default).', 0, 10, 0.1, 'x'),
    ('DEEP_SECONDS', 90, 1, 'Deep search', 'Longest time per search, in seconds', 'The deep search stops sooner when nothing better is left. Each monster is searched twice: with the runes its teammates leave, and with first pick of everything. When it takes runes from a teammate, that one is searched again too.', 5, 3600, 5, 's'),
    ('DEEP_PAIRS', 8, 2, 'Deep search', 'Other artifact pairs to try', 'After the best pair, up to this many more artifact and relic combinations each get their own best runes.', 0, 200, 1, 'pairs'),
    ('TURN_SIM_TURNS', 12, 2, 'Turn order', 'Moves simulated in the turn order', 'How many moves of the opening the turn order shows and checks.', 4, 40, 1, 'moves'),
]
SETTING_KEYS = {s[0]: s for s in SETTINGS}
# "damage_first" on a tank or bruiser: score = damage^1.6 x bulk^0.4, so 1% damage is worth giving up about 4% bulk. This
# tool's own numbers (Zan 2027-01-02 asked for the option, not for a ratio).
DAMAGE_FIRST_TILT = (1.6, 0.4)
ARTIFACT_AIMS = {'left_artifact': ('damage', 'bulk'), 'right_artifact': ('damage', 'bulk', 'accuracy')}
def artifact_aimed(spec): return any(spec.get(k) for k in ('damage_first', 'vs_element', 'attack_element', *ARTIFACT_AIMS))
CHANGED = {}

def apply_settings(values=None):
    """Sets the optimizer's judgment numbers: the defaults, then values ({KEY: number}). Unknown keys and values outside
    a setting's range end the run with a message. Returns the settings that differ from the defaults."""
    g = globals(); new = {s[0]: s[1] for s in SETTINGS}
    for k, v in (values or {}).items():
        s = SETTING_KEYS.get(k)
        if not s: sys.exit(f"Unknown setting '{k}' (settings: {', '.join(SETTING_KEYS)})")
        try: v = float(v)
        except (TypeError, ValueError): sys.exit(f'{k} needs a number, got {v!r}')
        if not s[6] <= v <= s[7]: sys.exit(f'{k} must be between {s[6]:g} and {s[7]:g}, got {v:g}')
        new[k] = int(v) if isinstance(s[1], int) and v == int(v) else v
    for k, v in new.items(): g[k] = v
    g['CHANGED'] = {k: v for k, v in new.items() if v != SETTING_KEYS[k][1]}
    return dict(CHANGED)

def styles_schema():
    """Build styles for the page: {styles: {id: {label, goal, targets, help, artifact_damage}}, help: {target key: note}}."""
    return {'extra_turn': sorted(i for t in (EXTRA_TURN, FULL_BAR) for i, w in t.items() if w == 'maybe'), 'per_debuff': sorted({**DMG_PER_DEBUFF, **DMG_PER_DEBUFF_PASSIVE}), 'per_buff': sorted({**DMG_PER_BUFF, **ATK_PER_BUFF}),
            'styles': {k: dict(label=v['label'], goal=v['goal'], targets=v['targets'], help=v['help'], artifact_damage=bool(v.get('artifact_damage')))
                       for k, v in STYLES.items()}, 'help': STYLE_TARGET_HELP}

def settings_schema():
    f = ('key', 'default', 'level', 'group', 'label', 'help', 'min', 'max', 'step', 'unit')
    return {'settings': [dict(zip(f, s)) for s in SETTINGS]}
BRUISER_CR_FLOOR = 70; RELIABLE_RATE = 0.99; TRADE_MIN_GAIN = 1.0; TRADE_MAX_LOSS = 5.0; DAMAGE_ROLL = 0.03; BREAK_MISS_GAIN = 0.03
KILL_SAMPLES = 20000; KILL_DEFAULT_RES = 50; DEBUFF_DEFAULT_RES = 15; TURN_SIM_TURNS = 12
STYLE_LEAN = 0.5; STYLE_FIRM = 1.5; DEEP_SECONDS = 90; DEEP_PAIRS = 8
PVE_CONTENT = ('dungeon', 'raid', 'toa', 'pve')
# Build styles (Zan 2026-12-21): the player picks a direction for a monster without typing numbers. The same list is offered
# for every monster and the tool never says which one a unit should use. Each style = a goal, a bulk/damage tilt (bruiser
# score = damage^d x bulk^b), soft targets (a build short of one loses score in proportion, see STYLE_LEAN / STYLE_FIRM;
# strength "must" turns them into floors) and sets the search makes sure to try. Target numbers are this tool's starting
# values drawn from the RTA archetype research, not rules from Zan. Keys: CR, CD, RES, ACC (combat), HP+ / SPD+ (green "+").
STYLES = {
    'speed_first':  dict(help='As fast as possible, with bulk only to break ties.', label='Speed first', goal='speed', targets={}, sets=['Swift', 'Violent']),
    'speed_addl':   dict(help='Fast and bulky, with artifacts picked for additional damage per hit (by SPD, then by the stat its skills scale on). Every hit carries that damage, so it suits monsters that hit often.', label='Speed add-damage', goal='tank', artifact_damage=True, targets={'SPD+': 100, 'HP+': 20000}, sets=['Swift', 'Violent', 'Will']),
    'tanky_bruiser': dict(help='Damage times bulk, leaning on bulk: a functional crit rate and a lot of HP.', label='Tanky bruiser', goal='bruiser', tilt=(0.7, 1.3), targets={'CR': 70, 'HP+': 25000}, sets=['Violent', 'Will']),
    'crit_bruiser': dict(help='Damage times bulk, leaning on damage: every hit crits and crits land hard.', label='Crit bruiser', goal='bruiser', tilt=(1.3, 0.7), targets={'CR': 100, 'CD': 150}, sets=['Violent', 'Rage', 'Blade']),
    'acc_controller': dict(help='Bulky and fairly fast, with enough accuracy to land debuffs. Count the artifact accuracy line of the debuff skill under stat floors.', label='Accuracy controller', goal='tank', targets={'ACC': 60, 'SPD+': 80}, sets=['Violent', 'Will', 'Accuracy']),
    'res_wall':     dict(help='Bulky with resistance at the cap, so few enemy debuffs land.', label='RES wall', goal='tank', targets={'RES': 100}, sets=['Violent', 'Will', 'Endure']),
    'res_acc_wall': dict(help='Resistance at the cap and accuracy at the useful maximum on the same build. Hard to reach: it needs a deep box.', label='RES and ACC wall (hard)', goal='tank', targets={'RES': 100, 'ACC': 85}, sets=['Violent', 'Will', 'Endure', 'Accuracy']),
    'tank_healer':  dict(help='Very bulky. Heals that scale on HP grow with it.', label='Tank healer', goal='tank', targets={'HP+': 30000}, sets=['Violent', 'Will', 'Energy']),
    'slow_nuker':   dict(help='The hardest single hit it can land. Speed is not pushed, so set a speed minimum if it has to move early.', label='Nuker', goal='damage', targets={'CR': 100, 'CD': 200}, sets=['Violent', 'Rage', 'Fatal']),
    'speed_booster': dict(help='As fast as possible, for monsters that move the team.', label='Speed booster', goal='speed', targets={}, sets=['Swift', 'Will']),
}
STYLE_TARGET_HELP = {
    'CR': 'Crit Rate. 70 = a bruiser crits often enough to count, or a sure crit once a teammate\'s CRIT Rate buff is up; 85 + the 15% against the element you are strong into = sure crit there; 100 = every hit crits. Builds under the target score lower.',
    'CD': 'Crit DMG: how hard crits land. Violent siege bruisers are finished with only 50 to 65 CD at 85 to 100 crit rate, and can also run CD on slot 4. Only counts if the monster actually crits; ignored on fixed-damage or never-crit skills.',
    'ACC': 'Accuracy. 20 to 40 is enough on siege bruisers and defenders unless the enemy runs resistance; 60 reaches the 15% minimum on enemies up to 75 RES; 85 is the useful maximum, for strippers, damage over time and cleave debuffers.',
    'RES': 'Resistance. It pays off at 100, the cap. Short of that most debuffs still land, so go for 100 or leave it out. The optimizer gives up bulk to reach it.',
    'HP+': 'Bonus HP from runes and artifacts on top of the base (the green + on the monster screen): how tanky the build aims to be.',
    'SPD+': 'The green + speed on the monster screen. Faster means more turns and more additional damage from SPD artifact lines.',
}
SOFT_KEYS = {'HP': 'hp', 'DEF': 'df', 'ATK': 'atk', 'DEF+': 'df_plus', 'ATK+': 'atk_plus', 'SPD': 'spd'}   # with STYLE_KEYS: what a "soft_floors" minimum can become
STYLE_KEYS = {'CR': 'cr', 'CD': 'cd', 'RES': 'res', 'ACC': 'acc', 'HP+': 'hp_plus', 'SPD+': 'spd_plus'}
# Deborah: enemies' ATK / DEF / SPD decreases are 30% stronger (15% on a boss), so a DEF break takes 91% (80.5%) instead of 70%.
# Euldong: allies' CRIT DMG +100% when they attack (the game says it does not stack with other CRIT DMG increases; none are modelled).
# Always-on stat bonuses from a monster's own passive (sweep of every passive text, Zan 2026-12-21: "account for all things
# like that"). Only unconditional ones: bonuses that depend on HP, turns, buffs or being hit are left out. cr / cd / res /
# acc / spd are added points; atkp / defp are a share of BASE stats (project rule: stat-granting passives use base stats).
# They do not show on the monster screen, so the "CR+" style floors (screen totals) get them added when turned into combat floors.
PASSIVE_STATS = {'Precision (Passive)': {'acc': 25}, 'Deathblow (Passive)': {'cd': 50}, 'God of Darkness (Passive)': {'res': 50, 'acc': 50},
                 'Slaughter (Passive)': {'cr': 15, 'cd': 30}, 'Guardian Angel (Passive)': {'res': 20}, 'Dark Guardian (Passive)': {'defp': 50},
                 'Detect Weakspot (Passive)': {'cr': 20, 'cd': 20}, 'Keenness (Passive)': {'cr': 25}, 'Lord of Labyrinthos (Passive)': {'atkp': 50},
                 'Exile (Passive)': {'atkp': 100}, 'Clear Water (Passive)': {'res': 50}, 'Elaborate Plan (Passive)': {'cd': 100},
                 'Fierce Attack! (Passive)': {'atkp': 30, 'cr': 20}, 'Attack Instinct (Passive)': {'atkp': 30, 'cr': 20}, 'Spurt (Passive)': {'spd': 15}}
PASSIVE_STATS_ID = {'1565': {'spd': 25}, '1580': {'spd': 25}}   # second-awakening Spurt: +25, not +15
# Shaina's Precision also gives +25 Accuracy to a Boomerang Warrior on the team
PASSIVE_ALLY_ACC = {'Precision (Passive)': (25, {'Boomerang Warrior', 'Sabrina', 'Marina', 'Zenobia', 'Bailey', 'Martina'})}
def passive_stats(m, team_names=(), data=None):
    out = {'cr': 0, 'cd': 0, 'res': 0, 'acc': 0, 'spd': 0, 'atkp': 0, 'defp': 0}
    for s in m.get('skills') or []:
        if not s.get('passive'): continue
        for k, v in (PASSIVE_STATS_ID.get(str(s.get('c2u'))) or PASSIVE_STATS.get(s['name']) or {}).items(): out[k] += v
    return out
# Conditional damage rules read from the skill texts (sweep of the whole bestiary, Zan 2026-12-21):
# own damage +N% against a boss, keyed by the passive's name (Himmel, Kiel: 'increases the damage you deal to the boss by
# 100%'; wind Centaur Knight / Pholus: 'Increases the damage dealt to enemies by 50% in boss battles')
# Passives that raise damage on enemies with no beneficial effects (Zan 2026-12-23 fixes; SWARFARM text): Boomerang Warrior's
# Female Warrior "inflicts 20% more damage on enemies with no beneficial effects. Chakram Dancer will be granted with the same
# effect if she's included in the ally team". name -> (percent, families that also get it when on the team). Enemies are taken
# as unbuffed unless the target says "buffed": true (Cairos bosses and crystals start with no buffs).
PASSIVE_UNBUFFED_DMG = {'Female Warrior (Passive)': (20, {'Chakram Dancer', 'Shaina', 'Talia', 'Melissa', 'Deva', 'Belita'})}
# Skills whose real hits were measured and differ from the skill formula (rule 2.23: validate the model against real hits).
# Liam S3 (Unlimited Power, single-target mode with 3 or fewer enemies): three Dragons boss clips (2026-12-13, two players' runs and
# a MozesSW video, boss at 46-49% HP) showed the formula with its lost-HP DEF ignore overrates him about 2x. Measured: score it with
# NO DEF ignore and scale hit n by these factors (the saved-deck clip's fit, which matched that player's reported 1-in-30 fail rate).
# Team key "measured_hits": false turns this off.
# Zan's 1x Dragons clip (2026-12-24): each of the six single-target hits is 1.5 x ATK (it does not follow the target's HP like
# the skill's all-enemies formula), and DEF is ignored in proportion to lost HP, fully from 60% lost. A second 1x clip
# (2026-12-26, boss from 58.5% HP to 0, DEF broken) set the 60%: the first three hits, at 58%, 52% and 44% HP, fit within 1%.
# A clip on a boss without DEF break (39% HP, full 2,776 DEF) fits too; above 42% HP on an unbroken DEF is not checked.
MEASURED_HITS = {'Unlimited Power': dict(mult='1.5*{ATK}', rule=('lost_hp', 0.0, 1.0, 0.0, 0.6),
                                         note='Liam S3 is scored from measured Dragons boss hits (1.5 x ATK per hit, DEF ignored in proportion to lost HP and fully from 60% lost), not the skill formula. Checked on a boss with DEF break from 58% HP down, and without one from 39% down')}
SELF_BOSS_PASSIVE = {'Himmel the Hero (Passive)': 100, 'Skyborne Knight (Passive)': 100, 'Spear of Tenacity (Passive)': 50}
# skill damage +N% when the target is immune to the skill's stun / sleep. Bosses are immune to inability effects (Zan), so
# it applies on a target with "boss": true or "immune_inability": true. Multiplies the skill's damage (my reading).
IMMUNE_BONUS = {'Touch of Mercy': 50, 'Phantom Crush': 30, 'Air Magic Bullet - Advance': 100}
# Measured (Zan's Giants clip 2026-12-24): this bonus adds to the element / damage-dealt lines instead of multiplying with them
IMMUNE_BONUS_ADDS = {'Air Magic Bullet - Advance'}
# Skill text the skill-effect data leaves out (2026-12-24, checked against real hits). Keyed by the game's skill
# id, because skills that share a name can differ.
# Extra CRIT DMG / CRIT Rate for that skill only: Grogen S3 +150% (real hits of 56,016 and 44,674 against 54,700 and 44,900 predicted with it)
SKILL_CRIT = {2915: dict(cd=150), 10115: dict(cd=50), 10135: dict(cd=50),       # Grogen S3 Decimate, Cassie S3 Devil's Bullet
              19212: dict(cd=100), 19612: dict(cd=100), 2756: dict(cd=50, cr=50)}  # Triss S3, Enshia S3, Purian S2
# Damage +N% per harmful effect on the enemy. Added to the element / damage-dealt lines like Air Magic Bullet's bonus (the one
# such bonus measured so far). Count: DEF break + brand + slow on the target, or unit "enemy_debuffs": N when that is more.
DMG_PER_DEBUFF = {9306: 15, 9308: 15, 9310: 15, 1556: 30, 1571: 30, 23311: 15, 6907: 15, 6909: 15, 13608: 15, 13609: 15,
                  13628: 15, 13629: 15, 20021301: 20, 6513: 25, 22812: 15, 10123030: 30, 2902: 10, 15315: 10, 10013: 30,
                  6413: 20, 6801: 15, 6802: 15, 6803: 15, 6804: 15, 6805: 15, 10113000: 20, 10123000: 20, 10133000: 20,
                  12012: 20, 20020221: 30, 8706: 30, 8708: 30, 8710: 30, 2561: 15, 2576: 15, 2015: 50, 2065: 50, 2080: 50,
                  14512: 15, 14012: 15, 10223: 35, 1113: 30, 2060: 20, 2075: 20, 22312: 15, 9712: 40, 8211: 15, 12613: 10,
                  22713: 15, 23213: 15}
# the same from a passive, on every attack of the monster (Backup Code, Spirit's Wrath, Tiger's Appearance, Grudge Eruption)
DMG_PER_DEBUFF_PASSIVE = {19713: 20, 1163: 30, 6113: 20, 6163: 20, 6178: 20, 106030: 10}
# Damage +N% on a turn it gets without having been attacked since its last one (Dhalsim, Poison Master, Kyle). Judged from the
# simulated moves: off once an enemy has moved since its last turn. Measured on Kyle (1x clips, 2026-12-26): his first move of a
# later wave and his extra one both get it. The very first turn of a battle is not settled, so that turn does not
# (unit "first_turn_bonus": true = it does).
UNHIT_DMG = {14211: 100, 14711: 100, 14726: 100}
# Damage +N% per beneficial effect on the monster itself. Count: the buffs in its plan, or unit "own_buffs": N when that is more.
DMG_PER_BUFF = {22713: 15, 23213: 15, 17407: 5, 17408: 5, 17410: 5, 17907: 5, 17908: 5, 17910: 5}
# ATK +N% per beneficial effect on the monster itself. Added to the ATK buff's +50%, not multiplied: with 5 buffs, then 4 after
# the enemy broke her shield, two real Elsharion hits land within 2%. Her Attack Speed bonus is not scored (no sign of it there).
ATK_PER_BUFF = {10014: 30}   # Elsharion's Master of Magic Power
IMMUNE_BONUS_ONLY = {('Iron', 'Pulverize'): 50}   # a skill name shared in the family; only this monster's text has the bonus
# MAX HP fixed-damage skills whose text gives a smaller share against a boss
BOSS_MULT = {'Reckless Assault': '0.15*{Target MAX HP} (Fixed)', 'Straw Doll Technique: Resonance': '0.1*{Target MAX HP} (Fixed)',
             'Exorcism Resonance': '0.1*{Target MAX HP} (Fixed)'}
TEAM_PASSIVES = {'Miriam': {'buff_effect': {'atk': 35, 'def': 35, 'spd': 35}},
                 'Deborah': {'debuff_effect': {'def': 30, 'def_boss': 15}},
                 'Euldong': {'ally_crit_dmg': 100}}
# Relics (SWEX 'relics'): pri_effect [100 HP | 101 ATK | 102 DEF, value] = main stat +value% of base (the value tracks the
# level: +10 shows 13, matching Mozes's +11 relic at 14%). sec_effect [code, threshold, bonus %]: +bonus per whole
# threshold of a start-of-battle stat (base x (leader + towers + aura sets) + rune/artifact/relic flats; passives don't count).
# Codes 1-16 follow the in-game "Unique Property" table (Seiishizo relic guide screenshot, sent by Zan 2026-12-10), in table
# order; every threshold in a checked export matches its source stat (ATK ~1500, HP 18k-27k, SPD 150-200), and thresholds fall
# as the relic levels (+0 45,000 HP; +12 125 SPD). Name = effect group + main stat word (e.g. Nimble Primal = HP per SPD).
#   code: (what it raises, stat the threshold counts, confidence)
#   dmg = damage dealt % (additive with element damage), red = damage taken -% , atk/def/hp = that stat % at start of battle,
#   shield = HP recovery and shield amount % (not modelled)
# skill effects that heal or shield (a Restore relic boosts these, nothing else)
# ---- bombs and continuous damage (Zan 2027-01-02)
# Bombs: "they scale off flat attack, no critical hits, and ignore defense and elemental matchup as they cannot glance". The ATK is
# the planter's, ATK buff included. "True damage" keeps the +-3% roll and skips the DEF factor altogether (1.0, not the 0.877 of an
# ignore-DEF hit): elliabot.neocities.org, damage calculations. These skills only plant the bomb: their multiplier is the bomb's.
BOMB_SKILLS = {4706, 4707, 4710, 8906, 8908, 8909, 7108, 7110, 17007, 17008, 17010, 15212}
BOMB_ACC = {4706: 50, 4707: 50, 4710: 50}   # Surprise Bomb "receives 50% additional Accuracy"
# hits that also plant a bomb, whose size is not in the monster data (the data's multiplier is the hit's own): the bomb counts
# for nothing until the unit's "bomb_mult" gives it. skill id -> fuse in enemy turns (the data has 1 for Firecracker, its text 2)
BOMB_TURNS = {8901: 2, 8902: 2, 8903: 2, 8904: 2, 8905: 2}
# bomb sizes (x ATK, before skill-ups) the monster data leaves blank, from a player-made list of multipliers (r/summonerswar, "List of
# Semi-Documented Multipliers"): John S3 4.5, Figaro's passive 5.0 as one player tested it (the list itself only guessed 4.0)
BOMB_SIZE = {15212: 4.5, 4714: 5.0}
BOMB_TRIGGER = {7113, 8912, 10222}          # Seara S3, Zibrolta S3, Carrack S3: set off every bomb on the target at once
BOMB_TRIGGER_PASSIVE = {25915}              # Thuban (Dark): an attack on a target with a bomb sets it off
# Continuous damage: 5% of the target's max HP per effect at the start of each of its turns. "Pure damage": DEF, Brand, elements and
# damage reductions do nothing to it, shields soak it. By default a skill rolls one effect with the data's chance and turns (plus
# Effect Rate skill-ups); this table holds the skills whose text says something else, by skill id:
#   r rolls (one per hit)   n effects per roll   t turns   c chance   crit: only from a critical hit   need: only on a target that
#   already has a harmful effect   again: one more when it already has continuous damage   own: not when pulled into an ally's attack
#   n = 0: not counted (it depends on buffs removed, on being attacked, or goes to another enemy)
DOT_PCT = 5.0; DOT_CAP = 10   # a monster holds 10 harmful effects at most, so never more than 10 of these
def _dots(**k): return k
DOT_RULES = {
    **dict.fromkeys((1701, 1702, 1703, 1704, 1705, 1211, 3306, 3307, 3310, 6906, 6908, 6910, 7801, 7802, 7803, 7804, 7805, 7817), _dots(c=100, crit=True)),
    1212: _dots(c=100, t=3, crit=True), 4813: _dots(r=6, c=100, t=1, crit=True),
    **dict.fromkeys((1713, 6206, 6210, 6256, 6260, 3017, 12206, 12209), _dots(n=2)),
    **dict.fromkeys((9601, 9602, 9603, 9604, 9605), _dots(n=2, t=1)),
    **dict.fromkeys((14207, 14208, 14209, 14722, 14723, 14724), _dots(n=2, c=75)),
    21114: _dots(n=3), 21311: _dots(n=2, need=True), 21911: _dots(n=2, need=True),
    **dict.fromkeys((5807, 6812, 8701, 8702, 8703, 8704, 8705, 10126, 10127, 10130, 10620, 11101, 11102, 11103, 11104, 11105, 3312, 15906, 15909, 18308,
                     18310, 19206, 19208, 19209, 19606, 19608, 19609, 19213, 19613, 24912, 25412), _dots(r=2)),
    **dict.fromkeys((8115, 8907, 8910, 2217, 2907, 7212, 9009, 9014, 9017, 17506, 17508, 17510, 18006, 18008, 18010, 17513, 18013, 18912, 19312, 2762, 25212,
                     25712, 22401, 22402, 22403, 22404, 22405, 22901, 22902, 22903, 22904, 22905), _dots(r=3)),
    **dict.fromkeys((8912, 11707, 11708, 11710, 7365, 20311, 20911), _dots(r=4)),
    **dict.fromkeys((5413, 3311, 13308, 13310), _dots(r=5)), 3315: _dots(r=5, c=50), 10131: _dots(r=6), 15315: _dots(r=8),
    14213: _dots(r=3, c=70, t=2), 14728: _dots(r=3, c=70, t=2),
    **dict.fromkeys((18432, 19215, 19615), _dots(r=3, n=2, t=1)),
    6251: _dots(t=2), 6257: _dots(t=2), 3458: _dots(t=3),
    **dict.fromkeys((2712, 7106, 7107, 7109, 7119, 12615, 13412, 13608, 13609, 14212, 14727, 11113, 11715, 19211, 19611, 23415, 10311), _dots(n=0)),
    # passives that leave continuous damage when their owner attacks. "r": 'hits' = on every hit of the attack (like Shaina's DEF break)
    6262: _dots(c=100, t=1, own=True), 19214: _dots(n=2, t=1), 19614: _dots(n=2, t=1), 15412: _dots(c=100, own=True), 15432: _dots(c=100, own=True),
    17313: _dots(c=100), 17813: _dots(c=100), 18612: _dots(c=100),
    12614: _dots(r='hits', c=50, t=1), 5665: _dots(r='hits'), 10515: _dots(r='hits', c=100), 12813: _dots(r='hits', c=100, again=True),
    22711: _dots(r='hits'), 23211: _dots(r='hits'),
}
# skills that turn the continuous damage on the target into damage right away: 'use' = all the turns each
# effect has left at once (Zan 2027-01-02), and the effects are gone; 'turn' = one tick each, one turn shorter; 'keep' = fixed damage
# of 5% of max HP each, the effects stay, not on a boss. Sath doubles the first two (my reading, not confirmed)
DOT_BURST = {1362: 'use', 17513: 'use', 18013: 'use', 1312: 'turn', 25212: 'keep', 25712: 'keep'}
DOT_IMMUNE_BOSS = {'dungeon', 'toa'}   # final Abyss bosses and ToA bosses are immune (Zan 2027-01-02); target "dot_immune": false for a mid-boss or B10
DOT_DOUBLE = {'Living Hell (Passive)'}        # Sath: continuous damage deals twice as much to everyone
DOT_SPREAD = {'Transfer Reaction (Passive)': 0.5}   # Groa: every other enemy loses half of what it dealt; not in boss battles, doesn't add up
def _dot_spread(s): return DOT_SPREAD.get(s['name'], 0.5 if s.get('c2u') in (19214, 19614) else 0)
def is_bomb(s): return bool(s) and s.get('c2u') in BOMB_SKILLS
def bombs_of(s):
    """[(chance %, enemy turns until it goes off)] of the bombs one use of the skill plants on its main target."""
    return [(min(100.0, (e[1] or 100) + skill_ups(s)[1]), BOMB_TURNS.get(s.get('c2u'), e[2] or 2)) for e in s['eff'] if e[0] == 'Bomb']
def with_bomb_sizes(skills, given=None):
    """The skills with the bomb sizes the data leaves blank: BOMB_SIZE, or the player's own ("bomb_mult", {slot: x ATK}) first."""
    size = lambda s: (given or {}).get(s['slot']) or BOMB_SIZE.get(s.get('c2u'))
    return [dict(s, bomb_mult=size(s), **({'mult': f'{size(s)}*{{ATK}}'} if is_bomb(s) else {})) if size(s) else s for s in skills]
def dot_rule(s):
    """How a skill (or a passive that works on attacks) leaves continuous damage, None when it doesn't: dict r, n, t, c (%), ..."""
    d = next((e for e in s['eff'] if e[0] == 'Continuous DMG'), None); x = DOT_RULES.get(s.get('c2u'))
    if d is None and x is None: return None
    d = d or (None, 0, 0)
    out = dict(dict(r=1, n=1, t=d[2] or 1, c=d[1] or 100), **(x or {})); out['c'] = min(100.0, out['c'] + skill_ups(s)[1])
    return out if out['n'] else None
def dot_sources(u, s, pulled=False):
    """The skill's own continuous damage and what the monster's passives add to its attacks."""
    out = [(s, r) for r in [dot_rule(s)] if r]
    if s['mult'] and not is_bomb(s): out += [(p, r) for p in u.passives for r in [dot_rule(p)] if r and not (pulled and r.get('own'))]
    return out
def plan_skill(s):
    """A skill can be listed on a planned kill when it does damage, now or through a bomb or continuous damage."""
    return bool(s) and bool(s['mult'] or bombs_of(s) or dot_rule(s))

HEAL_EFFECTS = {'Heal', 'Self-Heal', 'Shield', 'Recovery', 'Revive', 'Increase Heal Amount'}
RELIC_CODES = {1: ('dmg', 'atk', 'sure'), 2: ('dmg', 'def', 'sure'), 3: ('dmg', 'hp', 'sure'),           # Conquest
               4: ('red', 'atk', 'sure'), 5: ('red', 'def', 'sure'), 6: ('red', 'hp', 'sure'),           # Resolute
               7: ('atk', 'spd', 'sure'), 8: ('atk', 'def', 'sure'), 9: ('atk', 'hp', 'sure'),           # Valiant
               10: ('def', 'atk', 'sure'), 11: ('def', 'spd', 'sure'), 12: ('def', 'hp', 'sure'),        # Timeless
               13: ('hp', 'atk', 'sure'), 14: ('hp', 'spd', 'sure'), 15: ('hp', 'def', 'sure'),          # Primal
               16: ('shield', 'hp', 'sure')}                                                             # Restore
RELIC_MAIN = {100: 'hp', 101: 'atk', 102: 'def'}

CONTENT = {  # tick %, default tower/totem SPD %, leader areas that apply
    'siege': (7, 15, {'General', 'Element', 'Guild'}), 'wgb': (7, 15, {'General', 'Element', 'Guild'}),
    'arena': (7, 15, {'General', 'Element', 'Arena'}), 'rta': (1.5, 15, {'General', 'Element', 'Arena'}),   # RTA has towers (Zan 2026-12-10)
    'raid': (4.5, 15, {'General', 'Element'}), 'dungeon': (7, 15, {'General', 'Element', 'Dungeon'}),
    'toa': (7, 15, {'General', 'Element', 'Tower'}), 'pve': (7, 15, {'General', 'Element', 'Dungeon'}),
}
MAX_BUILDINGS = dict(atk=20, element_atk=21, hp=20, def_=20, spd=15, cd=25)
# Content bonus on top of the buildings (Mozes, confirmed by Zan 2026-12-10): totals are 41% ATK / 20% HP, DEF
# elsewhere, 46 / 25 in Cairos dungeons, 46 / 40 in guild content. (Labyrinth 69% ATK / 45% HP is not a content option.)
# Guild content also has the Flag of Rage, CRIT DMG +25% (found missing 2026-12-24: real hits in guild content ran 4 to 14% above the
# tool on five monsters, and land within about 3% for most of them with it). The ATK total stays at Mozes's 46%: a further +15%
# for a full Flag of Battle puts the same hits about 3% under on average, so it is not added.
CONTENT_BONUS = {'dungeon': dict(atk=5, hp=5, def_=5), 'siege': dict(atk=5, hp=20, def_=20, cd=25), 'wgb': dict(atk=5, hp=20, def_=20, cd=25)}

def buff_mult(base_pct, effect_pct=0, team_pct=0):
    """1 + buff: the buff % (base x (1 + artifact UP effect %)) is cut to a whole number first (Mozes).
    team_pct = a team-wide buff-effect boost such as Miriam's passive (+35% to ATK/DEF/SPD increasing effects):
    added on top, truncated separately ("truncated twice", Mozes): 30% SPD buff + 35% -> 30 + 10 = 40%."""
    return 1 + (math.floor(base_pct * (1 + effect_pct / 100) + 1e-9) + math.floor(base_pct * team_pct / 100 + 1e-9)) / 100

EXAMPLE = {
    "content": "siege",
    "leader": "Galleon",
    "pool": "all",
    "buildings": "max",
    "target": {"def": 1000, "element": None, "def_break": False, "hp": 1.0, "max_hp": 35000},
    "turn_order": ["Bernard", "Galleon", "Julie"],
    "speed_margin": 5,
    "units": [
        {"name": "Bernard", "awaken": 2, "goal": "speed"},
        {"name": "Julie", "goal": "damage", "skill": 3},
        {"name": "Galleon", "goal": "bruiser", "four_sets": ["Violent"], "floors": {"ACC": 85}, "acc_skill": 3,
         "slot_main": {"4": ["CD", "CR"]}}
    ]
}
TEAM_HELP = """Team file keys (JSON):
  content      siege | wgb | arena | rta | raid | dungeon | toa | pve (tick rate, towers, which leader skills apply)
               rta: bulk counts DEF at 38.5% (unit "def_weight" overrides; DEF-scaling units keep full DEF), and with a
               speed lead the turn order must hold with and without the lead ("check_no_lead": false turns that off)
  leader       unit name whose leader skill is used (optional); read from the monster data when that unit isn't in this run
  pool         all (default) | rta | siege-def | {"deck_types": [24, 25]} for other shared pools saved as decks
  buildings    "max" (default) or {"atk":20,"element_atk":21,"hp":20,"def_":20,"spd":15,"cd":25}
  content_bonus true (default): add the content's own ATK/HP/DEF bonus (dungeon +5/5/5, siege and wgb +5/20/20); false to leave it out
  wave_heal    share of MAX HP (in %) every ally gets back when a wave is cleared (default 20). Used
                for monsters that need full HP (Julie S3) after hitting enemies with a reflect passive
  tower        SPD % from towers/totem in combat SPD (default by content)
  target       {"def": 1000, "element": "Fire"|null, "def_break": true/false (default: unset = full DEF unless a break is planned: each unit's score counts the chance a planned source lands it before its hits),
                "low_hp_reduction": [0.5, 40] (target passive: damage taken -40% while its HP is under 50%,
                read before each hit, so it kicks in between the hits of a multi-hit skill (Zan): Water Golem "Barrier",
                Giant's Keep golems), "reflect": 15 (reflect passive: the target takes 15% less and the attacker takes
                the 15%: Dark Golem "Reflection of Pain", Necropolis golems), "count": 2 (how many of this enemy the wave has;
                an AoE takes the reflect of each, default 1), "dmg_reduction": 30 (any other damage-taken
                reduction on the target, passive or buff; adds to low_hp_reduction and Brand, net reduction capped at 70%),
                "def_buff": true (DEF +70%; cancels a DEF break), "max_hit_pct": 10 (no hit can exceed 10% of max HP), "hp": 1.0 (target's HP share before the skill), "max_hp": 35000 (target max HP; the
                'CRIT DMG+ as enemy HP is good/bad' lines and skill formulas with "Target Current HP %" are read before each hit,
                so they change as the target's HP drops; "Target MAX HP" in skill formulas reads max_hp),
                "brand": false, "buffed": false, "boss": true/false (boss battle: e.g. Agrius's passive DEF ignore), "spd": 175 (the boss's combat SPD) and "slow": true (its SPD x0.7), both read by that passive,
                boss passives (knowledge/12, Zan 2026-12-11): "cr_halved": true + "cr_bonus": 5 x beneficial effects
                granted in battle (Spiritual Realm Spiritual Pact, boss wave only; the +15% element bonus is added after halving),
                "barrier_hits": 7 (Necropolis Soul Barrier: the first N hits deal nothing), "revive_pct": 50 and "max_hp_cut": 30
                (Necropolis Fallen Immortal: revives once at 50% HP; hits shrink its max HP by 30% of the damage), "shield_pct": 10
                (Steel Will's shield after the first swing), "debuff_needs_crit": true (Spiritual Realm Ancient Crystal Orb: a
                damaging skill's debuffs land only on a crit), "element_taken": {"Water": 50} (rift beast Twisted Body: damage taken
                +50% from that element), "weak_taken_less": 20 (Sacreon: 20% less from units weak to it), "counter_top": true
                (Sacreon phases 2-3: turns to the element that beats the check's main attacker), "steel_will_buffs": 2
                (Steel Fortress Steel Will: damage taken -20% per buff on the boss, no cap; shield + DEF up from the first
                hit = 2; in kill checks the buffs and the shield come back after every attack unless a "buff_block" debuff
                is on the boss, Zan 2026-12-23), "counter_after_hits": 7 (Giant's Keep Fend Off, see below). Not modelled: Punisher's Crypt
                Reverser (no hard data: use "dmg_reduction" for a guess and say so), Dragon's Fury, Thunderbolt.}
  turn_order   names in move order; if the first has an attack bar boost skill, the others must move right after it
  speed_margin combat SPD gap kept between consecutive units in turn_order (default 5)
  keep_speed_order true = no unit may pass another: units keep the order of their current builds' combat SPD (gaps may
               shrink). Units without a full current build are free. Build the fastest units first so the rest fit under them
  leader_skill {"attr": "Attack Power", "amount": 25, "area": "General", "element": null} for a leader not in the file
  exclude_runes / exclude_artifacts   ids kept out of the pool (e.g. runes another run already used)
  (attacker) leave_under 30: after this hit (and the allies that swing with it) the target must be at or under 30% of its max HP,
                else the run counts as failed (a first AoE that must leave the wave for a second AoE to finish)
  (target) counter_after_hits 7: the target counterattacks right after that many hits (Giants boss Fend Off); a planned
               kill on it reports how often it is still alive at that hit
  (unit) damage_boost 30: a teammate raises this monster's damage by 30% (Support Drone 30), on every part of the hit
  (unit) damage_amp 30: damage taken +30% on the target, added to Brand and the target's reductions (Mirinae's Cursed Music 30)
  (unit) damage_mult 20: a separate x1.2 on skill damage, not on artifact additional damage (Dr. Matteo stunned or asleep)
  (unit) own_buffs 5: beneficial effects on this monster when it hits, for damage that grows per buff (Elsharion). Unset =
               the buffs in its plan
  (unit) enemy_debuffs 4: harmful effects on the enemy when this monster hits, for damage that grows per debuff (Argen S3).
               Unset = DEF break, brand and slow on the target
  (unit) damage_scale {"3": 1.08}: skill 3's damage x1.08, to match a hit measured in the game (seen / predicted)
  turn_sim     a wave (or the whole turn_sim) may say "atb_effects": false and "spd_cap": 300 (Necropolis boss 'The Time of
               the Dead': attack bar skill effects don't activate and attack speed is capped; the cap's value is not known)
  turn_sim     may also carry "waves": [{"name": "Wave 1", "enemies": [{"name", "spd"}]}, ...] with each kill check's
               "wave": n, and "after_previous": true on a kill that starts when the one before it on the same wave is
               finished (a side crystal first, then the boss it left untouched). Attack bars reset each wave; a skill used in one wave is still on cooldown in the next (one tick
               less). A wave ends when its last planned kill is finished
  weaker_skill false: turn off the second build. By default, when one monster makes a planned kill alone with the planned
               skill but not with its other one, the team is built once more with its runes and artifacts picked for the
               skill that fails (its own Brand counted), and kept only if every planned kill still works
  search       "auto" (default): with kill_checks, a quick search first, then a wider one only for the monsters of a planned kill
               that misses. "normal": one search at the normal width, as teams without kill_checks always get
               "deep": after "auto", look for the very best builds: a full search of each unit's runes that stops only when nothing
               better is left or the time is up (setting DEEP_SECONDS), other artifact and relic pairs, and trades between
               units. The notes say how much better each build could still get, and what kept the search from finishing. Takes
               minutes per unit. (unit) deep_seconds 300: another time limit than DEEP_SECONDS for this unit.
               (unit) deep_start {"runes": [ids], "arts": [ids]}: a build of an earlier run to start from, so it can't come out worse
  usual_gear   false: always give supports the best free gear. By default, with kill_checks, a tank or other support keeps the
               runes and artifacts of most of its saved decks (or its artifacts alone) when no planned kill gets less sure,
               the move order holds and every minimum is met. (unit) usual_gear true / false: add or leave out that monster
  break_miss   false: pick artifacts by the normal run only. By default, between artifacts that leave every planned kill as sure,
               a damage dealer gets the ones that do more in the runs where DEF break misses or lands late
  random_skills false: don't replay boss kills that name no attackers with random skill picks (see random_skill_check)
  upgrade_hunt true: after the build, try every held grindstone and enchanted gem on the picked runes and list the ones that help most
                     ("grinds" = grindstones only)
               (by success rate when the team has kill_checks, else by goal score). Gems are not tried
  standing     {"Hathor": {"floors": {"RES": 100}, "four_sets": ["Will"]}, "Josephine|rta": {"crit": "never"}}: standing
               calls, the settings a monster always gets. Keys are monster names, or "Name|content" for one kind of
               content (that one wins). Any unit key can be given; what the unit itself says in "units" wins, key by key
               (floors, speed, min_sets and slot_main are merged). --standing file.json loads them from a file
  settings     {"RTA_DEF_WEIGHT": 0.385, "BRUISER_CR_FLOOR": 70, "RELIABLE_RATE": 0.99, "TRADE_MIN_GAIN": 1, "TRADE_MAX_LOSS": 5,
               "DAMAGE_ROLL": 0.03, "KILL_SAMPLES": 20000, "KILL_DEFAULT_RES": 50, "DEBUFF_DEFAULT_RES": 15, "TURN_SIM_TURNS": 12}:
               the optimizer's judgment numbers (defaults shown); only the ones named change. --list-settings prints them
  speed_tiers  [{"name": "A", "min_plus": 200}, {"name": "B", "min_plus": 150, "max_plus": 190}]: bands of in-game "+" speed.
               A unit with "tier": "B" gets that band as its "+" speed limits; the report's speed ladder names each
               unit's band and lists the pairs whose order changes or ties under no lead and under each speed lead
  turn_sim     {"enemies": [{"name": "Water Golem", "spd": 119}], "turns": 12, "enemy_turn_fails": false}: simulates the
               opening turn order from the final speeds (attack bar skills, speed buffs, cooldowns), says when the first
               enemy moves, orders the debuff odds by it, and tells each kill check whether an enemy moves before the kill is
               finished; "enemy_turn_fails": true counts such a kill as a failed run. unit "ai": [3, 1] = skill priority
  trade_back   true = after the first pass, let a unit take runes from another unit when the team gains: the taker and the
               units it took from are rebuilt, and the swap is kept when their relative score changes add up to more than
               "trade_min_gain" percent (default 1) and no unit loses more than "trade_max_loss" percent (default 5).
               Takes two to four times as long as the first pass alone. "trade_passes" (default 1) repeats it.
  retry_failed true (default) = when a unit gets no build, build the team once more with the failed units first, and
               keep that try if more units (counted by priority) get a build. Speed rules always keep room for units not
               built yet (a unit that must outspeed another is held above that unit's own minimum, down the chain).
  decks        several teams built from ONE pool in one run (Temple of Chaos: three decks, no rune, artifact or monster
               used twice). A list of {"name": "Deck 1", "units": [...], "leader": ..., "target": {...}}; every other team
               key can be set per deck and otherwise comes from the top level. Decks are built in the order listed, so the
               first deck gets first pick of the runes. Use it in place of the top-level "units".
  debuff_effect {"def": 30, "def_boss": 15} a stronger DEF break on the enemy (Deborah's is added automatically); ally_crit_dmg 100 (Euldong, automatic)
  buff_effect  team-wide boost to buff effects, e.g. {"atk": 35, "def": 35, "spd": 35}; Miriam's is added automatically
  allies       teammates not optimized in this run whose passives still count, e.g. ["Miriam"] (see TEAM_PASSIVES)
  passive_stats true (default): always-on stat bonuses from passives count (PASSIVE_STATS, e.g. Shaina +25 ACC, Guillaume
               +100 CRIT DMG, Eintau +50% ATK); also a unit key. false turns them off
  final_aura   true (default): after all builds, every monster is rescored with the aura sets (Fight etc.) of the whole final team
  (unit) self_boss_damage true (default): SELF_BOSS_PASSIVE passives count against a target with "boss": true (Himmel, Kiel +100%, wind Centaur Knight +50%)
  (unit) extra_turns "always" / "never": extra turns and full attack bars that depend on chance or on the enemy (EXTRA_TURN, FULL_BAR) are
               left out unless "always"; "never" also turns off the ones that depend on a kill, a crit or full HP
  (unit) first_turn_bonus true: Kyle's and Dhalsim's +100% also counts on their first turn of the battle; unhit_bonus false: never counts
  (target) immune_inability true: skills with a bonus against stun / sleep immune targets get it (IMMUNE_BONUS: Brandia S3 +50%, Lyn S3 +30%); "boss": true implies it
  team_passives true (default); false = ignore TEAM_PASSIVES
  relics       true (default) lets each unit pick any of the account's relics (they are shared); false = none
  debuff_plan  {"enemy": {"res": 40, "element": null, "immunity": true}, "moves": [{"unit": "Galleon", "skill": 3}]} = the
               chance each harmful effect lands on one enemy, move by move ("immunity": true = Will on the enemy; a strip
               that lands removes it for the moves after it). "moves" left out = fastest first, each unit's highest
               debuff skill. Works for every content
  (attacker) enemy_turns 2: the target takes that many turns of its own after this hit and before the next one (on the last hit:
                before the plan ends). Continuous damage ticks at the start of each (5% of max HP per effect, soaked by shields, doubled by
                Sath; with Groa every other enemy of the wave loses half of it, not in boss battles) and bombs go off when their turns
                run out (ATK x multiplier; no crit, DEF, element or glancing). Left out = counted from the simulated turn order, nothing
                after the last hit. Skills that set off bombs (Seara S3, Zibrolta S3, Carrack S3) need no enemy turn. What lands follows
                the skill's rate and the target's RES, like any debuff
  (target) dot_pct 5: HP share one continuous damage effect takes per turn; "dot_immune": true = it never lands
           (unset = true for a boss in content "dungeon" and "toa": final Abyss and ToA bosses are immune; give false for a mid-boss such as Kuhn or a B10 boss)
  (unit) bomb_mult {"1": 4.2}: size of a bomb (x ATK, before skill-ups) the monster data doesn't have: the bombs on
               Firecracker, Bombardment and Dancing Star, Figaro's and Thuban's passives. Without it that bomb counts for nothing
  (kill check) effects_on_target 8: harmful effects on the target when the hits land; skills whose damage grows with them
                (Kro S3 +50% each, Brandia S3 +40% each, Xiao Lin S3, Naomi) are raised by that
  (kill check) need_pct 50: the listed hits must take 50% of the target's max HP instead of killing it (raid bosses)
  kill_checks  [{"name": "Wave 1 golems", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50, "low_hp_reduction": [0.5, 40]},
                 "attackers": [{"unit": "Julie", "skill": 3}],
                 "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break"}]}]  (debuffs: def_break | brand | buff_block, counted only
               as often as they land: skill rate x (1 - max(15%, RES - ACC)), glancing stops it; "rate" overrides the data) = planned kills, attackers in hit order; the report gives each
               kill's chance (crit, glancing and the +-3% damage roll simulated per hit) and their product as the success rate
               A kill that names no DEF break source, with target "def_break" left unset, gets every teammate that can break DEF
               (active skill, or a passive on its attacks) as a source, timed like a named one; a break set by hand is
               taken as given and the report warns that it is not checked
               A hit by a Boomerang Warrior or Chakram Dancer gets a teammate of the other family as its team-up partner
               ("with", skill 1) by itself; after a skill that hits all enemies only against a boss. "with": [] = no partner
  units        list, in the order they pick runes. Per unit:
    name, awaken (1|2, optional), unit_id (optional, picks a copy), unit_master_id (optional: builds a monster that is not
                 in the box, e.g. one in monster storage or a base 2-3 star unit, as a fresh max-skilled copy)
    goal         speed | damage | bruiser | tank
    target       the enemy this unit's damage is scored against (keys like the team target), when it differs from the team's; a unit
                 named in a planned kill gets that kill's enemy by itself (team "plan_targets": false turns that off)
    skill        damage goal: skill number (default: highest damage); damage_skills for bruiser (default: all damaging)
    four_sets    allowed 4-sets (e.g. ["Violent"]); omit for any set or broken
    two_sets     allowed 2-sets (optional)
    min_sets     {"Fight": 3} = at least this many completed 2-sets of a set (aura sets on supports; Intangible may complete one if it is the only broken set)
    slot_main    {"2": ["SPD"], "4": ["CD","CR"], "6": ["ATK%"]}
    floors       {"ACC": 85, "CR": 100, "RES": 60, "HP": 30000, "DEF": 1000, "SPD": 250}  (SPD = combat SPD)
                 "DEF+": 2381 (also "HP+", "ATK+") = the monster screen's green bonus; UNIT_FLOORS adds hard rules (Icaru DEF+ 2381)
                 CR benchmarks: 70 functional bruiser (bruiser default), 85 sure crit with element advantage,
                 100 endgame RTA / nuker comps; set "CR": 0 to drop the bruiser default
                 ACC above 85 is wasted: resist chance never drops below 15% (100% RES - 85% ACC)
    acc_skill    skill whose artifact accuracy line counts toward the ACC floor
    soft_floors  ["CR", "HP+", "SPD+"]: minimums that turn into targets when no build meets them all (stats first, "SPD+" last).
                 "target_floors": ["ACC"] = a target from the start, with a light push. The report lists what is short. The Team builder marks a logged team's numbers this way.
    speed        {"min": 250, "max": 300, "faster_than": "X", "slower_than": "Y"}; "min_plus" / "max_plus" = the same limits
                 as the in-game "+" speed (rune SPD + Swift bonus), e.g. {"min_plus": 230}. Floors take "+" keys too:
                 "HP+", "ATK+", "DEF+", "SPD+" = the green bonus; "CR+", "CD+", "RES+", "ACC+" = the monster screen totals
    buffs        list overriding team buffs on this unit: atk_up, cr_up, def_up, spd_up
    team_sets    {"Fight": 4} aura sets on the other units (default: counted from units already optimized)
    relic        relic id to fix one, or "none"; "relic_main": "auto" (default: no ATK relic unless the unit deals ATK-based
                 damage) | "any" | "hp" | "atk" | "def"
    artifact_damage  true on a tank or bruiser goal = artifact-damage unit: built bulky, artifacts picked for the summed
                 additional damage per hit (Ramael and Judiah, Ganymede). Scored as bulk x the damage of its skills, so every hit
                 of a multi-hit skill carries the lines and a single-hit monster gets less out of them
    damage_first true on a tank or bruiser goal = when damage and bulk compete, damage wins (see DAMAGE_FIRST_TILT): for
                 monsters whose extra damage matters more than being a little tankier. Nothing is forbidden or required
    vs_element   "Fire" = the enemy element this monster is built to face: "damage taken from Fire" lines count in full and the
                 other elements' not at all (without it all five count as an average), and "damage on Fire" lines, the
                 crit bonus and glancing count too unless the target already names an element
    attack_element  "Wind" = the enemy element this monster is built to kill, any goal: wherever its build is scored on damage,
                 "damage on Wind" lines, the element's crit bonus and glancing count as against a Wind enemy. It wins over the
                 team's general target; a planned kill keeps its real enemy. Separate from vs_element (what it has to survive)
    attack_weight  0 to 100 (default 100): how much attack_element counts. 50 = half its damage is scored against that element and
                 half against an enemy with no element, for a monster that also fights other things
    left_artifact / right_artifact   any goal: what that one artifact is picked for, whatever the rest of the build does:
                 "damage" (the damage-first score), "bulk" (effective HP, "damage taken from" lines included) or, on the
                 right (type) artifact only, "accuracy": the goal's score x the chance that its debuffs land, so skill
                 accuracy wins bulk or damage only for what it adds to landing. It reads "acc_skill" when given, else every
                 skill with a debuff or strip (a monster that needs accuracy on several skills gains less from one line).
                 Enemy RES: the target's "res", else 50 in PvE and 100 elsewhere (85 ACC = the useful maximum)
    ignore_def   damage skills that ignore DEF come from the skill data; false turns it off, [3] names the skill numbers
    sonia_proof  RTA only. true | 3000 | {"atk_plus": 2100, "lead": 0}: keep combat DEF above 60% of an enemy Sonia's
                 unbuffed combat ATK so her Guard Crush (S2) can't ignore it (true = SONIA_PROOF_ATK; dict = her screen +ATK)
    ignore_def_vs  1800 (or {"def": 1800}): Sonia side, an ATK floor so Guard Crush ignores DEF up to that target DEF
    skill_levels "max" (default: max skill-ups), "export" (the export's skill levels, e.g. 2A units not skilled up) or levels by
                 skill, e.g. {"2": 2} (skill 2 at level 2, the rest maxed: a cooldown left long on purpose)
    extra_skills damage goal: more skills scored with the main one, e.g. [{"skill": 1, "weight": 1.5, "coop": true,
                 "target": {...}}] = the S1 a unit swings when an ally's Team Up pulls it, weighted by the expected pulls
    crit         "auto" (default: skills that always crit are read from ALWAYS_CRIT) | "always" (every attack crits: CR counts
                 for nothing) | "never" (not built to crit: CR and CD count for nothing, no bruiser CR floor) | [2] = these
                 skill numbers always crit
    style        build style, picked by the player (the tool never recommends one): speed_first | speed_addl | tanky_bruiser | crit_bruiser | acc_controller | res_wall | res_acc_wall | tank_healer | slow_nuker | speed_booster
                 Sets the goal and soft targets (a build short of a target scores lower but is allowed). "style_targets":
                 {"CR": 90, "RES": 0} changes or drops targets (keys CR, CD, RES, ACC, HP+, SPD+); "style_strength":
                 lean | firm (default; must in PvE, siege offense, arena and WGB) | must (= floors). Hard floors still win. See STYLES.
    use_runes    [rune ids] and use_arts [artifact ids]: this unit takes exactly these pieces and picks before everyone else
                 (team "alternatives": true also returns up to nine other builds per unit in result['alts'])
    priority     number, default 1. A higher number picks its runes before the other units (and before the other decks of a
                 "decks" file), and its gains and losses count that many times in the trade-back pass.
    locked       true = keep this unit's build as it is (RTA build when content or pool is rta, siege defense build when
                 pool is siege-def, otherwise the runes it wears); its runes are reserved and its speed counts in every
                 speed rule. {"runes": [ids], "artifacts": [ids]} names the build yourself
    cap          damage goal: main-skill damage past this counts 1% (a must-kill skill only has to kill)
    coop_main    true: score the main skill as a co-op attack (artifact line 225 'Co-op/counter DMG' applies)
"""

# ---------------------------------------------------------------- monster data
def build_data(mpath, spath, out):
    M = json.load(open(mpath, encoding='utf-8')); S = json.load(open(spath, encoding='utf-8'))
    sk = {s['id']: s for s in S}
    mons = {}
    for m in M:
        if not m.get('com2us_id'): continue
        def pack(s):
            eff = []
            for e in s.get('effects') or []:
                nm = e['effect']['name'] if isinstance(e.get('effect'), dict) else e.get('effect')
                eff.append([nm, e.get('chance') or 0, e.get('quantity') or 0, bool(e.get('aoe')), bool(e.get('self_effect'))])
            return dict(c2u=s.get('com2us_id'), slot=s['slot'], name=s['name'], passive=s.get('passive'), aoe=s.get('aoe'),
                               hits=s.get('hits') or 1, mult=s.get('multiplier_formula') or '', ups=s.get('level_progress_description') or [],
                               cd=s.get('cooltime'), eff=eff)
        skills = [pack(sk[sid]) for sid in m.get('skills') or [] if sid in sk]
        # a Homunculus can learn other skills than its first ones: every skill of its type and element (ids share the first digits)
        alt = [pack(s) for s in S if s['com2us_id'] // 10000 == skills[0]['c2u'] // 10000 and s['slot'] < 4] if m.get('homunculus') and skills else None
        ls = m.get('leader_skill') or None
        if ls: ls = dict(attr=ls['attribute'], amount=ls['amount'], area=ls['area'], element=ls.get('element'))
        mons[str(m['com2us_id'])] = dict(name=m['name'], element=m['element'], archetype=m['archetype'], awaken=m.get('awaken_level'),
                                         hp=m.get('max_lvl_hp'), atk=m.get('max_lvl_attack'), def_=m.get('max_lvl_defense'), spd=m.get('speed'),
                                         cr=m.get('crit_rate'), cd=m.get('crit_damage'), res=m.get('resistance'), acc=m.get('accuracy'),
                                         skills=skills, leader=ls, **({'alt': alt} if alt else {}))
    with gzip.open(out, 'wt', encoding='utf-8') as f:
        json.dump(mons, f, separators=(',', ':'))
    print(f'wrote {out}: {len(mons)} monsters')

def find(paths):
    for p in paths:
        if p and os.path.exists(p): return p
    return None

def load_data(arg, export_path):
    here = os.path.dirname(os.path.abspath(__file__)); ed = os.path.dirname(os.path.abspath(export_path))
    p = find([arg, os.path.join(here, 'team-data.json.gz'), os.path.join(ed, 'team-data.json.gz'), '/mnt/user-data/uploads/team-data.json.gz'])
    if p:
        return json.load(gzip.open(p, 'rt', encoding='utf-8'))
    for d in (here, ed, os.path.join(here, '..', 'swarfarm-cache'), os.path.join(here, 'extras'), '/mnt/user-data/uploads'):
        mp, sp = os.path.join(d, 'bestiary-monsters.json'), os.path.join(d, 'bestiary-skills.json')
        if os.path.exists(mp) and os.path.exists(sp):
            tmp = os.path.join('/tmp', 'team-data.json.gz'); build_data(mp, sp, tmp)
            return json.load(gzip.open(tmp, 'rt', encoding='utf-8'))
    sys.exit('No monster data: put team-data.json.gz (or bestiary-monsters.json + bestiary-skills.json) next to the script or pass --data')

# ---------------------------------------------------------------- skills
def skill_ups(s):
    dmg = sum(float(x) for u in s['ups'] for x in re.findall(r'Damage \+(\d+)%', u)) / 100
    rate = sum(float(x) for u in s['ups'] for x in re.findall(r'Effect Rate \+(\d+)%', u))
    mult = sum(float(x) for u in s['ups'] for x in re.findall(r'(?:Attack Bar Recovery|Recovery|Shield|Heal)[^+]*\+(\d+)%', u)) / 100
    return dmg, rate, mult

def boost_of(s):
    """Attack bar boost to allies (max skills, multiplicative skill-ups) and whether it gives a SPD buff."""
    q = 0; spd = False
    for nm, ch, qty, aoe, selfe in s['eff']:
        if nm == 'Increase ATB' and aoe: q = max(q, qty)
        if nm == 'Increase ATK SPD' and aoe: spd = True
    return q * (1 + skill_ups(s)[2]), spd

TOKEN_DEFAULTS = {"Attacker's Level": 40, 'Alive Enemies': 4, 'Living Ally %': 1, 'Target Current HP %': 1, 'Target SPD': 200,
                  'Relative SPD': 1, 'Target MAX HP': 30000, 'Alive Allies %': 1, 'Current HP %': 1, 'Missing HP': 0,
                  'Surviving Allies': 4, 'Life Share': 0, 'Life Share (AOE)': 0}
FORMULA_ERRORS = set()   # formulas that could not be read (reported, never silently scored as 0)
def is_fixed(formula):
    """SWARFARM marks fixed damage as '... (Fixed)': it skips DEF, crit and the artifact terms."""
    return '(Fixed)' in (formula or '')

def eval_mult(formula, atk, df, hp, spd, tokens=None):
    """Evaluate a SWARFARM multiplier formula on numpy arrays; returns raw damage per hit. tokens: overrides for
    TOKEN_DEFAULTS, e.g. {'Target Current HP %': 0.5, 'Target MAX HP': 318810} (values may be numpy arrays)."""
    if not formula: return 0 * atk
    f = formula.replace('(Fixed)', '').strip()
    env = {'ATK': atk, 'DEF': df, 'MAX_HP': hp, 'SPD': spd, 'CUR_HP': hp}
    f = f.replace('{MAX HP}', '(MAX_HP)').replace('{Current HP}', '(CUR_HP)')
    for tok in ('ATK', 'DEF', 'SPD'):
        f = f.replace('{%s}' % tok, '(%s)' % tok)
    for i, (tok, v) in enumerate(dict(TOKEN_DEFAULTS, **(tokens or {})).items()):
        if '{%s}' % tok not in f: continue
        if isinstance(v, np.ndarray):
            env['TOKV%d' % i] = v; f = f.replace('{%s}' % tok, '(TOKV%d)' % i)
        else: f = f.replace('{%s}' % tok, '(%s)' % v)
    f = re.sub(r'\b[A-Z][A-Z_]+\b', lambda m: m.group(0) if m.group(0) in env else '1', f)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            return eval(f, {'__builtins__': {}, 'min': np.minimum, 'max': np.maximum}, env) * np.ones_like(atk)
    except Exception:
        FORMULA_ERRORS.add(formula)
        return 0 * atk

# ---------------------------------------------------------------- export
class Account:
    def __init__(self, D):
        self.D = D
        for u in D['unit_list']:   # some exports store these lists as JSON strings
            for k in ('runes', 'artifacts', 'skills', 'relics'):
                if isinstance(u.get(k), str): u[k] = json.loads(u[k])
                elif isinstance(u.get(k), dict): u[k] = list(u[k].values())
        self.units = {u['unit_id']: u for u in D['unit_list']}
        self.use = {}
        def add(kind, i, what): self.use.setdefault((kind, i), set()).add(what)
        for dk in D.get('deck_list') or []:
            for e in dk.get('equip') or []:
                for r in e.get('rune_id_list') or []: add('r', r, ('deck', dk['deck_type'], e['unit_id']))
                for a in e.get('artifact_id_list') or []: add('a', a, ('deck', dk['deck_type'], e['unit_id']))
        for x in D.get('world_arena_rune_equip_list') or []: add('r', x['rune_id'], ('rta', 0, x.get('occupied_id')))
        for x in D.get('world_arena_artifact_equip_list') or []: add('a', x['artifact_id'], ('rta', 0, x.get('occupied_id')))
        g = D.get('guildsiege_defense_deck_equip_list') or {}
        for v in (g.values() if isinstance(g, dict) else g):
            for e in (v.get('equip') or [] if isinstance(v, dict) else []):
                for r in e.get('rune_id_list') or []: add('r', r, ('siege-def', 0, e['unit_id']))
                for a in e.get('artifact_id_list') or []: add('a', a, ('siege-def', 0, e['unit_id']))
        self.runes = []
        for r in D.get('runes') or []: self._addr(r, 0)
        for u in D['unit_list']:
            for r in u.get('runes') or []: self._addr(r, u['unit_id'])
        self.arts = []
        for a in D.get('artifacts') or []: self._adda(a, 0)
        for u in D['unit_list']:
            for a in u.get('artifacts') or []: self._adda(a, u['unit_id'])
        self.locks = {x['rune_id'] for x in D.get('rune_lock_list') or []}
        # relics are shared: one relic can sit on many monsters at once, so every unit may pick any relic
        self.relics = []; seen = set()
        for r in list(D.get('relics') or []) + [x for u in D['unit_list'] for x in (u.get('relics') or [])]:
            if r['rid'] in seen: continue
            seen.add(r['rid'])
            c, thr, pct = r['sec_effect'][:3]
            self.relics.append(dict(id=r['rid'], level=r.get('upgrade_curr', 0), main=RELIC_MAIN.get(r['pri_effect'][0]),
                                    mainval=r['pri_effect'][1], code=c, thr=thr, pct=pct, kind=RELIC_CODES.get(c)))

    def _addr(self, r, owner):
        stars = r['class'] - 10 if r['class'] > 10 else r['class']
        if r['upgrade_curr'] < 12 or stars < 6: return
        v = np.zeros(11)
        v[IDX[r['pri_eff'][0]]] += r['pri_eff'][1]
        if r.get('prefix_eff') and r['prefix_eff'][0]: v[IDX[r['prefix_eff'][0]]] += r['prefix_eff'][1]
        for s in r['sec_eff']: v[IDX[s[0]]] += s[1] + (s[3] if len(s) > 3 else 0)
        self.runes.append(dict(id=r['rune_id'], slot=r['slot_no'], set=r['set_id'], v=v, raw=r, owner=owner, main=r['pri_eff'][0]))

    def _adda(self, a, owner):
        if a.get('level', 0) < 12: return
        L = {}
        for s in a['sec_effects']: L[s[0]] = L.get(s[0], 0) + s[1]
        self.arts.append(dict(id=a['rid'], type=a['type'], attr=a['attribute'], style=a['unit_style'], main=a['pri_effect'][0],
                              mainval=a['pri_effect'][1], L=L, owner=owner, raw=a))

    def uses(self, kind, i):
        return sorted({u[0] if u[0] != 'deck' else f'deck type {u[1]}' for u in self.use.get((kind, i), ())})

# ---------------------------------------------------------------- unit model
def strongest_skill(skills):
    """The hardest hitting skill on a reference stat line. A bomb ignores DEF but never crits: about twice a hit of the same size that
    crits for +150% into 1,000 DEF."""
    one = np.array([1.0])
    return max(skills, key=lambda s: float(eval_mult(s['mult'], one * 3000, one * 1000, one * 30000, one * 200)[0]) * (s.get('hits') or 1) * (2 if is_bomb(s) else 1))

def learned_skills(u, m):
    """A Homunculus with the skills this copy has learned ("alt" in the monster data = every skill it can learn)."""
    got = {sid for sid, _ in u.get('skills') or []}
    own = {s['slot']: s for s in m.get('alt') or [] if s['c2u'] in got}
    return dict(m, skills=[own.get(s['slot'], s) for s in m['skills']]) if own else m

class Unit:
    def __init__(self, spec, acc, data):
        self.spec = spec
        name = spec['name'].lower()
        cands = []
        for u in acc.D['unit_list']:
            m = data.get(str(u['unit_master_id']))
            if not m: continue
            if spec.get('unit_id') and u['unit_id'] != spec['unit_id']: continue
            if m['name'].lower() != name: continue
            if spec.get('awaken') and m['awaken'] != spec['awaken']: continue
            if spec.get('element') and m['element'].lower() != spec['element'].lower(): continue
            decks = sum(1 for dk in acc.D.get('deck_list') or [] if u['unit_id'] in dk.get('unit_id_list', []))
            cands.append((m['awaken'] or 0, u['class'], u['unit_level'], decks, sum(l for _, l in u['skills']), u['unit_id'], u, m))
        if not cands:
            # owned but not in the box (Zan 2026-12-11 ownership rules): monster storage, advanced storage (inventory items of
            # type 12), or a base 2-3 star monster the player can always get. "unit_master_id" names it; it is taken as a
            # fresh level 40, max skilled copy wearing nothing.
            mid_ = str(spec.get('unit_master_id') or '')
            m_ = data.get(mid_) if mid_ else None
            if m_ and m_['name'].lower() == name:
                cands.append((m_['awaken'] or 0, 6, 40, 0, 0, -int(mid_), dict(unit_id=-int(mid_), unit_master_id=int(mid_), **{'class': 6}, unit_level=40, skills=[], runes=[], artifacts=[]), m_))
                spec.setdefault('_not_in_box', True)
        if not cands: sys.exit(f"Not in the export (or not in the monster data): {spec['name']}")
        cands.sort(key=lambda c: c[:6], reverse=True)
        self.u, self.m = cands[0][6], learned_skills(cands[0][6], cands[0][7])
        self.name = spec['name']; self.uid = self.u['unit_id']
        self.copies = len(cands)
        # "skill_levels": "export" scores the export's skill levels instead of max skill-ups (default "max"):
        # level L applies the first L-1 skill-ups (2026-12-11, asked for by the Dragons thread; opt-in, default unchanged).
        self.skill_note = 'max'
        if spec.get('skill_levels', 'max') == 'export':
            lv = {sid: l for sid, l in self.u.get('skills') or []}
            self.skill_note = 'from the export (' + ', '.join(f"S{s['slot']} {lv[s['c2u']]}/{len(s['ups']) + 1}" for s in
                                self.m['skills'] if not s.get('passive') and s.get('c2u') in lv) + ')'
            self.m = dict(self.m, skills=[dict(s, ups=s['ups'][:max(0, lv[s['c2u']] - 1)]) if s.get('c2u') in lv else s
                                          for s in self.m['skills']])
        elif isinstance(spec.get('skill_levels'), dict):   # {"2": 2}: these skills at that level, the rest maxed (a Teon left one skill-up short)
            lv = {int(k): max(1, int(v)) for k, v in spec['skill_levels'].items()}
            self.skill_note = 'max except ' + ', '.join(f"S{s['slot']} {min(lv[s['slot']], len(s['ups']) + 1)}/{len(s['ups']) + 1}" for s in self.m['skills'] if s['slot'] in lv)
            self.m = dict(self.m, skills=[dict(s, ups=s['ups'][:lv[s['slot']] - 1]) if s['slot'] in lv else s for s in self.m['skills']])
        elif spec.get('skill_levels', 'max') != 'max':
            sys.exit(f"{spec['name']}: skill_levels must be \"max\", \"export\" or levels by skill number")
        bm_ = None
        if spec.get('bomb_mult') is not None:   # {"1": 4.2}: bomb size (x ATK, before skill-ups) where the data has none
            bm_ = spec['bomb_mult']
            try: bm_ = {int(k): float(v) for k, v in (bm_ if isinstance(bm_, dict) else {next((s['slot'] for s in self.m['skills'] if bombs_of(s)), 0): bm_}).items()}
            except (TypeError, ValueError): sys.exit(f"{spec['name']}: bomb_mult must be a number, or numbers by skill, e.g. {{\"1\": 4.2}}")
            bad_ = [k for k in bm_ if not any(s['slot'] == k and bombs_of(s) for s in self.m['skills'])]
            if bad_ or any(v <= 0 for v in bm_.values()): sys.exit(f"{spec['name']}: bomb_mult needs a skill that plants a bomb and a number above 0")
        self.m = dict(self.m, skills=with_bomb_sizes(self.m['skills'], bm_))
        self.skills = [s for s in self.m['skills'] if not s.get('passive')]
        self.dmg_skills = [s for s in self.skills if s['mult']]
        self.passives = [s for s in self.m['skills'] if s.get('passive')]
        # a passive that attacks by itself after the monster's own attack (Teshar's Tempest)
        self.follow = next((dict(s, passive=False, every=(s.get('cd') or 1) - sum('Cooltime Turn -1' in x_ for x_ in s.get('ups') or []), **FOLLOW_UP[s['c2u']]) for s in self.passives if s.get('c2u') in FOLLOW_UP), None)
        c = spec.get('crit', 'auto')
        if not (c in ('auto', 'always', 'never') or isinstance(c, list)):
            sys.exit(f"{spec['name']}: crit must be \"auto\", \"always\", \"never\" or a list of skill numbers")
        self.crit = c
        self.locked = bool(spec.get('locked'))
        self.priority = float(spec.get('priority') or 1)
        self.style = None; self.soft = {}
        if spec.get('style'):
            stl = STYLES.get(str(spec['style']).lower())
            if not stl: sys.exit(f"{spec['name']}: unknown style '{spec['style']}' (styles: {', '.join(STYLES)})")
            self.style = str(spec['style']).lower()
            strength = str(spec.get('style_strength', 'firm')).lower()
            if strength not in ('lean', 'firm', 'must'): sys.exit(f"{spec['name']}: style_strength must be lean, firm or must")
            tg = dict(stl['targets'])
            for k, v in (spec.get('style_targets') or {}).items():
                K = k.upper()
                if K not in STYLE_KEYS: sys.exit(f"{spec['name']}: unknown style target '{k}' (use {', '.join(STYLE_KEYS)})")
                if v in (None, '', 0): tg.pop(K, None)
                else: tg[K] = float(v)
            self.dmg_skills_ = [s for s in self.m['skills'] if not s.get('passive') and s['mult']]
            if stl['goal'] == 'damage' and not self.dmg_skills_: stl = dict(stl, goal='bruiser')
            spec['goal'] = stl['goal']
            if stl.get('artifact_damage') and 'artifact_damage' not in spec: spec['artifact_damage'] = True
            # sets the search must try (soft: nothing is forbidden)
            self.style_sets = [x for x in stl['sets'] if x.lower() in SETID]
            if strength == 'must':
                fl = dict(spec.get('floors') or {})
                for k, v in tg.items(): fl[k] = max(float(fl.get(k, 0)), v)
                spec['floors'] = fl
            else:
                self.soft = tg; self.soft_w = STYLE_LEAN if strength == 'lean' else STYLE_FIRM
                if 'CR' not in {k.upper() for k in (spec.get('floors') or {})}:   # the style's soft CR replaces the bruiser's hard CR 70
                    spec['floors'] = dict(spec.get('floors') or {}, CR=0)
            self.style_strength = strength
            self.tilt = stl.get('tilt')
        self.goal = spec.get('goal', 'damage')
        if self.goal not in ('speed', 'damage', 'bruiser', 'tank'):
            sys.exit(f"{self.name}: unknown goal '{self.goal}' (use speed, damage, bruiser or tank)")
        if spec.get('vs_element'):
            e_ = str(spec['vs_element']).strip().capitalize()
            if e_ not in ELEM_DMG_LINE: sys.exit(f"{self.name}: vs_element must be one of {', '.join(ELEM_DMG_LINE)}, not {spec['vs_element']!r}")
            spec['vs_element'] = e_
        if spec.get('attack_element'):
            e_ = str(spec['attack_element']).strip().capitalize()
            if e_ not in ELEM_DMG_LINE: sys.exit(f"{self.name}: attack_element must be one of {', '.join(ELEM_DMG_LINE)}, not {spec['attack_element']!r}")
            spec['attack_element'] = e_
        if spec.get('attack_weight') is not None:
            try: w_ = float(spec['attack_weight'])
            except (TypeError, ValueError): w_ = -1
            if not 0 <= w_ <= 100: sys.exit(f"{self.name}: attack_weight must be a number from 0 to 100, not {spec['attack_weight']!r}")
        for k, ok_ in ARTIFACT_AIMS.items():
            if spec.get(k) and spec[k] not in ok_: sys.exit(f"{self.name}: {k} must be one of {', '.join(ok_)}, not {spec[k]!r}")
        if self.goal == 'damage' and not self.dmg_skills:
            sys.exit(f"{self.name} has no damaging skill in the monster data, so the damage goal can't be scored; use speed, bruiser or tank")
        if spec.get('skill') and self.goal == 'damage' and not (self.skill(spec['skill']) or {}).get('mult'):
            sys.exit(f"{self.name}: skill {spec['skill']} deals no damage in the monster data; pick another skill or leave 'skill' out")
        for k in ('four_sets', 'two_sets', 'min_sets'):
            for sname in spec.get(k) or []:
                if sname.lower() not in SETID: sys.exit(f"{self.name}: unknown set '{sname}' in {k}")
        for sl, mains in (spec.get('slot_main') or {}).items():
            for mn in mains:
                if mn not in STID: sys.exit(f"{self.name}: unknown main stat '{mn}' in slot_main (use {', '.join(STID)})")
        # Zan's CR benchmarks: 70 = functional bruiser, 85 = sure crit with element advantage, 100 = endgame RTA /
        # nuker comps. Bruisers get a 70 CR floor unless the team file sets its own ("CR": 0 turns it off).
        if (self.goal == 'bruiser' and not any(k.upper() in ('CR', 'CR+') for k in (spec.get('floors') or {}))
                and self.needs_cr(self.dmg_skills)):
            spec['floors'] = dict(spec.get('floors') or {}, CR=BRUISER_CR_FLOOR)
        for k in (spec.get('floors') or {}):
            if k.upper().rstrip('+') not in ('HP', 'ATK', 'DEF', 'SPD', 'CR', 'CD', 'RES', 'ACC'):
                sys.exit(f"{self.name}: unknown stat '{k}' in floors")
        self.result = None

    crit, locked, passives = 'auto', False, ()
    style, soft, soft_w, tilt, style_sets, style_strength = None, {}, 0.0, None, (), None
    priority = 1.0   # defaults for units built without __init__ (tests)

    def always_crit(self, s):
        """True when skill s always lands as a critical hit for this unit."""
        if self.crit == 'always': return True
        if self.crit == 'never': return False
        if isinstance(self.crit, list): return s['slot'] in self.crit
        only = ALWAYS_CRIT_ONLY.get(s['name'])
        if only is not None and self.m['name'] not in only:
            return any(p['name'] in ALWAYS_CRIT_PASSIVE for p in self.passives)
        return s['name'] in ALWAYS_CRIT or any(p['name'] in ALWAYS_CRIT_PASSIVE for p in self.passives)

    def needs_cr(self, skills):
        """CRIT Rate is worth something only if the unit crits and some scored skill does not always crit."""
        if self.crit == 'never': return False
        # Zan 2026-12-20: a unit with an always-crit damage skill is built around it (Mihyang S2, Josephine S1): CR is a
        # dead stat even though its other skills can miss crits, unless the team file scores a named non-always-crit skill.
        if self.crit == 'auto' and any(self.always_crit(s) for s in self.dmg_skills):
            named = [self.skill(n) for n in ([self.spec.get('skill')] if self.spec.get('skill') else self.spec.get('damage_skills') or [])]
            named = [s for s in named if s]
            if not named or any(self.always_crit(s) for s in named): return False
        return any(not is_fixed(s['mult']) and not is_bomb(s) and not self.always_crit(s) for s in skills)

    def uses_cd(self, skills):
        """CRIT DMG is worth something only if some scored skill can crit (fixed damage never does, e.g. Woosa S2)."""
        return self.crit != 'never' and any(not is_fixed(s['mult']) and not is_bomb(s) for s in skills)

    def cond_crit(self):
        return [s['name'] for s in self.m['skills'] if s['name'] in COND_CRIT] if self.crit == 'auto' else []

    def label(self):
        aw = '2A ' if self.m['awaken'] == 2 else ''
        return f"{aw}{self.m['name']} ({self.m['element']}, id {self.uid})"

    def skill(self, n):
        for s in self.skills:
            if s['slot'] == n: return s
        return self.follow if self.follow and self.follow['slot'] == n else None

# ---------------------------------------------------------------- stat model
class Ctx:
    """Team-level settings shared by every unit."""
    def __init__(self, team, units, data):
        self.content = team.get('content', 'siege')
        if self.content not in CONTENT: sys.exit(f"Unknown content '{self.content}' (use {', '.join(CONTENT)})")
        tick, tower, areas = CONTENT[self.content]
        self.tick = tick / 100
        self.tower = team.get('tower', tower) / 100
        b = team.get('buildings', 'max')
        self.b = dict(MAX_BUILDINGS) if b == 'max' else {**{k: 0 for k in MAX_BUILDINGS}, **b}
        self.content_bonus = CONTENT_BONUS.get(self.content, {}) if team.get('content_bonus', True) else {}
        for k, v in self.content_bonus.items(): self.b[k] = self.b.get(k, 0) + v
        self.lead = None
        if team.get('leader'):
            lu = next((u for u in units if u.name.lower() == team['leader'].lower()), None)
            ls = lu.m['leader'] if lu else None
            if lu is None:   # leader not optimized in this run (units built one at a time): read its leader skill from the data
                cands = [m for m in data.values() if m['name'].lower() == team['leader'].lower() and m.get('leader')]
                if not cands: sys.exit(f"Leader '{team['leader']}' not found in the monster data")
                ls = cands[0]['leader']
            if ls and ls['area'] in areas: self.lead = ls
        if team.get('leader_skill'): self.lead = team['leader_skill']  # a leader not in the team file
        # RTA (Zan 2026-12-16): bans and the leader pick decide the lead each fight, so a speed lead is not guaranteed.
        # The turn order must hold both with towers only and with towers + the speed lead. "check_no_lead": false turns it off.
        self.two_lead = (self.content == 'rta' and bool(self.lead) and self.lead.get('attr') == 'Attack Speed'
                         and team.get('check_no_lead', True) is not False)
        self.target = dict(dict(defense=1000, element=None, def_break=None, hp=1.0, max_hp=35000, brand=False, buffed=False, boss=False), **{('defense' if k == 'def' else k): v for k, v in (team.get('target') or {}).items()})
        self.margin = team.get('speed_margin', 5)
        self.buff_effect = {k: float(v) for k, v in (team.get('buff_effect') or {}).items()}  # e.g. Miriam {"atk": 35, "def": 35, "spd": 35}
        self.passive_notes = []
        self.debuff_effect = {k: float(v) for k, v in (team.get('debuff_effect') or {}).items()}   # e.g. Deborah {"def": 30, "def_boss": 15}
        self.ally_cd = float(team.get('ally_crit_dmg') or 0); self.ally_cd_from = ''
        # accuracy a teammate's passive gives (Shaina's Precision: Boomerang Warrior +25)
        self.ally_acc = {}; self.passive_stats_on = team.get('passive_stats', True) is not False
        # Boomerang Warriors and Chakram Dancers whose partner family is on the team: every attack of theirs is a joint one
        fams_ = {int(u.u['unit_master_id']) // 100 for u in units}
        self.team_up_leads = {u.m['name'] for u in units if TEAM_UP_FAMILY.get(int(u.u['unit_master_id']) // 100) in fams_}
        self.has_allies = len(units) > 1 or bool(team.get('allies'))
        # +X% damage on enemies with no buffs from a teammate's or own passive (Female Warrior)
        self.unbuffed_dmg = {}; self.measured_on = team.get('measured_hits', True) is not False
        if team.get('team_passives', True):
            for u in units:
                for s in u.m.get('skills') or []:
                    pu = PASSIVE_UNBUFFED_DMG.get(s['name']) if s.get('passive') else None
                    if pu:
                        for o in units:
                            if o is u or o.m['name'] in pu[1]: self.unbuffed_dmg[o.m['name']] = max(self.unbuffed_dmg.get(o.m['name'], 0), pu[0])
        if self.measured_on:
            for u in units:
                for s in u.m.get('skills') or []:
                    if s['name'] in MEASURED_HITS: self.passive_notes.append(MEASURED_HITS[s['name']]['note'] + ' ("measured_hits": false turns it off)')
        if team.get('team_passives', True):
            if self.unbuffed_dmg: self.passive_notes.append('Female Warrior counted: ' + ', '.join(f"{k} +{v:g}% damage" for k, v in self.unbuffed_dmg.items()) + ' (added to their artifact damage lines) on enemies with no beneficial effects (the target is taken as unbuffed unless "buffed" is set)')
        if self.passive_stats_on:
            for u in units:
                for s in u.m.get('skills') or []:
                    pa = PASSIVE_ALLY_ACC.get(s['name']) if s.get('passive') else None
                    if pa:
                        for o in units:
                            if o is not u and o.m['name'] in pa[1]: self.ally_acc[o.m['name']] = max(self.ally_acc.get(o.m['name'], 0), pa[0])
        if team.get('team_passives', True):
            present = [u.m['name'] for u in units] + list(team.get('allies') or [])
            for nm, eff in TEAM_PASSIVES.items():
                if any(p.lower() == nm.lower() for p in present):
                    for k, v in eff.get('buff_effect', {}).items(): self.buff_effect[k] = max(self.buff_effect.get(k, 0), v)
                    if eff.get('buff_effect'): self.passive_notes.append(f"{nm}'s passive counted: buff effects +{', +'.join(f'{v:g}% {k.upper()}' for k, v in eff.get('buff_effect', {}).items())} for the whole team")
                    for k, v in eff.get('debuff_effect', {}).items(): self.debuff_effect[k] = max(self.debuff_effect.get(k, 0), v)
                    if eff.get('debuff_effect'): self.passive_notes.append(f"{nm}'s passive counted: a DEF break on the enemy is {eff['debuff_effect']['def']:g}% stronger ({eff['debuff_effect']['def_boss']:g}% on a boss)")
                    if eff.get('ally_crit_dmg'):
                        self.ally_cd = max(self.ally_cd, eff['ally_crit_dmg']); self.ally_cd_from = nm
                        self.passive_notes.append(f"{nm}'s passive counted: allies' CRIT DMG +{eff['ally_crit_dmg']:g}% when they attack")

    def lead_pct(self, unit, stat):
        ls = self.lead
        if not ls: return 0.0
        if ls['area'] == 'Element' and ls['element'] != unit.m['element']: return 0.0
        key = {'spd': 'Attack Speed', 'atk': 'Attack Power', 'hp': 'HP', 'def': 'Defense', 'cr': 'Critical Rate',
               'cd': 'Critical DMG', 'res': 'Resistance', 'acc': 'Accuracy'}[stat]
        return ls['amount'] / 100 if ls['attr'] == key else 0.0

def set_flags(counts, nint, four_ids):
    """Which 4-set is complete (Intangible may complete one); returns dict set->bool and free intangible count."""
    done = {}; used_int = np.zeros_like(nint)
    for st in four_ids:
        full = counts[st] >= 4
        withi = (counts[st] + nint - used_int) >= 4
        done[st] = full | withi
        used_int = used_int + np.where(~full & withi, 1, 0)
    return done, nint - used_int

def intangible_usable(counts, nint):
    """Intangible completes a set only when exactly one set in the build is broken (Zan 2026-12-11): 4 Fatal + 1 Blade +
    1 Intangible completes Blade, but 3 Blade + 1 Guard + 1 Will + 1 Intangible completes nothing. Broken = a set whose
    rune count is not a whole number of sets (4 for 4-sets, 2 for 2-sets). Runes of sets not in `counts` each count as
    broken (a full 6-rune build is assumed), so callers should count every set (score_many does). Returns the Intangible
    count that may still complete a set."""
    known = sum(v for k, v in counts.items() if k != INTANG)
    other = np.maximum(0, 6 - nint - known)
    broken = other + sum(((v % (4 if k in FOUR_SETS else 2)) != 0).astype(int) for k, v in counts.items() if k != INTANG)
    return np.where(broken == 1, nint, 0)

TWO_SET_PRIO = {'damage': [4, 19, 1, 2], 'bruiser': [1, 4, 2, 19], 'speed': [1, 2], 'tank': [1, 2]}
ALL_TWO_SETS = [4, 19, 1, 2, 6, 7, 21, 20, 22, 23]
def two_set_counts(counts, int_free, prio):
    """Completed 2-sets per set id. A spare Intangible rune completes at most one 2-set: the first set in prio
    that is one rune short (the old code let one Intangible rune complete every such set at once)."""
    if not np.any(int_free): return {st: counts[st] // 2 for st in prio}
    out = {}; left = int_free
    for st in prio:
        use = (counts[st] % 2 == 1) & (left > 0)
        out[st] = (counts[st] + use) // 2
        left = left - use
    return out

def two_shield(counts, nint):
    """Completed Shield sets, an Intangible rune included when Shield is the only broken set."""
    sid = SETID['shield']
    if sid not in counts: return 0
    return counts[sid] // 2 + ((counts[sid] % 2 == 1) & (intangible_usable(counts, nint) > 0))

def make_fn(unit, ctx, arts_L, arts_flat, team_sets, buffs, spd_lo, spd_hi, mode=None, relic=None, spd0_lo=0, spd0_hi=10_000):
    # the build score's DEF break for this unit: the chance a planned break is up before its hits (see plan_def_break)
    # and the enemy it is scored against: its own "target", else the planned kill that leans on it most (see plan_targets)
    utg_ = dict(ctx.target, def_break=unit.brk_p) if getattr(unit, 'brk_p', None) is not None else ctx.target
    if getattr(unit, 'own_target', None): utg_ = dict(utg_, **unit.own_target)
    # "attack_element": the element this monster is built to kill. It wins over the team's general target, but a planned kill (or
    # the unit's own "target") keeps the real enemy's element, neutral included
    if unit.spec.get('attack_element') and 'element' not in (getattr(unit, 'own_target', None) or {}):
        utg_ = dict(utg_, element=unit.spec['attack_element'], element_share=float(unit.spec.get('attack_weight', 100)) / 100)
    elif unit.spec.get('vs_element') and not utg_.get('element'): utg_ = dict(utg_, element=unit.spec['vs_element'])
    # the Soul Barrier is broken by the whole team's hits, so a build score leaves it out (it made every short skill score 0);
    # damage() itself still counts it, and the planned kills count it across all attackers
    stg_ = dict(utg_, barrier_hits=0) if utg_.get('barrier_hits') else utg_
    """Vectorised objective for one unit. Returns fn(V, counts, nint, S) -> (score, feasible)."""
    m = unit.m; spec = unit.spec; b = ctx.b; L = arts_L
    four_allowed = [SETID[s.lower()] for s in spec.get('four_sets', [])]
    two_allowed = [SETID[s.lower()] for s in spec.get('two_sets', [])]
    min_sets = {SETID[k.lower()]: int(v) for k, v in (spec.get('min_sets') or {}).items()}
    floors = dict(spec.get('floors') or {})
    for k, v in UNIT_FLOORS.get(m['name'], {}).items(): floors[k] = max(v, floors.get(k, 0))   # hard rules win
    if spec.get('sonia_proof') and ctx.content == 'rta': floors['DEF'] = max(floors.get('DEF', 0), sonia_proof_def(ctx, spec['sonia_proof']))
    if spec.get('ignore_def_vs'): floors['ATK'] = max(floors.get('ATK', 0), ignore_def_atk(spec['ignore_def_vs']))
    # "+" keys = the monster screen's numbers (2026-12-20, Zan: one switch between "+" and combat stats). HP+/ATK+/DEF+/SPD+
    # are the green bonus (SPD+ = rune SPD + the Swift bonus, the number players quote). CR+/CD+/RES+/ACC+ are the screen
    # totals (base + runes, sets, artifacts): turned into combat floors by adding the leader, teammates' aura sets and buildings.
    for k in list(floors):
        K = k.upper()
        if K in ('CR+', 'CD+', 'RES+', 'ACC+'):
            off = {'CR+': 100 * ctx.lead_pct(unit, 'cr'), 'CD+': b['cd'] + 100 * ctx.lead_pct(unit, 'cd'),
                   'RES+': 10 * team_sets.get(23, 0) + 100 * ctx.lead_pct(unit, 'res'),
                   'ACC+': 10 * team_sets.get(22, 0) + 100 * ctx.lead_pct(unit, 'acc')}[K]
            if spec.get('passive_stats', True) and getattr(ctx, 'passive_stats_on', True): off += passive_stats(m)[K[:-1].lower()] + (getattr(ctx, 'ally_acc', {}).get(m['name'], 0) if K == 'ACC+' else 0)
            floors[K[:-1]] = max(floors.get(K[:-1], 0), floors.pop(k) + off)
    _sp = spec.get('speed') or {}
    plus_lo = max(_sp.get('min_plus', 0), max([v for k, v in floors.items() if k.upper() == 'SPD+'] or [0]))
    plus_hi = _sp.get('max_plus', 10_000)
    floors = {k: v for k, v in floors.items() if k.upper() != 'SPD+'}
    # "soft_floors" that no build could meet (see build_unit): scored as targets instead of minimums. Hard rules stay.
    relaxed_ = {}
    for K in getattr(unit, 'relaxed', ()):
        if K == 'SPD+':
            if plus_lo > 0: relaxed_[K] = plus_lo; plus_lo = 0
            continue
        K = K[:-1] if K in ('CR+', 'CD+', 'RES+', 'ACC+') else K
        for k in [k for k in floors if k.upper() == K]:
            relaxed_[K] = floors.pop(k)
            if K in UNIT_FLOORS.get(m['name'], {}): floors[K] = UNIT_FLOORS[m['name']][K]
    if plus_lo > 0 or plus_hi < 10_000:   # safe combat-SPD bounds for pruning (Swift's rounding can shift it by 1); exact check in fn
        _fix = m['spd'] + math.ceil(m['spd'] * (ctx.lead_pct(unit, 'spd') + ctx.tower) - 1e-9)
        if plus_lo > 0: spd_lo = max(spd_lo, plus_lo + _fix - 1)
        if plus_hi < 10_000: spd_hi = min(spd_hi, plus_hi + _fix)
    acc_sk = spec.get('acc_skill')
    acc_line = L.get({1: 407, 2: 408, 3: 409}.get(acc_sk, 0), 0)
    goal = mode or unit.goal
    tilt_ = unit.tilt if goal == 'bruiser' and not mode else None
    first_ = bool(spec.get('damage_first')) and goal in ('tank', 'bruiser') and not mode
    if first_: tilt_ = DAMAGE_FIRST_TILT
    soft_ = {} if mode else {k: (STYLE_KEYS[k], float(v)) for k, v in (unit.soft or {}).items() if v}
    if soft_ and ('CR' in soft_ or 'CD' in soft_):   # crit targets only where the monster's damage can crit
        if not unit.dmg_skills or not unit.needs_cr(unit.dmg_skills): soft_.pop('CR', None)
        if not unit.dmg_skills or unit.crit == 'never' or not unit.uses_cd(unit.dmg_skills): soft_.pop('CD', None)
    soft_w_ = unit.soft_w
    if relaxed_ and not mode:
        lean_ = {str(k).upper() for k in spec.get('target_floors') or []}; lean_ |= {k[:-1] for k in lean_ if k[:-1] in ('CR', 'CD', 'RES', 'ACC')}
        for K, v in relaxed_.items():
            if v > 0: soft_[K] = ({**STYLE_KEYS, **SOFT_KEYS}[K], float(v), STYLE_LEAN if K in lean_ else STYLE_FIRM)
    fight_w_ = 0.0 if mode or getattr(unit, 'plain', False) else getattr(unit, 'fight_w', 0.0)
    sole_ = None if mode or getattr(unit, 'plain', False) or spec.get('cap') is not None else getattr(unit, 'sole_kill', None)
    # "both" (set by weaker_skill_pass): the planned kill must also work with the monster's other skill
    both_ = None if mode or getattr(unit, 'plain', False) else getattr(unit, 'both', None)
    if both_: buffs = set(buffs) | set(both_['buffs']); sole_ = None
    elem_atk = b['element_atk'] / 100
    ps_ = passive_stats(m) if spec.get('passive_stats', True) and getattr(ctx, 'passive_stats_on', True) else passive_stats({})
    ps_['acc'] += getattr(ctx, 'ally_acc', {}).get(m['name'], 0)
    fl_up = {k.upper() for k in floors}
    prio = list(two_allowed) + [s_ for s_ in min_sets if s_ not in FOUR_SETS] + ([6, 22] if 'ACC' in fl_up else []) + ([7, 23] if 'RES' in fl_up else []) + TWO_SET_PRIO.get(goal, [])
    prio = list(dict.fromkeys(prio + ALL_TWO_SETS))
    def stats(V, counts, nint):
        if not getattr(fn, 'partial', False): nint = intangible_usable(counts, nint)
        four, int_free = set_flags(counts, nint, [3, 5, 8, 10, 11, 13])
        twos = two_set_counts(counts, int_free, prio)
        def two(st): return twos[st]
        lead = lambda s: ctx.lead_pct(unit, s)
        rm = (relic or {}).get('main'); rv = (relic or {}).get('mainval', 0) / 100
        hp = m['hp'] * (1 + V[:, HPP] / 100 + rv * (rm == 'hp') + 0.15 * two(1) + 0.08 * (two(21) + team_sets.get(21, 0)) + b['hp'] / 100 + lead('hp')) + V[:, HP] + arts_flat['HP']
        df = m['def_'] * (1 + V[:, DEFP] / 100 + rv * (rm == 'def') + 0.15 * two(2) + 0.08 * (two(20) + team_sets.get(20, 0)) + b['def_'] / 100 + lead('def') + ps_['defp'] / 100) + V[:, DEF] + arts_flat['DEF']
        atk = m['atk'] * (1 + V[:, ATKP] / 100 + rv * (rm == 'atk') + 0.35 * four[8] + 0.08 * (two(19) + team_sets.get(19, 0)) + b['atk'] / 100 + elem_atk + lead('atk') + ps_['atkp'] / 100) + V[:, ATK] + arts_flat['ATK']
        spd = m['spd'] + V[:, SPD] + ps_['spd'] + np.ceil(m['spd'] * (lead('spd') + ctx.tower + 0.25 * four[3] + b['spd'] / 100 * 0) - 1e-9)
        spd0 = m['spd'] + V[:, SPD] + ps_['spd'] + np.ceil(m['spd'] * (ctx.tower + 0.25 * four[3]) - 1e-9)   # same, without the leader skill
        cr = m['cr'] + V[:, CR] + 12 * two(4) + 100 * lead('cr') + ps_['cr']
        cd = m['cd'] + V[:, CD] + 40 * four[5] + b['cd'] + 100 * lead('cd') + ps_['cd']
        res = m['res'] + V[:, RES] + 20 * two(7) + 10 * (two(23) + team_sets.get(23, 0)) + 100 * lead('res') + ps_['res']
        accv = m['acc'] + V[:, ACC] + 20 * two(6) + 10 * (two(22) + team_sets.get(22, 0)) + 100 * lead('acc') + ps_['acc']
        ok = np.ones(len(V), bool)
        bound = getattr(fn, 'bound', False)   # deep search: an upper limit for any sets, which are checked on their own
        # there a Swift set's speed comes with V, rounded for the combat speed: without the leader or on the card it can be 1 more
        up_ = 1 if bound else 0; spd0 = spd0 + up_
        if four_allowed and not bound:
            ok &= np.any([four[s] for s in four_allowed], axis=0)
        if two_allowed and not bound:
            ok &= np.any([two(s) >= 1 for s in two_allowed], axis=0)
        for s_, n_ in min_sets.items() if not bound else ():   # "min_sets": {"Fight": 3} = at least 3 completed Fight sets (aura sets on supports)
            ok &= two(s_) >= n_
        rdmg = np.zeros_like(atk); rred = np.zeros_like(atk)
        if relic and relic.get('kind'):
            what, by, _ = relic['kind']
            # start-of-battle stats without passive bonuses (relic notes: passives don't count)
            thr_ = {'hp': hp, 'def': df - m['def_'] * ps_['defp'] / 100, 'atk': atk - m['atk'] * ps_['atkp'] / 100, 'spd': spd - ps_['spd']}[by]
            n = np.floor(thr_ / relic['thr'] + 1e-9)
            bonus = n * relic['pct'] / 100
            # stat bonuses add to the base-stat % like rune % (Zan 2026-12-10): + bonus x base stat
            if what == 'atk': atk = atk + m['atk'] * bonus
            elif what == 'def': df = df + m['def_'] * bonus
            elif what == 'hp': hp = hp + m['hp'] * bonus
            elif what == 'dmg': rdmg = bonus
            elif what == 'red': rred = bonus
            # Restore (HP recovery and shields +X%) isn't modelled as such; RTA rule (Zan 2026-12-16): Restore HP +13% counts at
            # least as good as Resolute HP +10%, so it is scored as damage taken -(bonus x 10/13)
            # Zan 2026-12-23: Restore boosts healing and shields only, so it is worth nothing on a monster whose skills neither
            # heal nor shield (e.g. Galleon)
            elif what == 'shield' and any(e_[0] in HEAL_EFFECTS for s_ in m.get('skills') or [] for e_ in s_.get('eff') or []): rred = bonus * 10 / 13
        # monster-screen bonus (green "+"): runes, rune sets and artifacts only (relic main stat left out: not confirmed it shows there)
        card = dict(hp=m['hp'] * (V[:, HPP] / 100 + 0.15 * two(1)) + V[:, HP] + arts_flat['HP'],
                    df=m['def_'] * (V[:, DEFP] / 100 + 0.15 * two(2)) + V[:, DEF] + arts_flat['DEF'],
                    atk=m['atk'] * (V[:, ATKP] / 100 + 0.35 * four[8]) + V[:, ATK] + arts_flat['ATK'])
        return dict(fight=two(19) * np.ones(len(V)), hp=hp, df=df, atk=atk, spd=spd, spd0=spd0, cr=cr, cd=cd, res=res, acc=accv, rdmg=rdmg, rred=rred,
                    hp_plus=card['hp'], df_plus=card['df'], atk_plus=card['atk'],
                    spd_plus=V[:, SPD] + up_ + math.ceil(m['spd'] * 0.25 - 1e-9) * four[3], cr_plus=m['cr'] + V[:, CR] + 12 * two(4),
                    cd_plus=m['cd'] + V[:, CD] + 40 * four[5], res_plus=m['res'] + V[:, RES] + 20 * two(7),
                    acc_plus=m['acc'] + V[:, ACC] + 20 * two(6)), ok

    art_dmg = bool(spec.get('artifact_damage'))
    def addl(st):
        """Additional damage one hit carries from the artifact lines (% of ATK / HP / DEF / SPD), all lines summed."""
        return st['atk'] * L.get(219, 0) / 100 + st['hp'] * L.get(218, 0) / 100 + st['df'] * L.get(220, 0) / 100 + st['spd'] * L.get(221, 0) / 100

    ign_spec = spec.get('ignore_def')   # None = from the skill data; false = never; [3] = these skill numbers
    def def_rule(s):
        """None = no DEF ignore; else a rule tuple (see IGNORE_DEF_RULES); ('full',) = ignores all DEF."""
        if ign_spec is not None:
            return ('full',) if bool(ign_spec) and (ign_spec is True or s['slot'] in ign_spec) else None
        if getattr(ctx, 'measured_on', False) and s['name'] in MEASURED_HITS and MEASURED_HITS[s['name']].get('rule'): return MEASURED_HITS[s['name']]['rule']
        r = IGNORE_DEF_RULES.get(s['name'])
        if r: return None if r[0] == 'cond' else r
        if any(e[0] == 'Ignore DEF' for e in s['eff']): return ('full',)
        for p in getattr(unit, 'passives', []):          # passives that ignore DEF on every attack
            r = IGNORE_DEF_RULES.get(p['name'])
            if r and r[0] != 'cond': return r
        return None
    def ignores_def(s): return def_rule(s) is not None

    def bomb(st, s, tg=None):
        """One bomb of skill s: ATK (with the ATK buff the planter has) x multiplier x skill-ups x the artifact Bomb DMG line. Damage-taken
        reductions of the target and Brand apply (Brand: Zan 2027-01-02); teammates' damage boosts are not counted (not confirmed)."""
        tgt = utg_ if tg is None else tg
        atk = st['atk'] * (buff_mult(50, L.get(204, 0) + L.get(226, 0), getattr(ctx, 'buff_effect', {}).get('atk', 0)) if 'atk_up' in buffs else 1)
        low = tgt.get('low_hp_reduction'); red = float(tgt.get('dmg_reduction') or 0) / 100 + (low[1] / 100 if low and np.mean(tgt.get('hp', 1)) < low[0] else 0)
        mult = s['mult'] if is_bomb(s) else f"{s['bomb_mult']}*{{ATK}}" if s.get('bomb_mult') else ''
        return eval_mult(mult, atk, st['df'], st['hp'], st['spd']) * (1 + skill_ups(s)[0]) * (1 + L.get(210, 0) / 100) * (1 - min(0.7, red - (0.25 if tgt.get('brand') else 0)))

    def damage(st, skills, hit='expected', tg=None, coop=False, lead=None):
        """Skill damage averaged over `skills`. hit: 'expected' (glancing and crit chance), 'crit' or 'noncrit'.
        tg: target override (dict like ctx.target). coop: the hit is a co-op attack (pulled by an ally's Team Up), so the
        artifact line 225 'Co-op/counter DMG +X%' applies, added to damage dealt like the element damage line (Zan 2026-12-11).
        lead: the unit's own attack that a teammate joins, which gets line 225 too (Zan's 1x Dragons clip 2026-12-24).
        None = yes when its Boomerang Warrior / Chakram Dancer partner is on the team, or when the skill itself calls allies."""
        tgt = utg_ if tg is None else tg
        if lead is None: lead = m['name'] in getattr(ctx, 'team_up_leads', ()) or (getattr(ctx, 'has_allies', False) and bool(skills) and all(s_.get('c2u') in TEAM_UP_SKILLS for s_ in skills))
        # damage boosters (Zan 2026-12-20): unit "damage_boost": 30 = a teammate raises this monster's damage by 30% (Support
        # Drone, Mirinae's Cursed Music, Dr. Matteo); Euldong's ally CRIT DMG applies to everyone but its owner
        dboost_ = 1 + float(spec.get('damage_boost') or 0) / 100
        # a passive that raises the monster's OWN damage against a boss (Himmel: +100%; Zan 2026-12-21). Added to the other boosts.
        if tgt.get('boss') and spec.get('self_boss_damage', True): dboost_ += max([SELF_BOSS_PASSIVE.get(s_['name'], 0) for s_ in m.get('skills') or []] or [0]) / 100
        if tgt.get('unhit', True) and spec.get('unhit_bonus', True): dboost_ += sum(UNHIT_DMG.get(s_.get('c2u'), 0) for s_ in m.get('skills') or []) / 100
        ally_cd_ = 0.0 if m['name'] == getattr(ctx, 'ally_cd_from', '') else getattr(ctx, 'ally_cd', 0) / 100
        n_buffs_ = max(len(buffs), float(spec.get('own_buffs') or 0))
        n_debuffs_ = max(float(tgt['def_break'] or 0) + bool(tgt.get('brand')) + bool(tgt.get('slow')), float(spec.get('enemy_debuffs') or 0))
        pids_ = [p_.get('c2u') for p_ in getattr(unit, 'passives', [])]
        atk = st['atk'] * ((buff_mult(50, L.get(204, 0) + L.get(226, 0), getattr(ctx, 'buff_effect', {}).get('atk', 0)) if 'atk_up' in buffs else 1)
                           + n_buffs_ * sum(ATK_PER_BUFF.get(i_, 0) for i_ in pids_) / 100)
        df = st['df'] * (buff_mult(70, L.get(205, 0) + L.get(226, 0), getattr(ctx, 'buff_effect', {}).get('def', 0)) if 'def_up' in buffs else 1)
        # Spiritual Realm 'Spiritual Pact' (Zan 2026-12-11): our CR is halved at battle start, then +5% per beneficial
        # effect granted in battle ("cr_bonus"), then the +15% element bonus is added after halving (100 -> 50 + 15 = 65).
        cr = (st['cr'] / 2 if tgt.get('cr_halved') else st['cr']) + (tgt.get('cr_bonus') or 0) + 30 * ('cr_up' in buffs)
        # Buffs feed everything that reads the stat, artifact additional damage included: ATK UP raises
        # Add'l DMG by ATK, DEF UP (x(1 + 0.7 x (1 + DEF UP / ATK-DEF UP effect lines))) raises Add'l DMG by DEF and DEF-scaling skills,
        # Add'l DMG by ATK, SPD UP (x(1 + 0.3 x (1 + SPD UP effect line))) raises SPD-scaling skills and Add'l DMG by SPD.
        spdv = st['spd'] * (buff_mult(30, L.get(206, 0), getattr(ctx, 'buff_effect', {}).get('spd', 0)) if 'spd_up' in buffs else 1)
        # DEF buff +70% and DEF break -70% add together (both = normal DEF)
        de_ = getattr(ctx, 'debuff_effect', {}); brk_ = 0.7 * (1 + (de_.get('def_boss', de_.get('def', 0)) if tgt.get('boss') else de_.get('def', 0)) / 100)
        # def_break may be a chance (build scores, Zan 2026-12-22): damage is linear in the DEF factor, so the expected damage
        # is that share of broken-DEF damage plus the rest at full DEF
        pb_ = float(tgt['def_break'] or 0); dv_ = 1.0 + (0.7 if tgt.get('def_buff') else 0)
        tdef_n_ = tgt['defense'] * dv_; tdef_b_ = tgt['defense'] * max(0.0, dv_ - brk_)
        tdef = pb_ * tdef_b_ + (1 - pb_) * tdef_n_
        fdef_normal = pb_ * 1000 / (1140 + 3.5 * tdef_b_) + (1 - pb_) * 1000 / (1140 + 3.5 * tdef_n_)
        pg = 0.0; crb = 0
        if tgt['element']:
            if ADV.get(m['element']) == tgt['element']: crb = 15
            elif ADV.get(tgt['element']) == m['element']: pg = 0.5; crb = -15
        es_ = tgt.get('element_share', 1.0); pg *= es_; crb *= es_   # "attack_weight": the rest of the time the enemy has no element
        pc = np.clip((cr + crb) / 100, 0, 1)
        if hit == 'crit': pg, pc = 0.0, np.ones_like(atk)
        elif hit == 'noncrit': pg, pc = 0.0, np.zeros_like(atk)
        fa = es_ * L.get(ELEM_DMG_LINE.get(tgt['element'] or '', 0), 0) / 100 + st.get('rdmg', 0) + (L.get(225, 0) / 100 if coop or lead else 0)
        # Female Warrior's +20% adds to the element and co-op lines instead of multiplying (Zan's 1x Dragons clip 2026-12-24)
        if not tgt.get('buffed'): fa = fa + getattr(ctx, 'unbuffed_dmg', {}).get(m['name'], 0) / 100
        fa = fa + n_debuffs_ * sum(DMG_PER_DEBUFF_PASSIVE.get(i_, 0) for i_ in pids_) / 100
        # Damage taken amplifiers and reductions add together (Zan 2026-12-23, Mozes 2026-04-16, damage doc f_amp): Brand +25%,
        # Mirinae's Cursed Music (unit "damage_amp": 30), damage taken from an element, damage-taken-down passives and buffs.
        # The net reduction is capped at 70%. Reflect, Steel Will and a separate multiplier (Dr. Matteo) multiply on top.
        amp = (0.25 if tgt.get('brand') else 0) + float(spec.get('damage_amp') or 0) / 100
        # damage taken by element of the attacker: target "element_taken": {"Water": 50} (rift beast Twisted Body: +50% from
        # its weak element), "weak_taken_less": 20 (Sacreon: the Guardian and minions take 20% less from units weak to them)
        amp += float((tgt.get('element_taken') or {}).get(m['element'], 0) or 0) / 100
        if tgt.get('weak_taken_less') and tgt.get('element') and ADV.get(tgt['element']) == m['element']: amp -= float(tgt['weak_taken_less']) / 100
        # Dr. Matteo stunned / asleep (unit "damage_mult": 20): its own x1.2 on the skill damage, not on additional damage (Mozes)
        dmult_ = 1 + float(spec.get('damage_mult') or 0) / 100
        redamp = lambda red: 1 - np.minimum(0.7, red - amp)
        total = 0
        lowred = tgt.get('low_hp_reduction')   # [hp share, %], e.g. [0.5, 40]
        refl = (tgt.get('reflect') or 0) / 100   # Dark Golem 'Reflection of Pain' 15%: target takes 15% less
        flatred = (tgt.get('dmg_reduction') or 0) / 100   # other 'damage taken -X%' passives/buffs on the target
        hitcap = (tgt.get('max_hit_pct') or 0) / 100 * tgt['max_hp']   # 'damage per hit can't exceed X% of max HP'
        # Steel Fortress 'Steel Will' (Zan 2026-12-11): damage taken -20% per beneficial effect on the boss, no cap on the
        # count (shield + DEF up from the first hit = 2). Applied as its own factor, outside the 70% reduction cap (unknown).
        steel = max(0.0, 1 - 0.2 * (tgt.get('steel_will_buffs') or 0))
        # Necropolis 'Soul Barrier' (Zan 2026-12-11): the barrier nullifies a number of hits each boss turn (7); damage
        # only counts once it is broken. "barrier_hits" = hits still to break when this skill starts.
        barrier = int(tgt.get('barrier_hits') or 0)
        for s in skills:
            # crit profile (Zan 2026-12-20): always-crit skills crit at any CR (and are taken not to glance); "never" units don't crit
            if hit != 'expected': pc_s, pg_s = pc, pg
            elif unit.always_crit(s): pc_s, pg_s = np.ones_like(atk), 0.0
            elif unit.crit == 'never': pc_s, pg_s = np.zeros_like(atk), pg
            else: pc_s, pg_s = pc, pg
            xcrit_ = SKILL_CRIT.get(s.get('c2u'), {})
            if xcrit_.get('cr') and hit == 'expected' and unit.crit != 'never' and not unit.always_crit(s): pc_s = np.clip((cr + crb + xcrit_['cr']) / 100, 0, 1)
            sdmg = skill_ups(s)[0]
            # Target-HP tokens (2026-12-11): 'Target MAX HP' = the target's max_hp (was a fixed 30,000), and
            # 'Target Current HP %' follows the target's HP share before each hit (was fixed at 100%), e.g. Liam S3
            # {ATK}*(2.5*{Target Current HP %} + 3.5) on a boss at 50% HP is 4.75x ATK on the first hit, not 6x.
            tok_hp = '{Target Current HP %}' in s['mult']
            mult_ = BOSS_MULT.get(s['name'], s['mult']) if tgt.get('boss') else s['mult']
            if getattr(ctx, 'measured_on', False) and s['name'] in MEASURED_HITS:
                mult_ = MEASURED_HITS[s['name']]['mult']; tok_hp = '{Target Current HP %}' in mult_
            # measured hits (rule 2.23: validate the model against real in-game hits): "damage_scale": {"3": 1.08} scales that skill
            ds_ = (unit.spec.get('damage_scale') or {})
            pre_ = float(ds_.get(str(s['slot']), ds_.get(s['slot'], 1)) or 1) if ds_ else 1.0
            if is_bomb(s):   # bomb: no crit, DEF, element or glancing; no artifact terms but "Bomb DMG"
                if hit != 'ad': total = total + bomb(st, s, tgt) * len(bombs_of(s))
                continue
            fas_ = fa_s = fa + (n_debuffs_ * DMG_PER_DEBUFF.get(s.get('c2u'), 0) + n_buffs_ * DMG_PER_BUFF.get(s.get('c2u'), 0)) / 100
            if (tgt.get('boss') or tgt.get('immune_inability')) and s['name'] in IMMUNE_BONUS_ADDS: fas_ = fa_s + IMMUNE_BONUS[s['name']] / 100
            elif tgt.get('boss') or tgt.get('immune_inability'):
                pre_ *= 1 + (IMMUNE_BONUS.get(s['name'], 0) or IMMUNE_BONUS_ONLY.get((unit.m['name'], s['name']), 0)) / 100
            raw = eval_mult(mult_, atk, df, st['hp'], spdv, {'Target MAX HP': tgt['max_hp'], 'Target Current HP %': tgt['hp']}) * pre_
            if is_fixed(mult_):   # fixed damage: no DEF, no crit, no artifact terms (damage doc)
                fx = raw * (s.get('hits') or 1)
                fx = fx * dmult_ * dboost_ * redamp(flatred + (np.where(tgt['hp'] < lowred[0], lowred[1] / 100, 0) if lowred else 0))
                nh = s.get('hits') or 1; brk = min(barrier, nh); barrier -= brk
                total = total + fx * (1 - refl) * steel * (nh - brk) / nh
                if hit == 'ad': total = total - fx * (1 - refl) * steel * (nh - brk) / nh   # no additional damage on fixed hits
                continue
            rule = def_rule(s)
            fdef_full = 1000 / 1140   # ignore-DEF: target DEF 0 (f_def = 0.877)
            if rule is None: fdef = fdef_normal
            elif rule[0] == 'full': fdef = fdef_full
            elif rule[0] == 'chance': fdef = rule[1] * fdef_full + (1 - rule[1]) * fdef_normal
            elif rule[0] == 'boss_spd':
                ig_ = np.clip((spdv - float(tgt.get('spd') or 175) * (0.7 if tgt.get('slow') else 1)) / rule[1], 0, 1) if tgt.get('boss') else 0.0
                fdef = pb_ * 1000 / (1140 + 3.5 * tdef_b_ * (1 - ig_)) + (1 - pb_) * 1000 / (1140 + 3.5 * tdef_n_ * (1 - ig_))
            elif rule[0] == 'def_ratio': fdef = np.where(tdef <= rule[1] * atk + 1e-9, fdef_full, fdef_normal)
            else: fdef = None   # lost_hp: per hit below
            # 'Buff Bonus Damage' (e.g. Julie S3): flat +X% skill damage when the target has any buff (Zan: flat 50%).
            if tgt.get('buffed'): raw = raw * (1 + max([e[2] for e in s['eff'] if e[0] == 'Buff Bonus Damage'] or [0]) / 100)
            # hit-to-hit growth (Zan 2026-12-20, fitted to the BJR5 guide's "Balegyr Damage At a Glance" table, max error under 1
            # damage over 8 cells): Baleygr S3 "the damage increases as you attack" = +10% of the first hit per later hit, so the
            # 5th hit is x1.4 and five hits average x1.2. raw is the per-hit average here.
            g_ = HIT_GROWTH.get((unit.m['name'], int(s['slot'])))
            if g_: raw = raw * (1 + g_ * ((s.get('hits') or 1) - 1) / 2)
            extra_cd = L.get({1: 400, 2: 401, 3: 402, 4: 403}.get(s['slot'], 0), 0) + (L.get(410, 0) if s['slot'] >= 3 else 0)
            extra_cd += (L.get(224, 0) if not s.get('aoe') and not coop else 0)   # 'own turn' only: a co-op hit is not
            extra_cd += xcrit_.get('cd', 0)
            ad = atk * L.get(219, 0) / 100 + st['hp'] * L.get(218, 0) / 100 + df * L.get(220, 0) / 100 + spdv * L.get(221, 0) / 100
            hits = s.get('hits') or 1
            # Per hit: 'CRIT DMG+ as enemy HP is good/bad' reads the target's HP before each hit (Zan), so the
            # good-HP bonus shrinks (and the bad-HP bonus grows) as the expected damage of earlier hits lands.
            hpf = tgt['hp'] * np.ones_like(atk)
            for h in range(hits):
                if barrier > 0:   # hit absorbed by the Soul Barrier: no damage
                    barrier -= 1; continue
                if tok_hp and h > 0:
                    raw = eval_mult(mult_, atk, df, st['hp'], spdv, {'Target MAX HP': tgt['max_hp'], 'Target Current HP %': hpf}) * pre_
                    if tgt.get('buffed'): raw = raw * (1 + max([e[2] for e in s['eff'] if e[0] == 'Buff Bonus Damage'] or [0]) / 100)
                cdv = st['cd'] / 100 + (extra_cd + L.get(222, 0) * hpf + L.get(223, 0) * (1 - hpf)) / 100 + ally_cd_
                if h == 0 and not s.get('after'): cdv = cdv + L.get(411, 0) / 100
                ef = pg_s * 0.7 * (1 + sdmg) + (1 - pg_s) * (pc_s * (1 + sdmg + cdv) + (1 - pc_s) * (1 + sdmg))
                if fdef is None:   # share of DEF ignored follows the target's lost HP before this hit
                    share = np.clip((1 - hpf) / (rule[4] if len(rule) > 4 else 1), rule[1], rule[2]) + (rule[3] if not tgt.get('buffed') else 0)
                    fdh = 1000 / (1140 + 3.5 * tdef * (1 - np.minimum(1, share)))
                else: fdh = fdef
                # Target passive 'damage taken -X% while HP < T' (Water Golem Barrier: 40% below 50%), read before each hit
                fac_ = redamp(flatred + (np.where(hpf < lowred[0], lowred[1] / 100, 0) if lowred else 0)) * (1 - refl) * steel
                fac_ = fac_ * dboost_   # inside the hit loop: a boosted hit brings the target under its HP threshold sooner
                dmg_h = ((1 + fas_) * raw * ef * fdh * dmult_ + ad) * fac_
                if hitcap: dmg_h = np.minimum(dmg_h, hitcap)   # reflect passive: the reflected share is not dealt to the target (Zan)
                # hit='ad': only the additional-damage part (kill checks keep it out of the crit, glancing and +-3% rolls, Mozes)
                total = total + (np.minimum(ad * fac_, dmg_h) if hit == 'ad' else dmg_h)
                hpf = np.maximum(0, hpf - dmg_h / tgt['max_hp'])
        return total / max(1, len(skills))

    # RTA DEF rule (Zan 2026-12-16): DEF is counted at 38.5% when scoring bulk in RTA = 25% normal hits (full DEF)
    # + 45% hits under DEF break (DEF x 0.3) + 30% hits where DEF doesn't count (ignore DEF, fixed damage).
    # Units whose own skills scale on DEF keep full DEF. Unit spec "def_weight": X overrides.
    if spec.get('def_weight') is not None: def_w = float(spec['def_weight'])
    elif ctx.content == 'rta' and not any(re.search(r'\{DEF\}', s.get('mult') or '') for s in unit.skills): def_w = RTA_DEF_WEIGHT
    else: def_w = 1.0
    def ehp(st):
        vs_ = spec.get('vs_element')   # the "damage taken from" lines: the named element in full, else the average of all five
        red = min(0.3, L.get(214, 0) / 100 * 0.3) + (L.get(ELEM_DMG_LINE[vs_] + 5, 0) / 100 if vs_ else sum(L.get(k, 0) for k in range(305, 310)) / 100 / 5)
        red = red + st.get('rred', 0)
        return st['hp'] * (1140 + 3.5 * st['df'] * def_w) / 1000 / (1 - np.minimum(0.7, red))

    if goal == 'damage':
        if spec.get('skill'): dsk = [unit.skill(spec['skill'])]
        else:
            # strongest damaging skill on a reference stat line
            dsk = [strongest_skill(unit.dmg_skills)]
    else:
        dsk = [unit.skill(n) for n in spec['damage_skills']] if spec.get('damage_skills') else unit.dmg_skills
    dsk = [s for s in dsk if s]
    # Extra skills scored alongside the main one (damage goal): "extra_skills": [{"skill": 1, "weight": 1.25,
    # "coop": true, "target": {...}}]: e.g. the S1 a unit swings when an ally's Team Up pulls it, weighted by the expected
    # number of pulls. "cap": damage of the main skill past this counts 1% (it only has to kill). "coop_main": true scores
    # the main skill as a co-op attack.
    cap = spec.get('cap')
    extras = []
    for e in spec.get('extra_skills') or []:
        sk_ = unit.skill(e['skill'])
        if not sk_: continue
        tg_ = dict(stg_, **{('defense' if k == 'def' else k): v for k, v in (e.get('target') or {}).items()})
        if tg_.get('def_break') is None: tg_['def_break'] = utg_.get('def_break')
        extras.append((sk_, float(e.get('weight', 1)), tg_, bool(e.get('coop'))))

    def hit_probs(st, s, tg=None):
        """(crit chance, glancing chance) of skill s against a target, as damage() counts them."""
        tgt = utg_ if tg is None else tg
        cr = (st['cr'] / 2 if tgt.get('cr_halved') else st['cr']) + (tgt.get('cr_bonus') or 0) + 30 * ('cr_up' in buffs) + SKILL_CRIT.get(s.get('c2u'), {}).get('cr', 0)
        pg = 0.0; crb = 0
        if tgt.get('element'):
            if ADV.get(m['element']) == tgt['element']: crb = 15
            elif ADV.get(tgt['element']) == m['element']: pg = 0.5; crb = -15
        es_ = tgt.get('element_share', 1.0); pg *= es_; crb *= es_
        pc = float(np.clip((float(np.ravel(cr)[0]) + crb) / 100, 0, 1))
        if is_fixed(s['mult']) or is_bomb(s): return 0.0, 0.0
        if unit.always_crit(s): return 1.0, 0.0
        if unit.crit == 'never': return 0.0, pg
        return pc, pg

    def crit_p(st, s):
        """Chance that one hit of s crits and does not glance, for arrays of builds."""
        if is_fixed(s['mult']) or is_bomb(s) or unit.crit == 'never': return np.zeros_like(st['cr'])
        if unit.always_crit(s): return np.ones_like(st['cr'])
        el = utg_.get('element'); adv = 15 if el and ADV.get(m['element']) == el else -15 if el and ADV.get(el) == m['element'] else 0
        es_ = utg_.get('element_share', 1.0)
        cr = (st['cr'] / 2 if utg_.get('cr_halved') else st['cr']) + (utg_.get('cr_bonus') or 0) + 30 * ('cr_up' in buffs) + SKILL_CRIT.get(s.get('c2u'), {}).get('cr', 0) + adv * es_
        return np.clip(cr / 100, 0, 1) * (1 - 0.5 * es_ if adv < 0 else 1.0)

    def kill_value(st, sk, need, avg):
        """Score of a hit that has to kill alone: average damage until a full-crit hit reaches `need`, then the chance that it does."""
        co_ = bool(spec.get('coop_main'))
        pk_ = np.where(damage(st, sk, tg=stg_, hit='noncrit', coop=co_) >= need, 1.0, crit_p(st, sk[0]) ** max(1, sk[0].get('hits') or 1))
        return np.where(damage(st, sk, tg=stg_, hit='crit', coop=co_) >= need, need * (1 + pk_) + 0.01 * avg, np.minimum(avg, need))

    def own_brand_p(st, s):
        """Chance that the first hit of this skill leaves its own Brand (0 for skills that don't roll it on every hit)."""
        if s.get('c2u') not in PER_HIT_BRAND or max(1, s.get('hits') or 1) < 2 or stg_.get('brand'): return 0.0
        rate = min(100.0, max([e[1] for e in s['eff'] if e[0] == DEBUFF_EFFECT['brand']] or [0]) + skill_ups(s)[1]) / 100
        acc_ = st['acc'] + arts_L.get({1: 407, 2: 408, 3: 409}.get(s['slot'], 0), 0)
        return rate * (1 - np.maximum(0.15, (float(stg_.get('res', KILL_DEFAULT_RES)) - acc_) / 100))

    def own_brand_value(st, s, need, avg):
        """kill_value for a skill that can leave Brand with its first hit: the hits after it then deal the Brand damage."""
        v = kill_value(st, [s], need, avg); nh = max(1, s.get('hits') or 1); p_ = own_brand_p(st, s)
        if not np.any(p_): return v
        hc_ = damage(st, [s], tg=stg_, hit='crit'); hb_ = (hc_ + (nh - 1) * damage(st, [s], tg=dict(stg_, brand=True), hit='crit')) / nh
        pk_ = crit_p(st, s) ** nh
        vb_ = np.where(hb_ >= need, need * (1 + pk_) + 0.01 * avg, np.minimum(avg * hb_ / np.maximum(1, hc_), need))
        return (1 - p_) * v + p_ * np.maximum(v, vb_)

    # what one artifact is being picked for (set by pick_arts while it chooses a side), None = the goal's own score
    aim_ = None if mode else getattr(unit, 'aim', None)
    acc_slots_ = acc_aim_slots(unit) if aim_ == 'accuracy' else []
    acc_res_ = float(stg_.get('res') or (KILL_DEFAULT_RES if ctx.content in PVE_CONTENT else 100))
    def land(st):
        """Average chance (proc rate left out) that a debuff of these skills is not resisted."""
        return sum(1 - np.clip((acc_res_ - st['acc'] - L.get(406 + n_, 0)) / 100, 0.15, 1) for n_ in acc_slots_) / len(acc_slots_)
    def skill_damage(st, V, counts, nint):
        """Damage per attack for the "added damage" and "damage first" scores. On a monster built bulky the skills are read at the
        ATK and crit it has without runes: runes stay on HP, DEF and SPD instead of drifting into a crit build."""
        if not dsk: return np.maximum(1.0, addl(st))
        if goal in ('tank', 'speed'):
            if not bare_: bare_.append({k_: float(x_[0]) for k_, x_ in stats(V[:1] * 0, {k_: x_[:1] * 0 for k_, x_ in counts.items()}, nint[:1] * 0)[0].items() if k_ in ('atk', 'cr', 'cd')})
            st = dict(st, **{k_: np.full(len(V), x_) for k_, x_ in bare_[0].items()})
        return np.maximum(1.0, damage(st, dsk, tg=stg_))
    bare_ = []   # ATK, CR and CD without runes, filled on first use
    def fn(V, counts, nint, S, detail=False):
        st, ok = stats(V, counts, nint)
        if detail: return st
        open_ = getattr(fn, 'partial', False) or getattr(fn, 'bound', False)   # more runes can follow: no upper limits yet
        for k, v in floors.items():
            k = k.upper()
            if k == 'ACC': ok &= (st['acc'] + acc_line) >= v
            elif k == 'SPD': ok &= st['spd'] >= v
            elif k in ('DEF+', 'HP+', 'ATK+'): ok &= st[{'DEF+': 'df_plus', 'HP+': 'hp_plus', 'ATK+': 'atk_plus'}[k]] >= v
            else: ok &= st[{'HP': 'hp', 'DEF': 'df', 'ATK': 'atk', 'CR': 'cr', 'CD': 'cd', 'RES': 'res'}[k]] >= v
        ok &= st['spd'] >= spd_lo
        if plus_lo > 0: ok &= st['spd_plus'] >= plus_lo
        if plus_hi < 10_000 and not open_: ok &= st['spd_plus'] <= plus_hi
        if not open_: ok &= st['spd'] <= spd_hi
        if spd0_lo > 0: ok &= st['spd0'] >= spd0_lo
        if spd0_hi < 10_000 and not open_: ok &= st['spd0'] <= spd0_hi
        if goal == 'speed':
            sc = st['spd'] * 1e7 + ehp(st) / 10 * (1 + fight_w_) ** st['fight']
        elif goal == 'damage':
            sc = damage(st, dsk, tg=stg_, coop=bool(spec.get('coop_main')))
            if both_:
                # the planned skill has to kill and counts double, so it is never given up for the other one; past its kill only
                # the other skill's damage is worth anything
                need_ = both_['hp'] * (1 + DAMAGE_ROLL); alt_ = [unit.skill(both_['skill'])]
                if getattr(fn, 'partial', False): sc = 2 * sc + damage(st, alt_, tg=stg_) * (1 + own_brand_p(st, alt_[0]))   # a Brand that lands is worth up to a whole kill
                else: sc = 2 * kill_value(st, dsk, need_, sc) + own_brand_value(st, alt_[0], need_, damage(st, alt_, tg=stg_))
            if sole_ and dsk and not getattr(fn, 'partial', False):
                # the only monster on its planned kill: once a full-crit hit kills even on a low roll, the chance that it does
                # counts, not extra average damage (it gave up Julie's CRIT Rate for CRIT DMG she did not need)
                sc = kill_value(st, dsk, sole_ * (1 + DAMAGE_ROLL), sc)
            if cap is not None: sc = np.minimum(sc, cap) + 0.01 * np.maximum(0, sc - cap)
            for sk_, w_, tg_, co_ in extras: sc = sc + w_ * damage(st, [sk_], tg=tg_, coop=co_)
        elif goal == 'bruiser':
            if tilt_ and dsk: sc = (np.maximum(damage(st, dsk, tg=stg_), 1) / 1e3) ** tilt_[0] * (ehp(st) / 1e3) ** tilt_[1]
            else: sc = damage(st, dsk, tg=stg_) * ehp(st) / 1e6 if dsk else ehp(st)
        else:
            sc = ehp(st)
        if goal in ('tank', 'bruiser') and (art_dmg or first_):
            # Artifact-damage unit (Zan 2026-12-16: Ramael and Judiah, Ganymede, Karuel, Lanoah; built tanky, artifacts
            # picked for additional damage per hit) and "damage_first" (Zan 2027-01-02: Tarnisha). Score = the damage of its
            # skills x bulk, tilted toward damage for "damage_first". Every hit carries the additional damage (never reduced
            # by DEF), so multi-hit skills gain the most. A monster with no damaging skill in the data keeps the plain sum of
            # the lines. The weighting is this tool's own choice, not a rule from Zan.
            ta_, tb_ = tilt_ or (1.0, 1.0)
            sc = (skill_damage(st, V, counts, nint) / 1e3) ** ta_ * (ehp(st) / 1e3) ** tb_
        if aim_ == 'damage': sc = (skill_damage(st, V, counts, nint) / 1e3) ** DAMAGE_FIRST_TILT[0] * (ehp(st) / 1e3) ** DAMAGE_FIRST_TILT[1]
        elif aim_ == 'bulk': sc = ehp(st)
        elif aim_ == 'accuracy' and acc_slots_: sc = sc * land(st)
        if fight_w_ and goal != 'speed':   # what its Fight sets add to the teammates; never at the cost of its own planned kill
            fm_ = (1 + fight_w_) ** st['fight']
            sc = sc * (np.where(sc > sole_ * (1 + DAMAGE_ROLL), fm_, 1.0) if sole_ and dsk and not getattr(fn, 'partial', False) else fm_)
        if getattr(unit, 'full_hp', None) and not open_:
            # must be back at full HP when it uses its full-HP skill again: a build that isn't loses clearly to any that is
            sh_ = full_hp_walk(st['hp'], reflect_steps(unit.full_hp, damage, st, ctx.target), unit.full_hp['shield'] + SHIELD_SET * m['hp'] * two_shield(counts, nint), unit.full_hp['heal'])
            sc = sc * np.where(sh_ > 1e-9, np.clip(0.6 - 2 * sh_, 0.05, 1), 1.0)
        if soft_:   # build style soft targets: lose score in proportion to each shortfall
            mult = 1.0
            for k_, (sk_, v_, *w1_) in soft_.items():
                x_ = st[sk_] + (acc_line if k_ == 'ACC' else 0)
                mult = mult * np.clip(1 - (w1_[0] if w1_ else soft_w_) * np.maximum(0, 1 - x_ / v_), 0.05, 1)
            sc = sc * mult
        return sc, ok
    fn.dims = {'speed': [HP, HPP, DEF, DEFP, SPD], 'damage': [ATK, ATKP, SPD, CR, CD, HP, HPP, DEF, DEFP],
               'bruiser': [HP, HPP, ATK, ATKP, DEF, DEFP, SPD, CR, CD], 'tank': [HP, HPP, DEF, DEFP, SPD]}[goal]
    if goal == 'damage':
        scal = set()
        for s in dsk + [e[0] for e in extras] + ([unit.skill(both_['skill'])] if both_ else []): scal |= set(re.findall(r'\{([^}]+)\}', s['mult']))
        d = [ATK, ATKP, CR, CD, SPD]
        if 'MAX HP' in scal: d += [HP, HPP]
        if 'DEF' in scal: d += [DEF, DEFP]
        fn.dims = d
    if goal in ('damage', 'bruiser'):   # crit stats count only where they do something
        scored = dsk + [e[0] for e in extras] + ([unit.skill(both_['skill'])] if both_ else [])
        drop = set()
        if scored and not unit.needs_cr(scored): drop.add(CR)
        if unit.crit == 'never' or (scored and not unit.uses_cd(scored)): drop |= {CR, CD}
        fn.dims = [d for d in fn.dims if d not in drop]
    fn.damage = damage; fn.hit_probs = hit_probs; fn.bomb = bomb
    fn.dims_goal = list(fn.dims)
    for k_ in soft_:
        fn.dims = fn.dims + {'CR': [CR], 'CD': [CD], 'RES': [IDX[STID['RES']]], 'ACC': [IDX[STID['ACC']]], 'HP+': [HP, HPP], 'SPD+': [SPD], 'HP': [HP, HPP],
                              'DEF': [DEF, DEFP], 'DEF+': [DEF, DEFP], 'ATK': [ATK, ATKP], 'ATK+': [ATK, ATKP], 'SPD': [SPD]}[k_]
    if getattr(unit, 'full_hp', None): fn.dims = fn.dims + [HP, HPP]
    if both_ and unit.skill(both_['skill']).get('c2u') in PER_HIT_BRAND: fn.dims = fn.dims + [ACC]   # its Brand has to land
    fn.dims = list(dict.fromkeys(fn.dims))
    fn.soft = soft_
    if floors:
        for k in floors:
            k = k.upper()
            if k in ('ACC', 'RES'): fn.dims = fn.dims + [IDX[STID[k]]]
            if k in ('DEF', 'DEF+'): fn.dims = fn.dims + [DEF, DEFP]
            if k in ('HP', 'HP+'): fn.dims = fn.dims + [HP, HPP]
            if k in ('ATK', 'ATK+'): fn.dims = fn.dims + [ATK, ATKP]
        # floor progress of a partial build (0..1 per floor, summed): the beam keeps the states closest to a hard
        # floor next to the best-scoring ones, so a floor the goal does not reward (Icaru DEF+ on a damage goal)
        # is not pruned away before the last slot
        FK = {'DEF+': 'df_plus', 'HP+': 'hp_plus', 'ATK+': 'atk_plus', 'HP': 'hp', 'DEF': 'df', 'ATK': 'atk',
              'CR': 'cr', 'CD': 'cd', 'RES': 'res', 'SPD': 'spd'}
        base_dims = set(fn.dims_goal)
        SD = {'DEF+': DEFP, 'DEF': DEFP, 'HP+': HPP, 'HP': HPP, 'ATK+': ATKP, 'ATK': ATKP}
        prog_keys = {k.upper() for k, v in floors.items() if v > 0 and k.upper() in SD and SD[k.upper()] not in base_dims}
        # 2026-12-11: when such a floor exists, the other floors (CR, ACC, RES, ...) count toward progress too, so a build
        # that must meet DEF+ and CR together is not pruned for chasing one of them (Icaru DEF+ 2,381 with CR 85 found nothing)
        if prog_keys: prog_keys |= {k.upper() for k, v in floors.items() if v > 0 and (k.upper() in FK or k.upper() == 'ACC') and k.upper() != 'SPD'}
        def floor_prog(V, counts, nint):
            st, _ = stats(V, counts, nint)
            p = np.zeros(len(V))
            for k, v in floors.items():
                k = k.upper()
                if k not in prog_keys: continue
                x = st['acc'] + acc_line if k == 'ACC' else st[FK[k]]
                p = p + np.minimum(x / v, 1.0)
            return p
        if prog_keys: fn.floor_prog = floor_prog   # only floors on stats the goal does not already chase
    # progress toward EVERY limit, the speed minimum included. beam() uses it for a second search when the first finds no
    # build: a partial build is judged with the best rune of each later slot for every stat at once, so with two tight
    # limits (e.g. CR 100 and +145 speed) all kept states can look possible and none survive the last slot.
    all_keys = [(k.upper(), v) for k, v in floors.items() if v > 0 and k.upper() != 'SPD']
    if all_keys or spd_lo > 0 or plus_lo > 0:
        AK = {'DEF+': 'df_plus', 'HP+': 'hp_plus', 'ATK+': 'atk_plus', 'HP': 'hp', 'DEF': 'df', 'ATK': 'atk', 'CR': 'cr', 'CD': 'cd', 'RES': 'res'}
        need_spd = max(spd_lo, float((spec.get('floors') or {}).get('SPD') or 0))
        def limit_prog(V, counts, nint):
            st, _ = stats(V, counts, nint)
            p = np.zeros(len(V))
            for k, v in all_keys: p = p + np.minimum((st['acc'] + acc_line if k == 'ACC' else st[AK[k]]) / v, 1.0)
            if plus_lo > 0: p = p + np.minimum(st['spd_plus'] / plus_lo, 1.0)
            if need_spd > 0: p = p + np.minimum(st['spd'] / need_spd, 1.0)
            return p
        fn.limit_prog = limit_prog
    fn.stats = stats
    fn.skills = dsk
    fn.damage = damage
    fn.ignores_def = ignores_def
    fn.def_rule = def_rule
    def hi_ok(V, counts, nint):
        st, _ = stats(V, counts, nint)
        return (st['spd'] <= spd_hi) & (st['spd0'] <= spd0_hi)
    fn.hi_ok = hi_ok
    fn.spd_hi = spd_hi if spd_hi < 10_000 else spd0_hi   # only read as "is there a speed cap"
    # the stats (as in DEEP_KEYS) that a hard minimum reads
    fn.need = {{'HP': 0, 'DEF': 1, 'ATK': 2, 'SPD': 3, 'CR': 4, 'CD': 5, 'RES': 6, 'ACC': 7}[str(k).upper().rstrip('+')] for k, v in floors.items() if v > 0}
    if spd_lo > m['spd'] or plus_lo > 0 or spd0_lo > m['spd']: fn.need.add(3)
    fn.caps = (spd_hi, spd0_hi)
    fn.def_w = def_w
    return fn

def style_report(u):
    """What a build style asked of a finished build: {label, strength, targets: [{key, want, have, met}], dropped: [keys]}."""
    st = u.result['stats']; f_, L_ = art_flat(u.result['arts'])
    acc_line = L_.get({1: 407, 2: 408, 3: 409}.get(u.spec.get('acc_skill'), 0), 0)
    want = dict(u.soft) if u.style_strength != 'must' else {k: v for k, v in (u.spec.get('floors') or {}).items() if k.upper() in STYLE_KEYS and v}
    rows, dropped = [], []
    for k, v in want.items():
        K = k.upper()
        if K in ('CR', 'CD') and u.style_strength != 'must':
            crit_ok = u.dmg_skills and u.needs_cr(u.dmg_skills) if K == 'CR' else u.dmg_skills and u.crit != 'never' and u.uses_cd(u.dmg_skills)
            if not crit_ok: dropped.append(K); continue
        have = float(np.ravel(st[STYLE_KEYS[K]])[0]) + (acc_line if K == 'ACC' else 0)
        rows.append(dict(key=K, want=float(v), have=round(have, 1), met=have >= float(v) - 1e-9))
    return dict(style=u.style, label=STYLES[u.style]['label'], strength=u.style_strength, targets=rows, dropped=dropped)

def style_note(u, rep):
    fmt = lambda k, x: f"+{x:,.0f}" if k.endswith('+') else f"{x:,.0f}"
    parts = [f"{r['key']} {fmt(r['key'], r['have'])} of {fmt(r['key'], r['want'])}" + ('' if r['met'] else ' (short)') for r in rep['targets']]
    txt = f"{u.name}: build style \"{rep['label']}\" ({rep['strength']})" + (': ' + ', '.join(parts) if parts else '')
    if rep['dropped']: txt += f". {' and '.join(rep['dropped'])} target{'s' if len(rep['dropped']) > 1 else ''} dropped: this monster's damage can't crit or doesn't use it"
    return txt + '.'

# ---------------------------------------------------------------- search
def pareto(rs, dims, both=()):
    """Non-dominated runes on dims (higher is better). Dims in both count in both directions, so runes that differ
    there never dominate each other (SPD under a speed cap: a slower rune can be the one that fits)."""
    if len(rs) <= 1: return rs
    X = np.array([[r['v'][d] for d in dims] + [-r['v'][d] for d in both] for r in rs])
    keep = []
    for i in range(len(rs)):
        better = (X >= X[i]).all(1) & (X > X[i]).any(1)
        same = (X == X[i]).all(1); same[i:] = False
        if not better.any() and not same.any(): keep.append(rs[i])
    return keep

def tracked_sets(spec, goal):
    t = {'speed': {3}, 'damage': {3, 5, 8, 4, 19}, 'bruiser': {3, 5, 8, 4, 19, 1, 2}, 'tank': {3, 1, 2, 20, 21}}[goal]
    t = set(t)
    for s in spec.get('four_sets', []) + spec.get('two_sets', []) + list(spec.get('min_sets') or {}): t.add(SETID[s.lower()])
    fl = {k.upper() for k in (spec.get('floors') or {})} | ({'DEF'} if spec.get('sonia_proof') else set())
    if 'ACC' in fl: t |= {6, 22}
    if 'RES' in fl: t |= {7, 23}
    if 'CR' in fl: t |= {4}
    if fl & {'DEF', 'DEF+'}: t |= {2}
    if fl & {'HP', 'HP+'}: t |= {1}
    stl = STYLES.get(str(spec.get('style') or '').lower())
    if stl:   # sets a build style makes sure the search tries, and the sets that feed its soft targets
        t |= {SETID[x.lower()] for x in stl['sets']}
        tg = set(stl['targets']) | {k.upper() for k in (spec.get('style_targets') or {})}
        if 'ACC' in tg: t |= {6, 22}
        if 'RES' in tg: t |= {7, 23}
        if 'CR' in tg: t |= {4}
        if 'HP+' in tg: t |= {1}
    if spec.get('four_sets'): t -= {x for x in (5, 8) if SETS[x] not in spec['four_sets']}
    return sorted(t)

def score_many(combos, fn, tracked):
    V = np.array([sum(r['v'] for r in c) for c in combos])
    S = np.array([[r['set'] for r in c] for c in combos])
    return score_arrays(V, S, fn, tracked)

def score_arrays(V, S, fn, tracked):
    """Scores builds given as arrays: V = summed rune stats per build (n x 11), S = the six set ids per build (n x 6)."""
    counts = {st: (S == st).sum(1) for st in set(tracked) | (set(SETS) - {INTANG, 99})}
    nint = (S == INTANG).sum(1)
    sc, ok = fn(V, counts, nint, S)
    return np.where(ok & (nint <= 1), sc, -1e18)

WIDE_UNITS = 2
SEARCH_QUICK, SEARCH_WIDE = (150, 20, 5000), 3   # beam() sizes for a first pass with planned kills, and the factor for kills that miss
def search_width(team):
    """beam()'s width, cap and max_states for this run: its defaults, or for the team's "_search" the quick or the wide ones
    (see widen_pass)."""
    k = team.get('_search'); base = beam.__defaults__
    return tuple(min(a, b) for a, b in zip(base, SEARCH_QUICK)) if k == 'quick' else tuple(n * SEARCH_WIDE for n in base) if k == 'wide' else base

def beam(pool, fn, tracked, slot_ok, width=600, cap=80, max_states=20000, *, alts=None):
    dims = sorted(set(fn.dims))
    groups = [{s} for s in tracked] + [{INTANG}]
    allc = set(tracked) | {INTANG}
    C = []
    for s in range(1, 7):
        rs = [r for r in pool if r['slot'] == s and slot_ok(r)]
        out = []
        for gset in groups + [None]:
            sub = [r for r in rs if (r['set'] in gset if gset else r['set'] not in allc)]
            p = pareto(sub, dims, both=(SPD,) if fn.spd_hi < 10_000 else ())
            if len(p) > cap:  # keep the best by a simple sum of normalised dims
                key_ = lambda r: sum(r['v'][d] / (100 if d in (HP, ATK, DEF) else 1) for d in dims if not (d == SPD and fn.spd_hi < 10_000))
                if fn.spd_hi < 10_000:   # under a speed cap: half by value without SPD, half the slowest by that value
                    a_ = sorted(p, key=key_, reverse=True)[:cap // 2]
                    b_ = sorted(p, key=lambda r: (r['v'][SPD], -key_(r)))[:cap // 2]
                    p = list({id(r): r for r in a_ + b_}.values())
                else:
                    p = sorted(p, key=key_, reverse=True)[:cap]
            out += p
        if not out: return -1e18, None
        C.append(out)
    Cv = [np.array([r['v'] for r in c]) for c in C]
    Cs = [np.array([r['set'] for r in c]) for c in C]
    allsets = sorted(set(tracked) | {3, 5, 8, 10, 11, 13, 1, 2, 4, 6, 7, 19, 20, 21, 22, 23, INTANG})
    Rmax = [np.zeros(11) for _ in range(7)]
    for s in range(5, -1, -1): Rmax[s] = Rmax[s + 1] + np.maximum(Cv[s].max(0), 0)
    # set counts are carried along per state (one column per set) instead of being recounted at every slot
    sets_arr = np.array(allsets); icol = allsets.index(INTANG)
    OH = [(cs[:, None] == sets_arr[None, :]).astype(np.int16) for cs in Cs]
    capped = fn.spd_hi < 10_000
    fp = getattr(fn, 'floor_prog', None) is not None
    V = np.zeros((1, 11)); S = np.zeros((1, len(allsets)), np.int16); I = np.zeros((1, 0), int)
    for s in range(6):
        rem = 5 - s
        keepV, keepS, keepI, keepSc, keepK, keepP = [], [], [], [], [], []
        mm = len(C[s]); step = max(1, 400000 // mm)
        for c0 in range(0, len(V), step):
            Vc, Sc_, Ic = V[c0:c0 + step], S[c0:c0 + step], I[c0:c0 + step]
            n = len(Vc)
            V2 = (Vc[:, None, :] + Cv[s][None, :, :]).reshape(-1, 11)
            S2 = (Sc_[:, None, :] + OH[s][None, :, :]).reshape(-1, len(allsets))
            I2 = np.concatenate([np.repeat(Ic, mm, 0), np.tile(np.arange(mm), n)[:, None]], 1)
            okint = S2[:, icol] <= 1
            V2, S2, I2 = V2[okint], S2[okint], I2[okint]
            cnt = {st: S2[:, k].astype(np.int64) for k, st in enumerate(allsets)}
            if rem == 0:
                sc, ok = fn(V2, cnt, cnt[INTANG], S2)
                key = np.zeros(len(V2), np.int64)
            else:
                opt = {st: cnt[st] + rem for st in allsets}; opt[INTANG] = cnt[INTANG]
                fn.partial = True
                try:
                    sc, ok = fn(V2 + Rmax[s + 1], opt, cnt[INTANG], S2)
                finally:
                    fn.partial = False
                if capped: ok = ok & fn.hi_ok(V2, cnt, cnt[INTANG])
                key = np.zeros(len(V2), np.int64)
                for st in list(tracked) + [INTANG]: key = key * 7 + np.minimum(cnt[st], 6)
            sc = np.where(ok, sc, -1e18)
            pr = fn.floor_prog(V2, cnt, cnt[INTANG]) if fp else np.zeros(len(V2))
            sel = _top_both(sc, pr, key, width, fp)
            keepV.append(V2[sel]); keepS.append(S2[sel]); keepI.append(I2[sel]); keepSc.append(sc[sel]); keepK.append(key[sel]); keepP.append(pr[sel])
        V = np.concatenate(keepV); S = np.concatenate(keepS); I = np.concatenate(keepI)
        sc = np.concatenate(keepSc); key = np.concatenate(keepK); pr = np.concatenate(keepP)
        sel = _top_both(sc, pr, key, width, fp)
        if len(sel) > max_states:
            if fp:  # keep the best by score and the best by floor progress
                ok_ = sc[sel] > -1e17
                by_p = sel[np.lexsort((-sc[sel], -np.where(ok_, pr[sel], -1e18)))[:max_states // 3]]
                by_s = sel[np.argsort(-sc[sel])[:max_states]]   # full score beam, progress states on top
                sel = np.unique(np.concatenate([by_s, by_p]))
            else:
                sel = sel[np.argsort(-sc[sel])[:max_states]]
        V, S, I, sc = V[sel], S[sel], I[sel], sc[sel]
        if len(V) == 0: return -1e18, None
        if rem == 0:
            j = int(np.argmax(sc))
            if alts is not None:
                # other options (Zan 2026-12-21): the finalists the search already holds, picked for variety rather than
                # by score alone: the most of each stat among the builds within 15% of the winner, then the next best
                # builds that differ from every pick by at least two runes.
                del alts[:]; best_ = float(sc[j]); ok_ = np.flatnonzero(sc >= (best_ * 0.85 if best_ > 0 else best_ * 1.15) - 1e-9)
                ok_ = ok_[np.argsort(-sc[ok_])][:4000]; picks = [j]
                far = lambda a_: all((I[a_] != I[b_]).sum() >= 2 for b_ in picks)
                for d_, lab_ in ((SPD, 'Most speed'), (HPP, 'Most HP'), (DEFP, 'Most DEF'), (ATKP, 'Most ATK'), (CR, 'Most crit rate'), (CD, 'Most crit damage'), (RES, 'Most resistance'), (ACC, 'Most accuracy')):
                    if not len(ok_): break
                    col_ = V[ok_, d_] + (V[ok_, d_ - 1] / 100 if d_ in (HPP, DEFP, ATKP) else 0)
                    a_ = int(ok_[np.lexsort((-sc[ok_], -col_))[0]])
                    if col_.max() > V[j, d_] + (V[j, d_ - 1] / 100 if d_ in (HPP, DEFP, ATKP) else 0) and far(a_): picks.append(a_); alts.append((lab_, [C[k][I[a_, k]] for k in range(6)]))
                n_ = 0
                for a_ in ok_:
                    if len(alts) >= 9: break
                    a_ = int(a_)
                    if far(a_): n_ += 1; picks.append(a_); alts.append((f'Next best {n_}', [C[k][I[a_, k]] for k in range(6)]))
            return float(sc[j]), [C[k][I[j, k]] for k in range(6)]

def _top_both(sc, pr, key, width, fp):
    a = _top_per_bucket(sc, key, width)
    if not fp: return a
    # second half of the beam: best floor progress (ties broken by score), feasible states only
    b = _top_per_bucket(np.where(sc > -1e17, pr + 1e-12 * np.tanh(sc / 1e6), -1e18), key, max(1, width // 2))
    return np.unique(np.concatenate([a, b]))

def _top_per_bucket(sc, key, width):
    order = np.lexsort((-sc, key)); ks = key[order]
    if len(ks) == 0: return order
    first = np.r_[0, np.flatnonzero(np.diff(ks)) + 1]
    rank = np.arange(len(ks)) - np.repeat(first, np.diff(np.r_[first, len(ks)]))
    return order[(rank < width) & (sc[order] > -1e17)]

def refine(rs, pool, fn, tracked, slot_ok, k=40):
    rs = sorted(rs, key=lambda r: r['slot'])
    dims = sorted(set(fn.dims))
    bys = {}
    for s in range(1, 7):
        c = [r for r in pool if r['slot'] == s and slot_ok(r)]
        top = sorted(c, key=lambda r: sum(r['v'][d] / (100 if d in (HP, ATK, DEF) else 1) for d in dims), reverse=True)[:k]
        sp = sorted(c, key=lambda r: r['v'][SPD], reverse=True)[:k // 2]
        bys[s] = list({r['id']: r for r in top + sp}.values())
    cur = score_many([rs], fn, tracked)[0]
    for _ in range(20):
        improved = False
        for i in range(6):
            for j in range(i, 6):
                # every swap of slot i (and slot j) in one array: rune stats are whole numbers, so the sums are exact
                A = bys[i + 1] + [rs[i]]; B = (bys[j + 1] + [rs[j]]) if j != i else [None]
                nb = len(B); base = sum(r['v'] for r in rs) - rs[i]['v'] - (rs[j]['v'] if j != i else 0)
                Va = np.array([a['v'] for a in A])
                S = np.tile(np.array([r['set'] for r in rs]), (len(A) * nb, 1))
                S[:, i] = np.repeat([a['set'] for a in A], nb)
                if j != i:
                    V = (base[None, None, :] + Va[:, None, :] + np.array([b['v'] for b in B])[None, :, :]).reshape(-1, Va.shape[1])
                    S[:, j] = np.tile([b['set'] for b in B], len(A))
                else:
                    V = base[None, :] + Va
                sc = score_arrays(V, S, fn, tracked); mi = int(np.argmax(sc))
                if sc[mi] > cur + 1e-9:
                    new = list(rs); new[i] = A[mi // nb]
                    if j != i: new[j] = B[mi % nb]
                    cur, rs, improved = sc[mi], new, True
        if not improved: break
    return cur, rs

# ---------------------------------------------------------------- deep search ("search": "deep")
# The normal search is a beam: fast, but it can drop the best build on the way. The deep search starts from its result and
# looks for anything better in a way that can also say "nothing else is". For one monster with its artifacts and relic fixed:
#   * A build is a point x: its HP, ATK, DEF, SPD, CR, CD, RES and ACC from runes and completed sets. The score never drops
#     when a stat goes up, so the builds that reach a wanted score T are the points above a surface.
#   * For any weights w, that surface has a smallest weighted sum (level_min, worked out with boxes, so it is a sure lower
#     bound). A build whose weighted sum stays under it can't reach T, whatever its runes are.
#   * tune() looks for the weights that come closest to ruling out every build at once, and enum() walks through the runes slot
#     by slot, keeping only the partial builds that no set of weights rules out. Those few are scored exactly.
# When the walk finishes, every build has been ruled out or scored, so the best one left is the best there is.
DEEP_SETS = [s for s in SETS if s not in (99, INTANG)] + [INTANG]
DEEP_KEYS = ('hp', 'df', 'atk', 'spd', 'cr', 'cd', 'res', 'acc')
_SET_STATES = []

def set_states():
    """Every way six runes can be spread over the sets, slot by slot: (set counts per level, next state per state and set; -1 = a
    second Intangible rune). Made once, used for every monster."""
    if not _SET_STATES:
        n = len(DEEP_SETS); key_ = np.random.default_rng(1).integers(1, 2 ** 58, n)
        lev = [np.zeros((1, n), np.int8)]; nxt = []
        for _ in range(6):
            # the key of a state is the sum of its runes' set keys, so the (large) table of counts is only made for the new states
            K = (lev[-1].astype(np.int64) @ key_)[:, None] + key_; K[lev[-1][:, -1] > 0, -1] = -1; good = K >= 0
            _, first, inv = np.unique(K.ravel(), return_index=True, return_inverse=True); par, z = np.divmod(first, n)
            A = lev[-1][par]; A[np.arange(len(A)), z] += 1
            off = int(not good.all())   # the smallest key, -1, is the "not allowed" group
            lev.append(A[off:]); nxt.append((inv - off).reshape(-1, n).astype(np.int32))
        _SET_STATES.extend((lev, nxt))
    return _SET_STATES

def rune_points(unit, V):
    """Rune stat rows (n x 11) as points: % and flat HP / DEF / ATK taken together at the monster's base stats."""
    m = unit.m
    return np.stack([V[:, HP] + m['hp'] * V[:, HPP] / 100, V[:, DEF] + m['def_'] * V[:, DEFP] / 100, V[:, ATK] + m['atk'] * V[:, ATKP] / 100,
                     V[:, SPD], V[:, CR], V[:, CD], V[:, RES], V[:, ACC]], 1).astype(float)

class ExactRunes:
    """One monster's runes, ready for the exact search. fn = its score with the artifacts and relic in question, bare = the same
    without the relic (only read for what each set adds)."""
    def __init__(self, unit, fn, bare, pool, slot_ok):
        self.unit, self.fn = unit, fn; m = unit.m
        lev, self.next = set_states(); C = lev[6]
        counts = {s: C[:, i].astype(np.int64) for i, s in enumerate(DEEP_SETS)}; zero = {s: np.zeros(1, np.int64) for s in DEEP_SETS}
        st0 = bare.stats(np.zeros((1, 11)), zero, zero[INTANG])[0]; st, self.set_ok = bare.stats(np.zeros((len(C), 11)), counts, counts[INTANG])
        sets = np.stack([st[k] - st0[k][0] for k in DEEP_KEYS], 1)
        # a Fight set can also multiply the score (what it gives the teammates): then each number of Fight sets has its own surface,
        # and the function adds the sets' ATK itself
        self.fights = np.round(st['fight']).astype(int) if getattr(unit, 'fight_w', 0) else np.zeros(len(C), int)
        sets[:, 2] -= 0.08 * m['atk'] * self.fights
        self.set_gain = sets; self.st0 = {k: float(st0[k][0]) for k in ('spd', 'spd0')}
        self.skipped = any(r['set'] not in DEEP_SETS for r in pool if slot_ok(r))   # a set this tool doesn't know: nothing can be proven
        self.runes = [[r for r in pool if r['slot'] == k + 1 and slot_ok(r) and r['set'] in DEEP_SETS] for k in range(6)]
        self.empty = any(not c for c in self.runes)
        if self.empty: return
        self.V = [np.array([r['v'] for r in c]) for c in self.runes]; self.S = [np.array([r['set'] for r in c]) for c in self.runes]
        self.P8 = [rune_points(unit, v) for v in self.V]
        self.aim(fn)

    def aim(self, fn):
        """Points the search at another score of the same monster (other artifacts or another relic)."""
        was = getattr(self, 'dims', None); self.fn = fn; X, sets = self.P8, self.set_gain
        hi, hi0 = fn.caps; self.capped = min(hi, hi0) < 10_000
        self.spd_room = min(hi, hi0 + 1 + self.st0['spd'] - self.st0['spd0'] if hi0 < 10_000 else hi) - self.st0['spd']; self.set_spd = sets[:, 3]
        top = sum(x.max(0) for x in X) + sets.max(0)
        # which stats this score reads, and does it ever drop when one goes up? (an enemy passive that kicks in at 50% HP can do that;
        # the search still works then, but it proves nothing)
        rng = np.random.default_rng(5); P = sum(x[rng.integers(0, len(x), 300)] for x in X)
        P = np.concatenate([P, top * rng.random((300, 8))]); s0, o0 = self._score(P, 0); self.steady = not self.skipped; dims = [d for d in range(8) if d in fn.need]
        for d in range(8):
            for f in (1.0, 0.3, 0.03):
                Q = P.copy(); Q[:, d] += f * (top[d] - Q[:, d]).clip(0); s1, o1 = self._score(Q, 0)
                if (np.abs(s1 - s0) > 1e-9 * np.abs(s0)).any() or (o1 != o0).any(): dims.append(d)
                if (s1 < s0 - 1e-9 * np.abs(s0)).any() or (o0 & ~o1).any(): self.steady = False
        self.dims = sorted(set(dims)) or [0]; self.whole = np.array([d >= 3 for d in self.dims])
        if was != self.dims: self.w = None   # the weights of the last score are a good start for the next
        self.top = top[self.dims]; self.sets = sets[:, self.dims]
        self.pools = []   # per slot and set: the runes no other rune of that slot and set beats or ties on every stat
        for x, sid in zip(X, self.S):
            # more is not better under a speed cap, nor for a monster that must win back its own reflect damage ("full_hp", which
            # fn.bound leaves out): there only equal runes are dropped
            y = np.concatenate([x, -x], 1) if getattr(self.unit, 'full_hp', None) else np.concatenate([x[:, self.dims], -x[:, 3:4]], 1) if self.capped else x[:, self.dims]; row = []
            for s in DEEP_SETS:
                ii = np.flatnonzero(sid == s)
                if len(ii) > 1:
                    ge = (y[ii][:, None] >= y[ii][None]).all(2); eq = ge & ge.T
                    ii = ii[~((ge & ~eq).any(0) | np.triu(eq, 1).any(0))]
                row.append(ii)
            self.pools.append(row)
        self.order = list(np.argsort([sum(map(len, r)) for r in self.pools]))   # short slots first
        self.X = [x[:, self.dims] for x in X]; self.rspd = [x[:, 3] for x in X]; self.evals = 0
        self.kinds = sorted(set(self.fights[self.set_ok])); self.empty = not self.kinds

    def _score(self, P, fights):
        V = np.zeros((len(P), 11)); V[:, [HP, DEF, ATK, SPD, CR, CD, RES, ACC]] = P
        zero = np.zeros(len(P), np.int64); counts = dict.fromkeys(DEEP_SETS, zero)
        if fights: counts[19] = zero + 2 * fights
        self.fn.bound = True
        try: return self.fn(V, counts, zero, None)
        finally: self.fn.bound = False

    def reach(self, x, T_, fights):
        """Which points (in the stats that matter) score at least T_."""
        self.evals += len(x); P = np.zeros((len(x), 8)); P[:, self.dims] = x; sc, ok = self._score(P, fights)
        return ok & (sc >= T_)

    def point(self, rs):
        """(point, completed Fight sets) of a whole build."""
        by = {r['slot'] - 1: r for r in rs}; st = 0; x = np.zeros(len(self.dims))
        for k, o in enumerate(self.order): st = self.next[k][st, DEEP_SETS.index(by[o]['set'])]; x = x + rune_points(self.unit, by[o]['v'][None])[0][self.dims]
        return x + self.sets[st], int(self.fights[st])

    def slope(self, x, fights):
        """How much each stat moves the score at x, in shares of the score per point: the first guess for the weights."""
        h = np.maximum(1, 0.03 * self.top); P = np.zeros((2 * len(x) + 1, 8)); Q = np.tile(x, (2 * len(x) + 1, 1))
        for j in range(len(x)): Q[j, j] += h[j]; Q[len(x) + j, j] = max(0, x[j] - h[j])
        P[:, self.dims] = Q; sc, ok = self._score(P, fights); g = sc[-1]; n = len(x)
        down = np.where(ok[n:2 * n], sc[n:2 * n], g); w = np.maximum(0, (sc[:n] - down) / max(1e-9, abs(g)) / h / 2)
        return np.where(w > 0, w, 0.02 / np.maximum(self.top, 1))

    def local_min(self, w, T_, fights, start, rounds, seed, end=np.inf):
        """A point that reaches T_ with a small w.x: random steps around the best point so far. (w.x, point) or (inf, None)."""
        rng = np.random.default_rng(seed); d = len(w); top, whole = self.top, self.whole
        if not self.reach(top[None], T_, fights)[0]: return np.inf, None
        grid = np.linspace(0, 1, 17)
        def first(X, way, lo, hi):
            """The smallest step (within 1/256 of the range) along way at which each point reaches T_; hi is known to."""
            for _ in range(2):
                t = lo[:, None] + (hi - lo)[:, None] * grid[:-1]; Q = X[:, None, :] + np.broadcast_to(way, X.shape)[:, None, :] * t[:, :, None]
                good = np.concatenate([self.reach(Q.reshape(-1, d), T_, fights).reshape(t.shape), np.ones((len(X), 1), bool)], 1)
                i = np.argmax(good, 1); step = (hi - lo) / 16; top_ = lo + step * i; lo = np.where(i > 0, top_ - step, lo); hi = np.where(i > 0, top_, lo)
            return hi
        X = np.atleast_2d(start); best, bv, size = None, np.inf, 0.15
        for it in range(rounds):
            if best is not None and time.time() > end: break
            if best is not None: X = best + rng.normal(size=(100, d)) * size * top * (rng.random((100, d)) < 0.6); size *= 0.75
            X = np.clip(X, 0, top); X[:, whole] = np.floor(X[:, whole])
            way = (top - X) * (rng.random(X.shape) if it else 1); way = np.where(self.reach(X + way, T_, fights)[:, None], way, top - X)
            Q = X + way * first(X, way, np.zeros(len(X)), np.ones(len(X)))[:, None]   # up to the surface ...
            Q[:, whole] = np.ceil(Q[:, whole] - 1e-9); Q = Q[self.reach(Q, T_, fights)]
            if not len(Q): continue
            Q = Q[np.argsort(Q @ w)[:12]]
            for j in rng.permutation(d):   # ... then each stat down as far as it goes
                only = np.zeros(d); only[j] = 1; R = Q.copy(); R[:, j] = 0; low = first(R, only, np.zeros(len(Q)), Q[:, j].copy())
                Q[:, j] = np.minimum(Q[:, j], np.ceil(low - 1e-9)) if whole[j] else low
            v = Q @ w; i = int(np.argmin(v))
            if v[i] < bv: bv, best = float(v[i]), Q[i].copy()
        return bv, best

    def level_min(self, w, T_, fights, tol, found, evals=30_000_000, end=np.inf, batch=3000):
        """A sure lower bound of w.x over every point that reaches T_, aimed at "tol" under the best point found. Boxes are split and
        shrunk to what the surface can touch (the score only rises, so a box's top corner decides), always the ones with the lowest
        w.x first: they are what holds the bound down, so it keeps rising and can be read off whenever the time is up."""
        d = len(w); whole = self.whole; done = found - tol; wi = np.maximum(w, 1e-12); e0 = self.evals
        if not self.reach(self.top[None], T_, fights)[0]: return np.inf
        L, U, low = np.zeros((1, d)), self.top[None].copy(), np.zeros(1)
        while len(L):
            if self.evals - e0 > evals or time.time() > end: return min(done, float(low.min()))
            if len(L) > batch: q = np.argpartition(low, batch); take, rest = q[:batch], q[batch:]
            else: take, rest = np.arange(len(L)), np.zeros(0, int)
            l, u = L[take], U[take]; L, U, low = L[rest], U[rest], low[rest]
            i = np.arange(len(l)); j = np.argmax(w * (u - l), 1); mid = (l[i, j] + u[i, j]) / 2; mid = np.where(whole[j], np.floor(mid), mid)
            u1 = u.copy(); u1[i, j] = mid; l2 = l.copy(); l2[i, j] = np.where(whole[j], mid + 1, mid); l, u = np.concatenate([l, l2]), np.concatenate([u1, u])
            for _ in range(2):
                v = l @ w; k = (v < done) & (u >= l).all(1); l, u, v = l[k], u[k], v[k]
                if not len(l): break
                u = np.minimum(u, l + (done - v)[:, None] / wi); u[:, whole] = np.floor(u[:, whole] + 1e-9)
                k = (u >= l).all(1); l, u = l[k], u[k]
                if len(l): k = self.reach(u, T_, fights); l, u = l[k], u[k]
                if not len(l): break
                for j in range(d):
                    lo = l[:, j].copy(); hi = u[:, j].copy(); Q = u.copy(); Q[:, j] = lo; hi = np.where(self.reach(Q, T_, fights), lo, hi)
                    for _ in range(5):
                        ix = np.flatnonzero(hi - lo > 1e-9)
                        if not len(ix): break
                        mid = (lo[ix] + hi[ix]) / 2; mid = np.floor(mid) if whole[j] else mid
                        Q = u[ix]; Q[:, j] = mid; good = self.reach(Q, T_, fights)
                        hi[ix[good]] = mid[good]; lo[ix[~good]] = mid[~good] + whole[j]
                    l[:, j] = np.maximum(l[:, j], np.minimum(lo, hi))
            if not len(l): continue
            v = l @ w; k = v < done; point = k & ((w * (u - l)).max(1) < 1e-12)   # a box that is one point: a real minimum under "done"
            if point.any(): done = min(done, float(v[point].min())); k &= ~point & (v < done)
            L, U, low = np.concatenate([L, l[k]]), np.concatenate([U, u[k]]), np.concatenate([low, v[k]])
        return done

    def togo(self, w, m):
        """R[slot][set state] = the most w.x a partial build can still add from that slot on, sets included, minus the surface's minimum."""
        R = [None] * 7; R[6] = np.where(self.set_ok, self.sets @ w - m[self.fights], -1e30)
        M = np.array([[(self.X[o][ii] @ w).max() if len(ii) else -1e30 for ii in self.pools[o]] for o in self.order])
        for k in range(5, -1, -1):
            r = np.full(len(self.next[k]), -1e30)
            for z in np.flatnonzero(M[k] > -1e29):
                t = self.next[k][:, z]; r = np.maximum(r, np.where(t >= 0, R[k + 1][t], -1e30) + M[k, z])
            R[k] = r
        return R, M

    def heaviest(self, w, R, M):
        """The point of the heaviest build for w (one rune per slot, real sets) and its Fight sets."""
        st = 0; x = np.zeros(len(w))
        for k, o in enumerate(self.order):
            t = self.next[k][st]; z = int(np.argmax(np.where(t >= 0, R[k + 1][t], -1e30) + M[k])); A = self.X[o][self.pools[o][z]]
            x = x + A[int(np.argmax(A @ w))]; st = t[z]
        return x + self.sets[st], int(self.fights[st])

    def tune(self, T_, w, x0, end, rounds=18):
        """Weights that leave the least room between the heaviest build and the surface: [(room, w, minimum per Fight count)], best
        first. Room under 0 = no build reaches T_ (once level_min confirms the minimum). [] = not even every best rune at once does."""
        out = []; points = {n: [x0] for n in self.kinds}; step, last = 0.5, None
        for it in range(rounds):
            m = np.full(4, np.inf)
            for n in self.kinds:
                m[n], p = self.local_min(w, T_, n, np.array(points[n][-6:]), 6 if it else 10, it, end)
                if p is not None: points[n].append(p)
            if not np.isfinite(m).any(): return []
            R, M = self.togo(w, m); room = float(R[0][0]); out.append((room, w.copy(), m.copy()))
            if room < 0 or time.time() > end: break
            x, n = self.heaviest(w, R, M); diff = w * (x - points[n][-1])
            if last is not None and room > last: step *= 0.6
            if step < 0.03 or (it > 5 and min(o[0] for o in out[-4:]) > 0.9 * min(o[0] for o in out[:-4])): break   # no longer getting closer
            last = room; w = w * np.exp(-step * diff / max(1e-9, np.abs(diff).max()))
        return sorted(out, key=lambda o: o[0])

    def tighten(self, T_, w, x0, end, again=8):
        """tune() over and over from its own best weights, for as long as that still takes a fifth off the room. Hard cases (a speed
        the build only just reaches) need it: there one go stops far too wide, and then the search drowns in builds. It stops as soon as few enough builds are left."""
        tuned = self.tune(T_, w, x0, end)
        for _ in range(again):
            if not tuned or tuned[0][0] < 0 or time.time() > end or self.enum([(q, m - 0.002) for _, q, m in tuned[:2]], end, 500_000)[0]: break
            more = self.tune(T_, tuned[0][1], x0, end)
            if not more: return more
            was = tuned[0][0]; tuned = sorted(tuned + more, key=lambda o: o[0])
            if more[0][0] > 0.8 * was: break
        return tuned

    def confirm(self, T_, tuned, tol, keep, end, evals):
        """The tuned weights with their minimum made sure: [(w, minimum per Fight count)]."""
        out = []
        for _, w, m in tuned[:keep]:
            m = m.copy()
            for n in self.kinds:
                if np.isfinite(m[n]): m[n] = self.level_min(w, T_, n, tol, m[n], evals, end)
            out.append((w, m))
        return out

    def enum(self, cuts, end, most, step=4000):
        """Scores every build the cuts don't rule out, unless that means going through more than "most" partial builds.
        (finished, best score, its runes)."""
        RM = [self.togo(w, m)[0] for w, m in cuts]; W = np.array([w for w, _ in cuts]); K = len(cuts); best = (-1e18, None)
        slow = None
        if self.capped:   # the least speed each set state still has to add
            lo = [[self.rspd[o][ii].min() if len(ii) else 1e30 for ii in self.pools[o]] for o in self.order]
            slow = [None] * 6 + [np.where(self.set_ok, self.set_spd, 1e30)]
            for k in range(5, -1, -1):
                t = self.next[k]; slow[k] = (np.where(t >= 0, slow[k + 1][t], 1e30) + np.array(lo[k])).min(1)
        rows = []
        for o in self.order:
            row = []
            for ii in self.pools[o]:
                v = self.X[o][ii] @ W.T; q = np.argsort(-v[:, 0]); row.append((ii[q], v[q], self.rspd[o][ii][q]))
            rows.append(row)
        stack = [(0, np.zeros((1, K)), np.zeros(1, int), np.zeros((1, 0), int), np.zeros(1))]
        while stack:
            if time.time() > end or most < 0: return (False,) + best
            k, P, st, I, sp = stack.pop()
            if k == 6:
                V = sum(self.V[o][I[:, q]] for q, o in enumerate(self.order)); S = np.stack([self.S[o][I[:, q]] for q, o in enumerate(self.order)], 1)
                sc = score_arrays(V, S, self.fn, [3]); j = int(np.argmax(sc))
                if sc[j] > best[0]: best = (float(sc[j]), sorted((self.runes[o][I[j, q]] for q, o in enumerate(self.order)), key=lambda r: r['slot']))
                continue
            if len(P) > step:
                stack.extend((k, P[a:a + step], st[a:a + step], I[a:a + step], sp[a:a + step]) for a in range(0, len(P), step)); continue
            new = []
            for z, (ii, v, rs) in enumerate(rows[k]):
                if not len(ii): continue
                t = self.next[k][st, z]; q = np.flatnonzero(t >= 0); t = t[q]
                if not len(q): continue
                room = P[q] + np.stack([R[k + 1][t] for R in RM], 1)
                c = np.searchsorted(-v[:, 0], room[:, 0] + 1e-9, side='right'); n = int(c.sum())   # sorted by the first weights: a prefix fits
                if not n: continue
                most -= n
                a = np.repeat(np.arange(len(q)), c); b = np.arange(n) - np.repeat(np.cumsum(c) - c, c)
                fit = (room[a, 1:] + v[b, 1:] >= -1e-9).all(1)
                if slow: fit &= sp[q][a] + rs[b] + slow[k + 1][t][a] <= self.spd_room + 1e-9
                a, b = a[fit], b[fit]
                if len(a): new.append((P[q][a] + v[b], t[a], np.concatenate([I[q][a], ii[b][:, None]], 1), sp[q][a] + rs[b]))
            if new: stack.append((k + 1,) + tuple(np.concatenate([x[i] for x in new]) for i in range(4)))
        return (True,) + best

    def climb(self, rs, end, floor=-1e18):
        """The best runes as far as the found minima tell: the same search as solve() without making the minima sure, so it takes
        seconds and proves nothing. (score, runes)."""
        inc = max(floor, float(score_many([rs], self.fn, [3])[0])); x0, n0 = self.point(rs); w = self.slope(x0, n0) if self.w is None else self.w
        while time.time() < end:
            T_ = inc + (1e-9 if self.unit.goal == 'speed' else 1e-6) * abs(inc); tuned = self.tighten(T_, w, x0, end)
            if not tuned: break
            w = self.w = tuned[0][1]; done, sc, got = self.enum([(q, m) for _, q, m in tuned[:4]], end, 10_000_000)   # no slack: even 0.003 multiplies the builds to go through
            if got is None or sc <= inc: break
            inc, rs = sc, got; x0 = self.point(rs)[0]
            if done: break   # every build from T_ up was scored
        return inc, rs

    def solve(self, rs, end, steps=(0.0, 0.05, 0.02, 0.01, 0.005, 0.1)):
        """Improves the build rs until time.time() = end. (score, runes, bound): bound = no other runes score more than that share
        higher, 0 = nothing does, None = not worked out (out of time, or the score is not steady)."""
        inc, rs = self.climb(rs, end); bound = None; x0, n0 = self.point(rs); w = self.slope(x0, n0) if self.w is None else self.w
        if not self.steady: return inc, rs, None
        todo = list(steps); failed = -1.0
        while todo:
            eps = todo.pop(0)
            if eps <= failed or (bound is not None and eps >= bound): continue
            cut = time.time() + (end - time.time()) * 0.6   # a step that gets nowhere leaves time for an easier one
            while True:
                if time.time() > end: return inc, rs, bound
                if time.time() > cut: failed = eps; break
                T_ = inc + (eps + (1e-9 if self.unit.goal == 'speed' else 1e-6)) * abs(inc)   # speed counts in 10 millions, bulk in thousands
                tuned = self.tighten(T_, w, x0, cut)
                if not tuned: done, sc, got = time.time() <= cut, -1e18, None
                else:
                    w = self.w = tuned[0][1]
                    # how sure a minimum has to be goes by the room: more slack than that only lets in builds that can't win
                    fine = min(0.02, max(0.001, 0.9 * abs(tuned[0][0])))
                    for tol, evals, most, keep in ((0.04, 300_000, 1_000_000, 2), (fine, 6_000_000, 3_000_000, 2), (fine / 4, 30_000_000, 30_000_000, 2), (fine / 12, 100_000_000, 100_000_000, 3)):
                        done, sc, got = self.enum(self.confirm(T_, tuned, tol, keep, cut, evals), cut, most)
                        if done or sc > inc or time.time() > cut: break
                if got is not None and sc > inc:
                    inc, rs = sc, got; x0 = self.point(rs)[0]
                    if done and sc >= T_: return inc, rs, 0.0   # every build from T_ up was scored
                    if not done: continue
                if done: bound = eps
                else: failed = eps
                break
        return inc, rs, bound

def deep_gear(unit, factory, pool, slot_ok, sides, relics, repick, start, end):
    """The deep search for one monster. start = (score, runes, artifacts, relic). First the best runes for its artifacts and relic,
    then the best artifacts and relic for those runes, until neither changes. Then the next best artifact pairs and relics are tried
    with runes of their own, because a pair that looks worse on these runes can win with others. The time left goes to the proof
    for the build that won. Returns (score, runes, artifacts, relic, info): info["bound"] is about runes with the artifacts and
    relic held (see ExactRunes.solve)."""
    score, rs, arts, relic = start; t0 = time.time()
    f, L = art_flat(arts); X = ExactRunes(unit, factory(f, L, relic), factory(f, L, None), pool, slot_ok); info = dict(bound=None, tried=0)
    if X.empty or any(r['set'] not in DEEP_SETS for r in rs): return start + (info,)
    build = lambda a, r: factory(*art_flat(a), r)
    worth = lambda a, r, b: float(score_many([b], build(a, r), [3])[0])
    seen = set(); tag = lambda a, r: (tuple(x['id'] for x in a), (r or {}).get('id'))
    def settle():   # runes, then artifacts and relic, until both stand still
        nonlocal score, rs, arts, relic
        for _ in range(8):
            seen.add(tag(arts, relic)); X.aim(build(arts, relic)); sc, got = X.climb(rs, end)
            if sc > score: score, rs = sc, got
            a, r = repick(rs, arts, relic); sc = worth(a, r, rs)
            if tag(a, r) == tag(arts, relic) or sc <= score * (1 + 1e-9): return
            score, arts, relic = sc, a, r
    settle(); half = t0 + (end - t0) / 2
    while len(arts) == 2 and not any(unit.spec.get(k) for k in ARTIFACT_AIMS) and info['tried'] < DEEP_PAIRS and time.time() < half:
        # the artifact pairs and relics that do best on these runes, the ones tried before left out
        top = [sorted(c, key=lambda a: worth([a, arts[1]] if k == 0 else [arts[0], a], relic, rs), reverse=True)[:12] for k, c in enumerate(sides)]
        pairs = sorted((((worth([a, b], relic, rs)), i, j, a, b) for i, a in enumerate(top[0]) for j, b in enumerate(top[1])), key=lambda p: -p[0])[:12]
        gear = sorted((([worth([a, b], r, rs), -q], [a, b], r) for _, _, _, a, b in pairs for q, r in enumerate(relics)), key=lambda g: g[0], reverse=True)
        gear = [g for g in gear if tag(g[1], g[2]) not in seen and g[0][0] > -1e17]
        if not gear: break
        _, a, r = gear[0]; seen.add(tag(a, r)); info['tried'] += 1; X.aim(build(a, r))
        sc, got = X.climb(rs, min(end, time.time() + max(5.0, (end - time.time()) / 6)), floor=score)
        if sc > score * (1 + 1e-9):
            score, rs, arts, relic = sc, got, a, r; seen.discard(tag(a, r)); settle()
    for _ in range(3):   # a proof that turns up better runes can call for other artifacts, and then it starts over
        X.aim(build(arts, relic)); sc, got, info['bound'] = X.solve(rs, end)
        if sc <= score: break
        score, rs = sc, got; a, r = repick(rs, arts, relic); sc = worth(a, r, rs)
        if tag(a, r) == tag(arts, relic) or sc <= score * (1 + 1e-9): break
        score, arts, relic, info['bound'] = sc, a, r, None; settle()
    info['ran_out'] = X.steady and info['bound'] != 0
    return score, rs, arts, relic, info

# ---------------------------------------------------------------- speed / turn order
def simulate(SB, followers, SE, tick, boost, spdbuff, ups):
    """followers: list of (name, speed). Returns move sequence of the first len+1 turns."""
    bar = {'B': 0.0, 'E': 0.0}; spd = {'B': SB, 'E': SE}; prio = {'B': 3, 'E': 2}
    for i, (n, s) in enumerate(followers): bar[n] = 0.0; spd[n] = s; prio[n] = 1 - i * 0.01
    seq = []
    for _ in range(2000):
        if len(seq) >= len(followers) + 2: break
        for k in bar: bar[k] += tick * 100 * spd[k] / 100
        ready = [k for k in bar if bar[k] >= 100]
        if not ready: continue
        k = max(ready, key=lambda x: (round(bar[x], 9), prio[x]))
        seq.append(k); bar[k] = 0.0
        if k == 'B' and len(seq) == 1:
            for n, _ in followers:
                bar[n] += boost
                # buffed speed is NOT rounded for ticks (matches SWGT's tick table; the card only displays it rounded)
                if spdbuff: spd[n] = spd[n] * buff_mult(30, ups.get(n, 0), ups.get('_team', 0))   # buff % cut to a whole number, speed unrounded
    return seq

def min_speed_at(SB, pos, tick, boost, spdbuff):
    """Lowest combat SPD for the follower at position pos (0 = right after the booster), assuming earlier followers move first."""
    for s in range(50, SB):
        fol = [(f'F{i}', SB - 1 - i) for i in range(pos)] + [('X', s)]
        good = True
        for se in range(max(50, SB - 120), SB + 1):
            seq = simulate(SB, fol, se, tick, boost, spdbuff, {})
            if 'X' not in seq or ('E' in seq and seq.index('E') < seq.index('X')): good = False; break
        if good: return s
    return None

# ---------------------------------------------------------------- artifacts
def art_flat(arts):
    f = {'HP': 0, 'ATK': 0, 'DEF': 0}; L = {}
    for a in arts:
        f[AMAIN[a['main']]] += a['mainval']
        for k, v in a['L'].items(): L[k] = L.get(k, 0) + v
    return f, L

def acc_aim_slots(unit):
    """Skills a right artifact picked for accuracy is read on: "acc_skill", else every skill (passives included) with an effect
    the enemy can resist. Only skills 1 to 3 have an accuracy line."""
    if unit.spec.get('acc_skill') in (1, 2, 3): return [unit.spec['acc_skill']]
    want = IMMUNITY_BLOCKS | NOT_BLOCKED | STRIPS
    return sorted({s['slot'] for s in unit.m['skills'] if s['slot'] in (1, 2, 3) and any(e[0] in want for e in s.get('eff') or [])
                   and not any(e[0] == 'Ignore Resistance' for e in s.get('eff') or [])})

def aimed_arts(unit, rs, fn_factory, pair, sides):
    """Re-picks each artifact that has its own aim ("left_artifact" / "right_artifact"), the other one held. Two rounds, since
    each choice can move the other. A pick that breaks a stat floor is never taken."""
    def score(arts, aim):
        unit.aim = aim
        try: f, L = art_flat(arts); return score_many([rs], fn_factory(f, L), [3])[0]
        finally: unit.aim = None
    pair = list(pair)
    for _ in range(2 if unit.spec.get('left_artifact') and unit.spec.get('right_artifact') else 1):
        for k, key in enumerate(ARTIFACT_AIMS):
            aim = unit.spec.get(key)
            if not aim: continue
            test = lambda a: score([a, pair[1]] if k == 0 else [pair[0], a], aim)
            top = max(sides[k], key=test)
            if test(top) > test(pair[k]): pair[k] = top
    return pair

def pick_arts(unit, rs, fn_factory, arts_pool):
    attr = ELEM_ID[unit.m['element']]; style = {v: k for k, v in STYLE.items()}.get(unit.m['archetype'], 0)
    c1 = [a for a in arts_pool if a['type'] == 1 and a['attr'] in (attr, 98)]
    c2 = [a for a in arts_pool if a['type'] == 2 and a['style'] in (style, 98)]
    if not c1 or not c2: return []
    def sc(arts, need_ok=True):
        f, L = art_flat(arts)
        s = score_many([rs], fn_factory(f, L), [3])[0]
        return s
    def single(a):
        f, L = art_flat([a]); fnx = fn_factory(f, L, relax=True)
        return float(score_many([rs], fnx, [3])[0])
    acc_line = {1: 407, 2: 408, 3: 409}.get(unit.spec.get('acc_skill'), 0)
    t1 = sorted(c1, key=single, reverse=True)[:20] + sorted(c1, key=lambda a: a['L'].get(acc_line, 0), reverse=True)[:5]
    t2 = sorted(c2, key=single, reverse=True)[:20] + sorted(c2, key=lambda a: a['L'].get(acc_line, 0), reverse=True)[:5]
    best = (-1e18, None)
    for a in t1:
        for b in t2:
            s = sc([a, b])
            if s > best[0]: best = (s, [a, b])
    pair = best[1] or [t1[0], t2[0]]
    return aimed_arts(unit, rs, fn_factory, pair, (c1, c2)) if any(unit.spec.get(k) for k in ARTIFACT_AIMS) else pair

# ---------------------------------------------------------------- kill checks and success rate
DEBUFF_EFFECT = {'def_break': 'Decrease DEF', 'brand': 'Brand', 'buff_block': 'Beneficial Effects Blocked'}
DEBUFF_LABEL = {'def_break': 'DEF break', 'brand': 'brand', 'buff_block': 'buff block'}

def def_break_sources(u):
    """(active skill slots that break DEF, highest rate first; damaging skill slots that break DEF through a passive such as
    Shaina's Precision; active skill slots that list DEF break with no rate in the data, usually a condition such as
    Galleon S1, which are never filled in automatically)."""
    rt = {s['slot']: max([e[1] for e in s['eff'] if e[0] == 'Decrease DEF'] or [-1]) for s in u.skills}
    act = sorted([x for x, r in rt.items() if r > 0], key=lambda x: (-rt[x], x))
    pas = [s['slot'] for s in u.skills if s['mult'] and any(e[0] == 'Decrease DEF' and e[1] > 0 for p in u.passives for e in p['eff'])]
    return act, [x for x in pas if x not in act], [x for x, r in rt.items() if r == 0 and x not in pas]

def plan_def_break(units, ctx, team):
    """DEF break for the build scores, before anything is built (Zan 2026-12-22: full DEF unless the break is planned).
    Planned sources are the ones the planned kills would count (named "debuffs", DEF break skills the kills use, units whose
    every skill breaks DEF), or, with no planned kills, units in "turn_order" with a DEF break skill (a team played by hand).
    A source counts for a unit's hit when it comes first: an earlier hit of the same kill, a source that is not one of the
    kill's hits (taken to move first, or by "turn_order" when given). Its chance is the skill's rate (with skill-ups) x
    (1 - max(15%, target RES - the source's ACC floor)); RES is the kill's, else KILL_DEFAULT_RES; glancing is left out.
    The kill checks later redo this with the final builds and the simulated turn order. Returns {unit name: {"p", "from"}}
    for units that have a planned break."""
    byn = {u.name.lower(): u for u in units}; od_ = [str(x).lower() for x in team.get('turn_order') or []]
    def chance(u, slot, res):
        s = u.skill(slot)
        if not s: return 0.0
        r_ = max([e[1] for e in s['eff'] if e[0] == 'Decrease DEF'] + ([e[1] for p_ in u.passives for e in p_['eff'] if e[0] == 'Decrease DEF'] if s['mult'] else []) or [0])
        if r_ <= 0: return 0.0
        r_ = min(100.0, r_ + skill_ups(s)[1]); acc_ = float((u.spec.get('floors') or {}).get('ACC') or 0)
        return r_ / 100 * (1 - max(0.15, (float(res) - acc_) / 100))
    first = lambda a, b: (od_.index(a) < od_.index(b)) if a in od_ and b in od_ else True
    per = {}
    checks = team.get('kill_checks') or []
    if checks:
        class _R: pass
        # which sources the planned kills count: fill_def_break's rules, run on units marked as built
        fake = []
        for u in units:
            f_ = _R(); f_.name = u.name; f_.skills = u.skills; f_.passives = u.passives; f_.result = {'runes': [1]}; fake.append(f_)
        for c in fill_def_break(fake, ctx, checks):
            tg_ = dict(ctx.target, **{('defense' if k == 'def' else k): v for k, v in (c.get('target') or {}).items()})
            res_ = tg_.get('res', KILL_DEFAULT_RES)
            hits = [(str(a_.get('unit', '')).lower(), a_.get('skill')) for a_ in c.get('attackers') or []]
            srcs = [d_ for d_ in c.get('debuffs') or [] if d_.get('effect') == 'def_break' and str(d_.get('unit', '')).lower() in byn]
            for j, (an, _) in enumerate(hits):
                miss, frm = 1.0, []
                for d_ in srcs:
                    dn = str(d_['unit']).lower(); k_ = (dn, d_.get('skill'))
                    at_ = [i for i, h in enumerate(hits) if h == k_ or (d_.get('_any') and h[0] == dn)]
                    if at_: ok = min(at_) < j
                    else: ok = dn != an and first(dn, an)
                    if ok:
                        p_ = chance(byn[dn], d_.get('skill'), res_); miss *= 1 - p_; frm.append(f"{byn[dn].name} S{d_.get('skill')}")
                if c.get('target', {}).get('def_break') is True: miss, frm = 0.0, ['set on the kill']
                per.setdefault(an, []).append((1 - miss, frm))
    elif od_:
        for i, an in enumerate(od_):
            if an not in byn: continue
            miss, frm = 1.0, []
            for dn in od_[:i]:
                u = byn.get(dn)
                if not u: continue
                act_, pas_, _ = def_break_sources(u)
                if act_ or pas_:
                    sl_ = (act_ or pas_)[0]; miss *= 1 - chance(u, sl_, KILL_DEFAULT_RES); frm.append(f"{u.name} S{sl_}")
            per.setdefault(an, []).append((1 - miss, frm))
    out = {}
    for an, l_ in per.items():
        p_ = sum(x[0] for x in l_) / len(l_)
        if p_ > 0: out[byn[an].name] = dict(p=p_, frm=sorted({f for x in l_ for f in x[1]}))
    return out

# Boomerang Warriors and Chakram Dancers attack together: when one attacks on its turn, one monster of the other family on the
# team joins in with its skill 1 (skill texts of Returning Boomerang and Crescent Moon Slash). Keyed by unit_master_id // 100.
TEAM_UP_FAMILY = {220: 219, 219: 220}
# Skills that call allies to attack together, by skill id: how many join (skill texts; the lower number of "2 to 3"). They join
# with skill 1, picked at random, so a planned kill is judged on the weakest ones. 'def' = Icaru's second awakening: up to 3 by
# his Defense, 3 from 3,301 in battle (Mozes: +2,381 in Cairos). The steps below that are not known, so only one is counted.
TEAM_UP_SKILLS = {2006: 1, 2007: 1, 2010: 1, 2056: 'def', 2057: 2, 2060: 1, 2071: 'def', 2072: 2, 2075: 1, 1511: 2, 1561: 2, 1576: 2,
                  9812: 1, 3113: 1, 3465: 2}
TEAM_UP_DEF = 3301
def team_up_pulls(u, s):
    """How many allies join this skill, 0 when it calls nobody."""
    n = TEAM_UP_SKILLS.get(s.get('c2u'), 0) if s else 0
    if n != 'def': return n
    df = float(np.ravel(u.result['stats']['df'])[0]) if u.result and u.result.get('stats') else TEAM_UP_DEF
    return 3 if round(df) >= TEAM_UP_DEF else 1
def team_up_pair(a, b):
    """Whether b joins a's attacks (Boomerang Warrior and Chakram Dancer)."""
    return TEAM_UP_FAMILY.get(int(a.u['unit_master_id']) // 100) == int(b.u['unit_master_id']) // 100
def moves_twice(u):
    """Whether a passive gives the monster a second turn every time it attacks (Kyle, Dhalsim)."""
    return any(EXTRA_TURN.get(p.get('c2u')) == 'attack' for p in u.passives) and u.spec.get('extra_turns') != 'never'

def fill_second_moves(units, checks):
    """A planned hit by a monster that moves twice gets its second hit right after it, unless the plan already lists it."""
    byn = {u.name.lower(): u for u in units}; out = []
    for c in checks or []:
        at_ = []; prev_ = None
        for a in c.get('attackers') or []:
            u = byn.get(str(a.get('unit', '')).lower())
            if prev_ is not None and prev_ is not u: at_.append({"unit": prev_.name, "skill": 1, "_second": True})
            if u and moves_twice(u): prev_ = None if prev_ is u else u
            else: prev_ = None
            at_.append(a)
        if prev_ is not None: at_.append({"unit": prev_.name, "skill": 1, "_second": True})
        out.append(dict(c, attackers=at_) if len(at_) != len(c.get('attackers') or []) else c)
    return out

def mix_text(r):
    m_ = sorted(r['mixes'], key=lambda x: x['chance'])
    if len(m_) < 2: return f"{m_[0]['skills']}: this monster moves twice; the kill happens {m_[0]['chance']:.1%} of the time."
    say = lambda x: f"{x['skills']} {x['chance']:.1%}"
    if m_[-1]['chance'] - m_[0]['chance'] < 0.001: return f"a monster that moves twice can use either skill; every mix gives about {m_[0]['chance']:.1%}."
    return 'a monster that moves twice can use either skill, so the weakest mix counts: ' + ', '.join(say(x) for x in (m_ if len(m_) <= 4 else [m_[0], m_[-1]])) + '.'

def skill_mixes(units, c):
    """[(text, check)] with every mix of skills a monster that moves twice can use in this kill (Zan 2026-12-24: Kyle does not
    always open with skill 2). A skill on cooldown is not used again. Its own debuffs count only from the hit that uses them."""
    if c.get('_mixed'): return None
    byn = {u.name.lower(): u for u in units}; at_ = c.get('attackers') or []; per = {}
    for i, a in enumerate(at_):
        u = byn.get(str(a.get('unit', '')).lower())
        if u and u.result and u.result.get('runes') and moves_twice(u): per.setdefault(u.name.lower(), (u, []))[1].append(i)
    if not per: return None
    opts = []
    for k_, (u, pos) in per.items():
        slots = [s['slot'] for s in u.dmg_skills]; cds = {s['slot']: atb_skill_effects(s)['cd'] for s in u.dmg_skills}
        if len(pos) > 4: seqs = [(1,) * len(pos)]
        else:
            seqs = [q for q in itertools.product(slots, repeat=len(pos))
                    if all(not cds[s_] or (s_ not in (at_[pos[j]].get('_cooling') or ()) and s_ not in q[max(0, j - cds[s_] + 1):j]) for j, s_ in enumerate(q))]
        opts.append([(u, pos, q) for q in seqs])
    out = []
    for combo in itertools.product(*opts):
        v = json.loads(json.dumps(c)); v['_mixed'] = True
        for u, pos, q in combo:
            for i, s_ in zip(pos, q): v['attackers'][i]['skill'] = s_
            for d in v.get('debuffs') or []:
                if str(d.get('unit', '')).lower() != u.name.lower() or d.get('_any'): continue
                used = [i for i, s_ in zip(pos, q) if s_ == d.get('skill')]
                for k2_ in ('_hits', '_from', '_late'): d.pop(k2_, None)
                if used: d['_from'] = used[0] + 1
                else: d['_late'] = 'is not used in the weakest mix of skills'
        out.append(('; '.join(f"{u.name} " + ' then '.join(f'S{s_}' for s_ in q) for u, _, q in combo), v))
    return out

def fill_team_ups(units, ctx, checks):
    """Planned hits by a Boomerang Warrior or Chakram Dancer that say nothing about a team-up ("with" left out) get the
    teammates of the other family as partners (Zan 2026-12-23), one of them pulled at random when there are several.
    "with": [] = no partner; a "with" list is taken as given. The partner's skill 1 hits one enemy, so after a skill that hits
    all enemies it is filled in only against a boss. Filled-in partners carry "_auto". Returns a new list.
    A skill that calls allies (TEAM_UP_SKILLS, Icaru's and Raoq's Team Up) gets every teammate that can hit, with as many of
    them pulled as the skill calls (Zan 2026-12-24: Icaru teams up whenever it is ready, so those hits belong in the kill)."""
    byn = {u.name.lower(): u for u in units}; fam = lambda u: int(u.u['unit_master_id']) // 100; out = []
    for c in checks or []:
        c = dict(c); boss_ = dict(ctx.target, **(c.get('target') or {})).get('boss'); at_ = []
        for a in c.get('attackers') or []:
            u = byn.get(str(a.get('unit', '')).lower()); s = u.skill(a.get('skill')) if u else None
            if a.get('with') is None and s and s['mult'] and fam(u) in TEAM_UP_FAMILY and (boss_ or not s.get('aoe')):
                w_ = [{"unit": x.name, "skill": 1, "_auto": True} for x in units if fam(x) == TEAM_UP_FAMILY[fam(u)]]
                if w_: a = dict(a, **{'with': w_}); a.setdefault('pulls', 1)
            elif a.get('with') is None and s and s['mult'] and team_up_pulls(u, s):
                w_ = [{"unit": x.name, "skill": 1, "_auto": True} for x in units if x is not u and x.skill(1) and x.skill(1)['mult']]
                if w_: a = dict(a, **{'with': w_, '_calls': True})
            at_.append(a)
        if at_: c['attackers'] = at_
        out.append(c)
    return out

def plan_targets(units, team):
    """Gives each damage unit the enemy it is there to kill. Without this every unit was scored against the one enemy picked
    for the team (usually the boss), so a wave opener got the boss's element lines and a DEF break it never has. Unit key
    "target" wins. Otherwise: the planned kill with the fewest attackers that names the unit (its own one-shot before a
    shared boss kill), the one with the most HP when several tie, and the skill it uses there when the unit names none.
    Sole attacker and no DEF break source named: scored on full DEF. Team "plan_targets": false turns the automatic part off."""
    def is_one_shot(c):
        # one listed hit that must kill alone: the build is then scored on the chance of the kill (team "safe_kills": false =
        # average damage). Passives that change what a hit does (revive, shields, barrier) are left to the kill checks.
        at, tg = c.get('attackers') or [], c.get('target') or {}
        return (team.get('safe_kills', True) is not False and len(at) == 1 and at[0].get('unit') and not at[0].get('with') and at[0].get('leave_under') is None and c.get('need_pct') in (None, '', 100)
                and bool(tg.get('max_hp')) and not any(tg.get(k) for k in ('revive_pct', 'shield_pct', 'steel_will_buffs', 'barrier_hits')))
    notes = []
    for u in units:
        if u.spec.get('_both'):   # second build of weaker_skill_pass
            u.both = u.spec['_both']; u.own_target = dict(u.both['target']); u.spec = dict(u.spec, skill=u.both['main']); continue
        own = u.spec.get('target')
        if own:
            u.own_target = {('defense' if k == 'def' else k): v for k, v in own.items() if v is not None or k == 'element'}
            hp_ = float(own.get('max_hp') or 0)
            if u.goal == 'damage' and any(is_one_shot(c) and str(c['attackers'][0]['unit']).lower() == u.name.lower() and u.spec.get('skill') in (None, c['attackers'][0].get('skill'))
                                          and abs(float(c['target']['max_hp']) - hp_) < 0.02 * hp_ for c in team.get('kill_checks') or []): u.sole_kill = hp_ * float(own.get('hp', 1.0) or 1.0)
            continue
        if u.goal != 'damage' or team.get('plan_targets', True) is False: continue
        best = None
        for c in team.get('kill_checks') or []:
            at = [a for a in c.get('attackers') or [] if a.get('unit')]
            mine = [a for a in at if str(a['unit']).lower() == u.name.lower() and u.spec.get('skill') in (None, a.get('skill'))]
            if not mine: continue
            rank = (len({str(a['unit']).lower() for a in at}), -float((c.get('target') or {}).get('max_hp') or 0))
            if best is None or rank < best[0]: best = (rank, c, mine[0])
        if best is None: continue
        (n, _), c, a = best
        tg = {('defense' if k == 'def' else k): v for k, v in (c.get('target') or {}).items() if v is not None or k == 'element'}
        if n == 1 and not c.get('debuffs') and 'def_break' not in tg: tg['def_break'] = False
        u.own_target = tg
        if n == 1 and is_one_shot(c): u.sole_kill = float(tg['max_hp']) * float(tg.get('hp', 1.0) or 1.0)
        if not u.spec.get('skill') and a.get('skill'): u.spec = dict(u.spec, skill=a['skill'])
        notes.append(f"{u.name} S{a.get('skill')} vs {c.get('name') or 'the planned kill'}")
    return notes

def full_hp_walk(hp, steps, shield, heal):
    """HP share a monster is missing at the worst moment it needs full HP. steps: one (loss, needs) per wave in order; loss =
    reflect damage it takes on that wave, needs = it uses its full-HP skill there. The shield soaks damage first; every
    cleared wave heals `heal` % of max HP."""
    hp = np.asarray(hp, float); cur = hp.copy(); left = np.zeros_like(hp) + shield; short = np.zeros_like(hp)
    for loss, needs in steps:
        if needs: short = np.maximum(short, 1 - cur / hp)
        soak = np.minimum(left, loss); left = left - soak
        cur = np.minimum(hp, np.maximum(0, cur - (loss - soak)) + heal / 100 * hp)
    return short

def full_hp_text(i):
    """The report line on a monster that must be at full HP for a planned hit."""
    base = (f"{i['unit']} has {i['hp']:,.0f} HP and takes about {i['reflect']:,.0f} reflect damage on the waves before"
            + (f" ({min(i['shield'], i['reflect']):,.0f} of it soaked by Shield sets)" if i['shield'] else '')
            + f". At {i['heal']:g}% healed per cleared wave ")
    if i['missing'] <= 1e-9: return base + f"it is back at full HP for S{i['skill']}."
    return base + (f"it is still missing {i['missing']:.0%} of its HP, so S{i['skill']} would hit fewer times and its AI may pick another skill: this kill counts as failed. "
                   "Fix it with a Shield set on a teammate with high base HP, or more HP on " + i['unit'] + ".")

def shield_sets(runes, name='shield'):
    """Completed Shield (or other 2-piece) sets of a finished build (an Intangible rune completes one only when it is the sole broken set)."""
    c = Counter(r['set'] for r in runes); sid = SETID[name]
    n = np.array([c.get(INTANG, 0)]); cnt = {k: np.array([v]) for k, v in c.items()}
    return c.get(sid, 0) // 2 + int(c.get(sid, 0) % 2 == 1 and int(intangible_usable(cnt, n)[0]) > 0)

def full_hp_plan(units, team):
    """Sets unit.full_hp for monsters whose skill needs full HP: per wave, the enemies with a reflect passive they hit and
    whether they need full HP there. A wave whose kill names nobody counts as theirs when their AI is sure to open with it."""
    notes = []; waves = {}
    for i, c in enumerate(team.get('kill_checks') or []): waves.setdefault(int(c.get('wave') or 1), []).append((i, c))
    for u in units:
        u.full_hp = None; sl = FULL_HP_SKILL.get(u.name); sk = u.skill(sl) if sl else None
        if not sk or len(waves) < 2: continue
        steps = []
        for w in range(min(waves), max(waves) + 1):
            hits = []; needs = False
            for i, c in waves.get(w, []):
                if c.get('_auto_atk') and (c.get('target') or {}).get('boss'): continue   # a list of simulated moves, not a plan on S3
                at = c.get('attackers') or []; tg = {('defense' if k == 'def' else k): v for k, v in (c.get('target') or {}).items()}
                mine = [a for a in at if str(a.get('unit', '')).lower() == u.name.lower()]
                if not [a for a in at if a.get('unit')] and SURE_SKILL.get(u.name) == sl and not tg.get('boss'): mine = [{'skill': sl}]
                for a in mine:
                    s = u.skill(a.get('skill'))
                    if not s or not s['mult']: continue
                    needs = needs or s['slot'] == sl
                    if tg.get('reflect') and tg.get('max_hp'):
                        hits.append((s, dict(tg, def_break=bool(tg.get('def_break'))), float(tg['reflect']) / 100, (int(tg.get('count') or 1) if s.get('aoe') else 1)))
            steps.append((w, hits, needs))
        last = max((j for j, x in enumerate(steps) if x[2]), default=-1)
        if not any(x[1] for x in steps[:last]): continue
        u.full_hp = dict(skill=sl, steps=steps[:last + 1], heal=float(team.get('wave_heal', WAVE_HEAL)),
                         shield=sum(SHIELD_SET * v.m['hp'] * int(n) for v in units if v is not u for k, n in (v.spec.get('min_sets') or {}).items() if k.lower() == 'shield')
                                + sum(SHIELD_SET * v.m['hp'] for v in units if v is not u and [x.lower() for x in v.spec.get('two_sets') or []] == ['shield']))
        notes.append(f"{u.name} needs full HP for S{sl} (its hit count and its AI depend on it), so its build has to win back the reflect damage: {u.full_hp['heal']:g}% of its max HP is healed per cleared wave"
                     + (f", with {u.full_hp['shield']:,.0f} soaked by teammates' Shield sets" if u.full_hp['shield'] else ''))
    return notes

def reflect_steps(fh, damage, st, base):
    """[(reflect loss, needs full HP)] per wave: an enemy can't reflect more than its own HP's worth of damage."""
    out = []
    for _, hits, needs in fh['steps']:
        loss = 0.0
        for s, tg, rf, n in hits:
            loss = loss + n * np.minimum(damage(st, [s], tg=dict(base, **tg)) * (1 + DAMAGE_ROLL), float(tg['max_hp'])) * rf / (1 - rf)
        out.append((loss, needs))
    return out

def attack_skill(u, aoe=False):
    """The skill a unit is taken to hit with when no plan names one: its sure AoE, else its strongest damaging skill."""
    sk = [s for s in u.dmg_skills if (not aoe or s.get('aoe')) and not is_bomb(s)]   # a bomb does nothing yet when it is planted
    if not sk: return None
    sure = next((s for s in sk if s['slot'] == SURE_SKILL.get(u.name)), None) if aoe else None
    return sure or strongest_skill(sk)

def provisional_attackers(units, ctx, checks):
    """Planned kills with nobody on them get likely attackers for the build scores: a wave goes to a monster that always
    opens with its AoE when the team has one, else to every damage dealer with an AoE; a boss to every damage dealer. Marked "_auto_atk": once the builds are done, auto_attackers() replaces them with
    the simulated moves."""
    out = []; dmg = [u for u in units if u.goal == 'damage'] or [u for u in units if u.goal == 'bruiser'] or list(units)
    for c in checks or []:
        if any(a.get('unit') for a in c.get('attackers') or []): out.append(c); continue
        boss = dict(ctx.target, **(c.get('target') or {})).get('boss')
        sure = [u for u in units if u.name in SURE_SKILL and u.skill(SURE_SKILL[u.name])]
        us = dmg if boss else sure[:1] or [u for u in dmg if attack_skill(u, True)] or dmg
        at = [(u, attack_skill(u, not boss) or attack_skill(u)) for u in us]
        out.append(dict(c, attackers=[{"unit": u.name, "skill": s['slot']} for u, s in at if s], _auto_atk=True))
    return out

def auto_attackers(units, ctx, c, moves):
    """Who kills the target of a planned kill that names nobody: the team's simulated moves on that wave, in order, until
    the kill happens in 99% of runs. On a wave skills that hit every enemy are tried first, single-target hits after."""
    byn = {u.name.lower(): u for u in units}; tgt = dict(ctx.target, **(c.get('target') or {})); boss = tgt.get('boss'); rows = []; reset = False
    if moves is not None and c.get('_after'): moves = [m for m in moves if m['n'] > c['_after']]
    if moves is None:   # no turn order simulated: one move each, fastest first
        us = sorted([u for u in units if u.result and u.result.get('runes')], key=lambda u: -u.result['spd'])
        sk = [(u, attack_skill(u, not boss) or attack_skill(u)) for u in us]
        moves = [dict(n=None, side='A', name=u.name, skill=s['slot']) for u, s in sk if s]
    for m in moves:
        if m['side'] != 'A': reset = reset or str(c.get('name') or '').endswith(str(m['name'])); continue
        u = byn.get(m['name'].lower()); s = u.skill(m['skill']) if u and m.get('skill') else None
        if not plan_skill(s): continue
        a = {"unit": u.name, "skill": s['slot']}
        if m['n'] is not None: a['_n'] = m['n']
        if reset: a['_bar_reset'] = True; reset = False   # the boss had a turn: its Soul Barrier is back
        rows.append((a, bool(s.get('aoe'))))
        # an enemy he does not aim at takes only the attack that follows (Teshar's Tempest)
        if u.follow and u.follow.get('aoe') and s['slot'] in u.follow['after'] and not boss: rows.append((dict(a, skill=u.follow['slot'], _follow=True), True))
    base = {k: v for k, v in c.items() if k != 'attackers'}
    def hits_until_dead(rows):
        got = dict(base, attackers=[]); res = {}
        for i in range(1, min(len(rows), 24) + 1):
            got = fill_def_break(units, ctx, fill_team_ups(units, ctx, [dict(base, attackers=[dict(x[0]) for x in rows[:i]])]))[0]
            try_ = json.loads(json.dumps([got]))
            if rows[0][0].get('_n') is not None: time_debuffs(units, try_, lambda c_: moves); time_buffs(units, try_, lambda c_: moves)
            res = kill_checks(units, ctx, try_, 2000)[0][0]
            if res.get('error') or res['chance'] >= 0.99: break
        return got, res.get('chance') or 0
    if boss: return hits_until_dead(rows)[0]
    aoe = [x for x in rows if x[1]]; rows = [x for x in rows if not x[0].get('_follow')]; got, ch = hits_until_dead(aoe or rows)
    # the AoE skills alone do not clear it: count the single-target hits too, all on this enemy (the report says so)
    if aoe and ch < 0.99 and len(aoe) < len(rows):
        got2, ch2 = hits_until_dead(rows)
        if ch2 > ch: return dict(got2, _one_enemy=True)
    return got if aoe else dict(got, _one_enemy=True)

def kills_of(units, checks):
    """{unit: [n, ...]}: the own turns on which a planned kill ends, for "if the enemy dies" extra turns. The last planned kill of
    a wave ends the wave, so a wave with one planned kill gives none."""
    out = {}
    if len(checks) < 2: return out
    for c in checks:
        at_ = c.get('attackers') or []
        if c.get('_auto_atk') or not at_ or c.get('need_pct') not in (None, '', 100): continue
        k = str(at_[-1].get('unit', '')).lower(); out.setdefault(k, []).append(sum(1 for a in at_ if str(a.get('unit', '')).lower() == k))
    return out

def attacker_moves(c, moves):
    """The simulated move behind each listed attacker: its own move number when it was filled in, else the unit's 1st, 2nd,
    ... turn in listed order. None when the simulated moves do not reach it."""
    mine = [m for m in moves if m['side'] == 'A' and m['n'] > (c.get('_after') or 0)]; nth = Counter(); out = []
    for a in c.get('attackers') or []:
        k = str(a.get('unit', '')).lower()
        if a.get('_n') is not None: out.append(next((m for m in mine if m['n'] == a['_n']), None)); continue
        own = [m for m in mine if m['name'].lower() == k]
        out.append(own[nth[k]] if nth[k] < len(own) else None); nth[k] += 1
    return out

def late_finisher(units, ctx, c, r, moves):
    """Teammates a wave waits for without needing them: its opener leaves the enemies alive, a slower monster finishes them,
    and the ones moving in between add nothing to the kill. An order copied from a team whose opener one-shots the wave does
    this (Zan 2026-12-24, Necropolis: Shaina finished Julie's golems from fourth place). Only where the kill still passes
    without those moves, so a buff or DEF break it needs is never called idle. None when nobody is in the way."""
    if not c.get('_auto_atk') or c.get('_one_enemy') or r.get('chance', 0) < 0.99: return None
    hit = attacker_moves(c, moves)
    if len(hit) < 2 or None in hit: return None
    first, last = min(hit, key=lambda m: m['n']), max(hit, key=lambda m: m['n'])
    if sum(m['side'] == 'A' and m['name'] == last['name'] and m['n'] <= last['n'] for m in moves) != 1: return None   # not its first move: speed alone does not decide it
    names = {m['name'] for m in hit}
    idle = [m for m in moves if m['side'] == 'A' and first['n'] < m['n'] < last['n'] and m['name'] not in names]
    if not idle: return None
    by = {u.name: u for u in units}
    for m in idle:   # a teammate that speeds the others up (attack bar, speed buff, a turn) is part of why the finisher moves when it does
        e = atb_skill_effects(by[m['name']].skill(m['skill'] or 1)) if m['name'] in by else {}
        if any(e.get(k) for k in ('fill', 'team_atb', 'team_spd', 'target_spd', 'ally_turn')) or by[m['name']].result['spd'] < by[last['name']].result['spd']: return None
    try_ = [json.loads(json.dumps(c))]; left = [m for m in moves if m not in idle]
    time_debuffs(units, try_, lambda c_: left); time_buffs(units, try_, lambda c_: left)
    if kill_checks(units, ctx, try_)[0][0].get('chance', 0) < 0.99: return None
    return dict(unit=last['name'], skill=last['skill'], move=last['n'], after=first['name'], idle=list(dict.fromkeys(m['name'] for m in idle)), could=last['n'] - len(idle))

def time_enemy_turns(c, moves):
    """How many turns the target takes between two planned hits in the simulated order ("_enemy_turns" on the earlier hit), for bombs
    and continuous damage. Nothing is added after the last hit: waiting for a bomb is the player's own "enemy_turns". Several
    enemies of one name share its moves."""
    at = c.get('attackers') or []; hit = attacker_moves(c, moves); n = max(1, int((c.get('target') or {}).get('count') or 1))
    foe = [m['n'] for m in moves if m['side'] == 'E' and m['name'] and str(c.get('name') or '').endswith(str(m['name']))]
    for a, h, h2 in zip(at, hit, hit[1:]):
        if h and h2 and h['n'] < h2['n']: a['_enemy_turns'] = sum(h['n'] < k < h2['n'] for k in foe) // n

def time_debuffs(units, checks, moves_of):
    """Marks from which planned hit on each debuff counts ("_hits", "_from", "_late"), from the simulated moves."""
    byname = {u.name.lower(): u for u in units}
    # a debuff counts only for the hits that come after its skill is used in the simulated order
    for c_ in checks:
        time_enemy_turns(c_, moves_of(c_))
        at_ = [str(a_.get('unit', '')).lower() for a_ in c_.get('attackers') or []]
        hm_ = [m_ and m_['n'] for m_ in attacker_moves(c_, moves_of(c_))]
        for d_ in c_.get('debuffs') or []:
            dn_ = next((m_['n'] for m_ in moves_of(c_) if m_['side'] == 'A' and m_['name'].lower() == str(d_.get('unit', '')).lower() and (d_.get('_any') or m_['skill'] == d_.get('skill'))), None)
            if not at_ or all(h_ is None for h_ in hm_): continue
            # a source that swings as a team-up partner of a listed hit lands its debuff at that hit's move
            for j_, a_ in enumerate(c_.get('attackers') or []):
                if a_.get('_calls'): continue   # allies called at random: nobody is sure to join, so their debuffs are not counted
                if hm_[j_] is not None and any(str(w_.get('unit', '')).lower() == str(d_.get('unit', '')).lower() and w_.get('skill', 1) == d_.get('skill') for w_ in a_.get('with') or []):
                    dn_ = hm_[j_] if dn_ is None else min(dn_, hm_[j_])
            for_ = [] if dn_ is None else [j_ for j_, h_ in enumerate(hm_) if h_ is None or h_ > dn_]
            frm_ = min(for_) if for_ else None; d_['_hits'] = for_
            su_ = byname.get(str(d_.get('unit', '')).lower()); ss_ = su_.skill(d_.get('skill')) if su_ else None
            own_hit_ = ss_ and (ss_.get('hits') or 1) > 1 \
                and any((str(x_.get('unit', '')).lower(), x_.get('skill', 1)) == (su_.name.lower(), ss_['slot']) for a_ in c_.get('attackers') or [] for x_ in [a_] + list(a_.get('with') or []))
            if frm_ is None and own_hit_:
                # a passive that debuffs on every hit (Shaina's Precision) still helps the later hits of its own skill,
                # also when that skill is the last one listed (Zan 2026-12-24: Dragons wave 3 never failed in 30 runs);
                # so does a multi-hit skill's own debuff, which lands on its first hit (Sabrina S2)
                d_['_from'] = len(at_)
            elif frm_ is None:
                last_ = max(h_ for h_ in hm_ if h_ is not None)
                d_['_late'] = (f"is used at move {dn_}, which is not before any later hit (the last hit is at move {last_})" if dn_ else f"is not used before the last hit at move {last_}")
            else: d_['_from'] = frm_

def time_buffs(units, checks, moves_of):
    """Marks the team buffs that are not up when each planned hit lands ("_drop"), from the simulated moves."""
    byname = {u.name.lower(): u for u in units}
    # a team buff counts on a hit only if its giver has moved before that hit and the buff has not run out
    # (Zan 2026-12-20: attack buffers in PvE, e.g. Frodo / Silver Tail in Giants). A passive gives its buff on
    # any of the giver's turns, an active skill on the move that uses it. A unit's own "buffs" list is taken as given.
    BUFF_EFF = {'atk_up': ('Increase ATK',), 'cr_up': ('Increase CRI Rate', 'Increase CRIT Rate'), 'def_up': ('Increase DEF',), 'spd_up': ('Increase ATK SPD',)}
    BUFF_NAME = {'atk_up': 'Increase ATK', 'cr_up': 'Increase CRIT Rate', 'def_up': 'Increase DEF', 'spd_up': 'Increase SPD'}
    for c_ in checks:
        mv_ = [m_ for m_ in moves_of(c_) if m_['side'] == 'A']
        for a_, am_ in zip(c_.get('attackers') or [], attacker_moves(c_, moves_of(c_))):
            if am_ is not None and 'unhit' in am_: a_['_unhit'] = am_['unhit']
            au_ = byname.get(str(a_.get('unit', '')).lower())
            if not au_ or not au_.result or 'buffs' in au_.spec: continue
            own_ = [m_['n'] for m_ in mv_ if m_['name'].lower() == au_.name.lower()]
            if am_ is None: continue
            hit_ = am_['n']; got_ = set()
            for m_ in mv_:   # a buff that went to the one ally whose bar was filled: only that ally has it, while it lasts
                g_ = m_.get('given')
                if not g_ or g_['to'].lower() != au_.name.lower() or m_['n'] >= hit_: continue
                for b_, dur_ in g_['buffs'].items():
                    if sum(1 for o_ in own_ if m_['n'] < o_ < hit_) >= dur_: continue
                    got_.add(b_)
                    if b_ not in au_.result['buffs'] and b_ not in a_.get('_add', ()): a_.setdefault('_add', []).append(b_)
            for b_ in au_.result['buffs']:
                if b_ in got_: continue          # one ally gave it in time, even if the teammate who gives it to everyone has not moved
                if b_ == 'spd_up': continue      # speed is already in the simulated order; dropping it here would only add noise
                givers_ = [(g_, s_, max([e_[2] or 2 for e_ in s_['eff'] if e_[0] in BUFF_EFF.get(b_, ()) and e_[3]] or [0])) for g_ in units if g_.result for s_ in list(g_.skills) + list(g_.passives)]
                givers_ = [x_ for x_ in givers_ if x_[2]]
                if not givers_: continue          # given from outside the simulated team (leader, an ally not being built)
                up_ = False; first_ = None
                for g_, s_, dur_ in givers_:
                    for m_ in mv_:
                        if m_['name'].lower() != g_.name.lower() or not (s_.get('passive') or m_['skill'] == s_['slot']): continue
                        first_ = m_['n'] if first_ is None else min(first_, m_['n'])
                        if m_['n'] < hit_ and sum(1 for o_ in own_ if m_['n'] < o_ < hit_) < dur_: up_ = True
                if not up_:
                    a_.setdefault('_drop', []).append(b_)
                    a_.setdefault('_drop_why', []).append(f"{BUFF_NAME[b_]} is not up for {au_.name}'s hit at move {hit_}: " + (f"it is first given at move {first_}" + (', and has run out by then' if first_ < hit_ else '') if first_ else f"{' / '.join(sorted({g_.name for g_, _, _ in givers_}))} does not give it within the simulated moves"))

# Skills whose Brand rolls on every hit by the skill text ("each hit ... Branding"), with the number of hits that can leave it:
# the hits after the one that lands it deal the Brand damage, so such a skill can kill on its own Brand (Zan 2026-12-24: Agrius S2)
PER_HIT_BRAND = {**dict.fromkeys((2201, 2202, 2203, 2204, 2205, 2216, 2217, 2218, 2219, 2220, 6513, 11206, 11208, 11209, 11222, 15107, 15109,
                                  17411, 17911, 3457, 14012, 14512, 23407, 23408, 23409, 18301, 18302, 18303, 18304, 18305,
                                  20106, 20109, 20706, 20709), 3),
                 **dict.fromkeys((10706, 10707, 10709, 6158), 2), 2212: 5, 7215: 4}

def fill_own_brand(byname, ctx, c):
    """A planned hit whose skill rolls Brand on each of its hits gets that Brand as a debuff, unless the plan sets Brand itself (true or false)."""
    tg = c.get('target') or {}
    if tg.get('brand') is not None or ctx.target.get('brand') or any(d.get('effect') == 'brand' for d in c.get('debuffs') or []): return c
    add = []
    for a in c.get('attackers') or []:
        u = byname.get(str(a.get('unit', '')).lower()); s = u.skill(a.get('skill')) if u else None
        if s and s.get('c2u') in PER_HIT_BRAND and (u.name, s['slot']) not in [(x['unit'], x['skill']) for x in add]:
            add.append({"unit": u.name, "skill": s['slot'], "effect": "brand", "_own": True})
    return dict(c, debuffs=list(c.get('debuffs') or []) + add) if add else c

def fill_def_break(units, ctx, checks, plan=None):
    """Planned kills that name no DEF break source (Zan 2026-12-22). With "DEF break on enemy" left automatic (target
    def_break unset), every built teammate that can break DEF is filled in as a source, so the break counts only as often
    as it lands and only for the hits after that monster's move, like a source the player named. Which skill:
    the skills the kill already lists for that monster when they break DEF; a monster listed in the kill with other skills
    is left out (its move there is planned for something else); a monster not in the kill counts only through a breaking
    skill that the planned kills name for it elsewhere. Units in auto pick skills at random (Zan 2026-12-22), so a break
    skill nobody planned is not counted: it is listed in "_brk_unplanned" for the report. A kill whose target says def_break true / false, or a
    team that set it by hand, is taken as given; a break taken as given is marked "_brk_assumed" so the report can warn
    that it is not checked. Returns a new list; the checks passed in are not changed."""
    auto_ = getattr(ctx, 'def_break_auto', False); out = []
    named_ = {}
    for c in [c_ for c_ in plan or checks or [] if plan is None or not c_.get('_auto_atk')]:   # plan: every kill of the team
        for key_ in ('debuffs', 'attackers'):
            for a_ in c.get(key_) or []:
                named_.setdefault(str(a_.get('unit', '')).lower(), set()).add(a_.get('skill'))
                for w_ in a_.get('with') or []:
                    if not w_.get('_auto'): named_.setdefault(str(w_.get('unit', '')).lower(), set()).add(w_.get('skill', 1))
    for c in checks or []:
        c = dict(c); tgt_ = c.get('target') or {}
        if any(d_.get('effect') == 'def_break' for d_ in c.get('debuffs') or []): out.append(c); continue
        if tgt_.get('def_break') is not None or not auto_:
            if tgt_.get('def_break') if tgt_.get('def_break') is not None else ctx.target.get('def_break'):
                c['_brk_assumed'] = 'set on this kill' if tgt_.get('def_break') is not None else 'set for the whole team'
            out.append(c); continue
        inkill_ = {}; tup_ = {}   # tup_: only swings here as a filled-in team-up partner, so its own move is not planned in this kill
        for a_ in c.get('attackers') or []:
            inkill_.setdefault(str(a_.get('unit', '')).lower(), []).append(a_.get('skill'))
            for w_ in ([] if a_.get('_calls') else a_.get('with') or []): (tup_ if w_.get('_auto') else inkill_).setdefault(str(w_.get('unit', '')).lower(), []).append(w_.get('skill', 1))
        add_ = []
        for u in units:
            if not u.result or not u.result.get('runes'): continue
            act_, pas_, _ = def_break_sources(u)
            if not act_ and not pas_: continue
            k_ = u.name.lower()
            join_ = [x for x in tup_.get(k_, ()) if x in act_ or x in pas_]
            if k_ in inkill_: picks_ = [x for x in dict.fromkeys(inkill_[k_] + join_) if x in act_ or x in pas_]
            else:
                # units in auto pick skills at random, not the best one in context (Zan 2026-12-22), so a skill counts
                # only when the planned kills name it; other teammates that could break DEF are only reported
                picks_ = [x for x in act_ + pas_ if x in named_.get(k_, ())][:1]
                # ... except a unit whose every skill breaks DEF (Zan 2026-12-22: Shaina, Sabrina, Loren, Jultan): whatever
                # it picks breaks, so it counts from its first move, whichever skill that is ("_any")
                if not picks_ and all(s_['slot'] in act_ or s_['slot'] in pas_ for s_ in u.skills):
                    add_.append({"unit": u.name, "skill": min(act_ + pas_), "effect": "def_break", "_auto": True, "_any": True}); continue
                picks_ = list(dict.fromkeys(picks_ + join_))
                if not picks_: c.setdefault('_brk_unplanned', []).append(f"{u.name} S{(act_ or pas_)[0]}")
            add_ += [{"unit": u.name, "skill": x, "effect": "def_break", "_auto": True} for x in picks_]
        if add_: c['debuffs'] = list(c.get('debuffs') or []) + add_
        else: c['target'] = dict(tgt_, def_break=False)    # nobody planned a break: full DEF, not the team-wide guess
        out.append(c)
    return out

def dot_bomb_text(r):
    """What bombs and continuous damage did in one planned kill, as sentences for the report and the page."""
    out = []; d = r.get('dots'); mhp = float((r.get('target') or {}).get('max_hp') or 1); T = lambda n: f"{n} turn{'' if n == 1 else 's'}"
    for b in r.get('bombs') or []:
        who = f"{b['unit']} S{b['skill']}"
        if not b['known']: out.append(f"the bomb of {who} ({b['skill_name']}) is not counted: its damage is not in the monster data. Give it as \"bomb_mult\" to count it")
        elif b['off']: out.append(f"the bomb of {who} deals about {b['damage']:,.0f} (it lands {b['chance']:.0%} of the time) and goes off " + (f"at the target's turn {b['after_turns']}" if b['after_turns'] else 'before the target gets a turn'))
        else: out.append(f"the bomb of {who} (about {b['damage']:,.0f}) does not go off within this plan: it needs {T(b['fuse'])} of the target, or a skill that sets bombs off")
    if d:
        if d['ticks']: out.append(f"continuous damage ticks on {T(d['ticks'])} of the target ({', '.join(f'{x:.1f}' for x in d['effects'])} effects on it) for about {d['expected'] - d['spread']:,.0f} in all, {(d['expected'] - d['spread']) / mhp:.0%} of its HP" + (', doubled by Sath' if d['double'] else ''))
        if d['spread']: out.append(f"Groa's spread from the other enemies adds about {d['spread']:,.0f}")
        if d['burst']: out.append(f"setting off the continuous damage adds about {d['burst']:,.0f}")
    elif r.get('dots_blocked'): out.append('its continuous damage does nothing here: this target is immune to it' + (' (final Abyss bosses and Trial of Ascension bosses are)' if (r.get('target') or {}).get('boss') else ''))
    elif r.get('dots_left'): out.append(f"{r['dots_left']:.1f} continuous damage effects are on it at the end, but it takes no turn in this plan, so they do nothing yet")
    return list(dict.fromkeys(out))

def kill_checks(units, ctx, checks, samples=None, seed=7):
    """Chance that each planned kill happens with the final builds (PvE speed teams: every planned kill must happen).
    checks: [{"name": "Wave 1 golems", "target": {target keys, e.g. "def", "max_hp", "element", "res": 50, "low_hp_reduction"},
              "attackers": [{"unit": "Julie", "skill": 3, "coop": false}, ...],     attackers hit the target in that order
                  a hit may carry "with": [{"unit": "Shaina", "skill": 1}, ...] (allies that swing with it: a team-up) and
                  "pulls": n (how many of them are pulled; fewer than listed = picked at random, and the check's chance
                  is then the worst case: the weakest ones pulled; "chance_avg" keeps the random-pull chance)
              "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break" | "brand" | "buff_block", "rate": 100 (optional)}]}]
    Each hit rolls its own crit / glancing outcome and its own damage roll: +-3% on a bell curve (Mozes), drawn here from
    a triangular distribution, which is this tool's choice of bell. A listed debuff is on the target only as often as it
    lands (Zan 2026-12-20): skill rate (data rate + Effect Rate skill-ups, 100 when the data has none) x (1 - resist),
    resist = max(15%, target RES - ACC, the skill's artifact accuracy line included), and a damaging skill's glancing hit
    stops it. Target "res" defaults to 50 (Abyss Hard enemies). Without a listed debuff the target's def_break / brand
    are taken as given. Returns the results and the product of the chances (checks taken as independent). Not counted:
    enemy turns and anything damage() does not model (see TEAM_HELP target)."""
    samples = int(samples or KILL_SAMPLES)
    rng = np.random.default_rng(seed); byname = {u.name.lower(): u for u in units}; out = []; total = 1.0
    def built(name, drop=(), add=()):
        u = byname.get(str(name or '').lower()); r = u.result if u else None
        if not r or not r.get('runes'): return None, None, None
        f, L = art_flat(r['arts'])
        return u, make_fn(u, ctx, L, f, r.get('ts') or {}, (set(r['buffs']) - set(drop)) | set(add), 0, 10_000, relic=r.get('relic')), L
    for c in checks or []:
        vs_ = skill_mixes(units, c)
        if vs_:   # a monster that moves twice uses either skill in auto: every mix is tried and the weakest one counts
            rs_ = [(t_, kill_checks(units, ctx, [v_], samples, seed)[0][0]) for t_, v_ in vs_]
            w_ = min(rs_, key=lambda x: x[1]['chance'])[1]
            if not w_.get('error'): w_['mixes'] = [dict(skills=t_, chance=r_['chance'], expected=r_.get('expected', 0)) for t_, r_ in rs_]
            out.append(w_); total *= w_['chance']; continue
        c = fill_own_brand(byname, ctx, c)
        tg = dict(ctx.target, **{('defense' if k == 'def' else k): v for k, v in (c.get('target') or {}).items()})
        if tg.get('def_break') is None: tg['def_break'] = ctx.target.get('def_break')
        # Sacreon phases 2 and 3 (Unity of Sacreon): the Guardian turns to the element that beats our top damage dealer. The
        # plan's main attacker stands in for "most damage dealt so far" (the attacker with the most swings in this check,
        # ties to the first listed); the real pick follows the damage of the whole run, so this is an estimate.
        counter_el_ = None
        if tg.get('counter_top'):
            nm_ = [a.get('unit') for a in c.get('attackers') or []]; top_ = max(nm_, key=lambda n: (nm_.count(n), -nm_.index(n))) if nm_ else None
            tu_ = next((u for u in units if u.name == top_), None)
            if tu_ is not None:
                counter_el_ = next((e for e, w in ADV.items() if w == tu_.m['element']), None)
                if counter_el_: tg['element'] = counter_el_
        hp0 = float(tg.get('max_hp', 35000)) * float(tg.get('hp', 1.0) or 1.0)
        left = np.full(samples, hp0); parts = []; err = None; debs = []; bar_ = int(tg.get('barrier_hits') or 0); bar_from_ = 0
        on = {'def_break': np.full(samples, bool(tg.get('def_break'))), 'brand': np.full(samples, bool(tg.get('brand'))), 'buff_block': np.zeros(samples, bool)}
        seen = set(); draws = []; perhit = {}; brk_rolls_ = []; nhits = 0; counter_p = None; lim_ = int(tg.get('counter_after_hits') or 0)
        okm = np.ones(samples, bool); has_thr = False; mhp_ = max(1.0, float(tg.get('max_hp', 35000)))
        # Boss passives on the target's HP (Zan's boss notes): "revive_pct": 50 = revives once at 50% HP at the moment of death
        # (Necropolis Fallen Immortal; the rest of that swing is lost), "max_hp_cut": 30 = hits taken without the Soul Barrier
        # shrink its max HP by 30% of the damage (so the revive comes back smaller), "shield_pct": 10 = after the first swing
        # that hits it, a shield of 10% max HP soaks damage first (Steel Fortress Steel Will; taken once, the refresh is unknown).
        rev_ = float(tg.get('revive_pct') or 0) / 100; cut_ = float(tg.get('max_hp_cut') or 0) / 100; shp_ = float(tg.get('shield_pct') or 0) / 100
        revived_ = np.zeros(samples, bool); dealt_all_ = np.zeros(samples); shield_ = np.zeros(samples)
        # Steel Will's damage cut (-20% per buff) only once its buffs are up: from the first attack on, never with buff block first
        steel_n_ = float(tg.get('steel_will_buffs') or 0); steel_f_ = max(0.0, 1 - 0.2 * steel_n_); sbuf_ = np.zeros(samples, bool); bb_next_ = np.zeros(samples, bool)
        # bombs and continuous damage on the target: D[:, enemy, turns left - 1] = effects, enemy 0 is this target (the others only
        # matter for Groa's spread); bombs_ = [planted?, damage, enemy turns left, source row, damage with Brand, and both without the roll]. Their own random stream keeps
        # the rolls of the hits as they were.
        rngd_ = np.random.default_rng(seed + 1); names_ = [p_ for u_ in units for p_ in u_.passives]
        sath_ = 2.0 if any(p_['name'] in DOT_DOUBLE for p_ in names_) else 1.0
        spread_ = 0.0 if tg.get('boss') else max([_dot_spread(p_) for p_ in names_] or [0])
        pct_ = float(tg.get('dot_pct', DOT_PCT)) / 100 * sath_; ne_ = max(1, int(tg.get('count') or 1)) if spread_ else 1
        D = np.zeros((samples, ne_, 6), int); bombs_ = []; bomb_rows_ = []; dot_ = dict(ticks=0, expected=0.0, effects=[], spread=0.0, burst=0.0, double=sath_ > 1, blocked=False)
        immune_ = tg['dot_immune'] if tg.get('dot_immune') is not None else bool(tg.get('boss')) and ctx.content in DOT_IMMUNE_BOSS
        def soft_dmg(left, dealt): return hit_(left, dealt, attack=False)   # bombs and continuous damage are no attacks: no shield refresh, no hit counted
        def explode(left, which):
            go_ = [b_ for b_ in bombs_ if which(b_)]; bombs_[:] = [b_ for b_ in bombs_ if not any(b_ is g_ for g_ in go_)]
            for b_ in go_:
                d_ = np.where(b_[0] & (left > floor_), np.where(on['brand'], b_[4], b_[1]), 0.0)   # Brand counts when it goes off
                hit_s_ = d_ > 0
                if hit_s_.any(): b_[3]['damage'] = b_[5] + (b_[6] - b_[5]) * float(on['brand'][hit_s_].mean())   # without the +-3% roll
                b_[3]['expected'] += float(d_.mean()); b_[3]['after_turns'] = turns_[0]; left = soft_dmg(left, d_)
            return left
        turns_ = [0]
        def enemy_turn(left):
            """The target's turn starts: continuous damage ticks (shields soak it), then bombs count down and go off at 0."""
            turns_[0] += 1
            if bar_ > nhits - bar_from_: pct = 0.0     # Soul Barrier still up
            else: pct = pct_
            n_ = np.minimum(D.sum(2), DOT_CAP); mh_ = np.maximum(1.0, mhp_ - cut_ * dealt_all_); before = left
            if n_[:, 0].any():
                left = soft_dmg(left, n_[:, 0] * pct * mh_); dot_['ticks'] += 1; dot_['effects'].append(float(n_[:, 0].mean()))
            if spread_ and ne_ > 1:
                sp_ = spread_ * n_[:, 1:].sum(1) * pct * mhp_; left = soft_dmg(left, sp_); dot_['spread'] += float(sp_.mean())
            dot_['expected'] += float(np.mean(before - left))
            for b_ in bombs_: b_[2] -= 1
            left = explode(left, lambda b_: b_[2] <= 0)
            D[:, :, :-1] = D[:, :, 1:]; D[:, :, -1] = 0
            return left
        def leave_(left, u, fn, L, s, crits, glances, present=None, pulled=False):
            """What the skill leaves on the target after its hits: continuous damage, bombs, and what it sets off."""
            st = u.result['stats']; acc0 = float(np.ravel(st['acc'])[0]); res_ = float(tg.get('res', KILL_DEFAULT_RES)); nh = max(1, s.get('hits') or 1)
            here = np.ones(samples, bool) if present is None else present.astype(bool)
            def land(src, c, bonus=0): return c / 100 * (1 - max(0.15, (res_ - acc0 - bonus - L.get({1: 407, 2: 408, 3: 409}.get(s['slot'], 0), 0)) / 100))
            crit_gate = tg.get('debuff_needs_crit') and s['mult'] and not is_bomb(s)
            srcs_ = dot_sources(u, s, pulled); dot_['blocked'] |= bool(immune_ and srcs_)
            if not immune_:
                for src, r in srcs_:
                    rolls = nh if r['r'] == 'hits' else int(r['r']); p_ = land(src, r['c']); had = (D[:, 0].sum(1) > 0) | on['def_break'] | on['brand']
                    for j in range(rolls):
                        h_ = min(j, nh - 1); ok_ = here & (rngd_.random(samples) < p_)
                        if s['mult'] and not is_bomb(s):
                            # one roll for the whole attack: a crit-only effect needs any of its hits to crit
                            cr_ = crits[:, h_] if rolls > 1 else crits.any(1)
                            ok_ &= ~glances[:, h_] & (cr_ if r.get('crit') or crit_gate else True)
                        elif r.get('crit'): continue
                        if r.get('need'): ok_ &= had
                        k_ = r['n'] * ok_ + (ok_ & (D[:, 0].sum(1) > 0) if r.get('again') else 0)
                        D[:, 0, min(5, int(r['t']) - 1)] += k_
                        if s.get('aoe'):
                            for e_ in range(1, ne_): D[:, e_, min(5, int(r['t']) - 1)] += r['n'] * (rngd_.random(samples) < p_)
                over_ = D[:, 0].sum(1) > DOT_CAP   # no room for more than 10 harmful effects: the later ones don't land
                while over_.any():
                    i_ = np.argmax(D[over_, 0] > 0, 1); w_ = np.flatnonzero(over_); D[w_, 0, i_] -= 1; over_ = D[:, 0].sum(1) > DOT_CAP
            if s['mult'] and not is_bomb(s) and any(p_.get('c2u') in BOMB_TRIGGER_PASSIVE for p_ in u.passives): left = explode(left, lambda b_: True)   # before its own bomb goes on
            for src in [s] + [p_ for p_ in u.passives if s['mult'] and not is_bomb(s)]:
                # an AoE trigger passive and the like keep their own rate; a bomb on a hit needs that hit not to glance
                for c_, t_ in bombs_of(src):
                    known_ = is_bomb(src) and src['mult'] or src.get('bomb_mult')
                    p_ = land(src, c_, BOMB_ACC.get(src.get('c2u'), 0)); ok_ = here & (rngd_.random(samples) < p_)
                    if not is_bomb(src) and s['mult']: ok_ &= ~glances[:, -1] & (crits.any(1) if crit_gate else True)
                    dmg_, dbr_ = (float(np.ravel(fn.bomb(st, src, dict(tg, brand=x_, hp=float(np.clip(left.mean() / mhp_, 0, 1)))))[0]) if known_ else 0.0 for x_ in (False, True))
                    b_row = dict(unit=u.name, skill=src['slot'], skill_name=src['name'], chance=float(ok_.mean()), damage=dmg_, expected=0.0, fuse=t_, known=bool(known_))
                    bomb_rows_.append(b_row)
                    roll_ = rngd_.triangular(1 - DAMAGE_ROLL, 1.0, 1 + DAMAGE_ROLL, samples) if DAMAGE_ROLL > 0 else 1.0
                    bombs_.append([ok_, dmg_ * roll_, t_, b_row, dbr_ * roll_, dmg_, dbr_])
            bu_ = DOT_BURST.get(s.get('c2u'))
            if bu_ and D[:, 0].any() and not (bu_ == 'keep' and tg.get('boss')):
                n_ = (D[:, 0] * (np.arange(6) + 1)).sum(1) if bu_ == 'use' else D[:, 0].sum(1)   # turns paid out at once
                x_ = n_ * (pct_ if bu_ != 'keep' else pct_ / sath_) * mhp_ * here; left = soft_dmg(left, x_); dot_['burst'] += float(x_.mean())
                if bu_ == 'use': D[here, 0] = 0
                elif bu_ == 'turn': D[here, 0, :-1] = D[here, 0, 1:]; D[here, 0, -1] = 0
            if s.get('c2u') in BOMB_TRIGGER: left = explode(left, lambda b_: True)
            return left
        def hit_(left, dealt, attack=True):
            if shp_:
                soak_ = np.minimum(shield_, dealt); shield_[:] = shield_ - soak_; dealt = dealt - soak_
            dealt_all_[:] = dealt_all_ + dealt; left = left - dealt
            if rev_:
                d_ = (left <= floor_) & ~revived_ & okm
                if d_.any():
                    left = np.where(d_, rev_ * np.maximum(1.0, mhp_ - cut_ * dealt_all_), left); revived_[:] = revived_ | d_
            # Steel Will (Zan 2026-12-23): after every attack it takes, the boss gets its shield back and keeps its buffs, unless
            # buff block is on it ("buff_block" debuff, as for DEF break: on only as often as it lands, from its source's move)
            if (shp_ or steel_n_) and attack:
                up_ = (left > floor_) & ~(on['buff_block'] | bb_next_)   # a block landed by this attack already stops the refresh
                if shp_: shield_[:] = np.where(up_, shp_ * mhp_, shield_)
                sbuf_[:] = sbuf_ | up_
            return left
        # "need_pct": 50 = the listed hits must take that share of the target's MAX HP, not kill it (Zan 2026-12-20: a raid
        # team is judged on taking the boss to 50% almost at once). The damage rules still see the target's real HP.
        tg['_effects'] = int(c.get('effects_on_target') or 0)
        npct_ = c.get('need_pct'); npct_ = None if npct_ in (None, '', 100) else max(0.0, min(100.0, float(npct_)))
        goal_ = hp0 if npct_ is None else min(hp0, npct_ / 100 * mhp_); floor_ = hp0 - goal_
        # several units may be listed as the source of the same debuff (Zan 2026-12-20, e.g. Sabrina / Shaina teams): it is
        # on if any of them landed it. Each source counts only for the hits after its own move ("_from", see optimise).
        atl_ = [(str(a_.get('unit', '')).lower(), a_.get('skill')) for a_ in c.get('attackers') or []]
        wl_ = {(str(w_.get('unit', '')).lower(), w_.get('skill', 1)): j_ for j_, a_ in reversed(list(enumerate(c.get('attackers') or []))) for w_ in a_.get('with') or []}
        for d in c.get('debuffs') or []:
            eff = d.get('effect'); u, fn, L = built(d.get('unit'))
            if eff not in DEBUFF_EFFECT: err = f"unknown debuff '{eff}'"; break
            if not u: err = f"{d.get('unit')} has no build"; break
            s = u.skill(d.get('skill'))
            if not s: err = f"{u.name} has no skill {d.get('skill')}"; break
            data_rate = max([e[1] for e in s['eff'] if e[0] == DEBUFF_EFFECT[eff]]
                            # a passive that adds the debuff to the unit's attacks (Shaina's Precision) makes every damaging skill a source
                            + ([e[1] for ps_ in u.passives for e in ps_['eff'] if e[0] == DEBUFF_EFFECT[eff]] if s['mult'] else []) or [0])
            known = data_rate > 0 or d.get('rate') is not None
            rate = float(d['rate']) if d.get('rate') is not None else (min(100.0, data_rate + skill_ups(s)[1]) if data_rate > 0 else 100.0)
            st = u.result['stats']
            acc = float(np.ravel(st['acc'])[0]) + L.get({1: 407, 2: 408, 3: 409}.get(s['slot'], 0), 0)
            resist = max(0.15, (float(tg.get('res', KILL_DEFAULT_RES)) - acc) / 100)
            pg = fn.hit_probs(st, s, tg)[1] if s['mult'] else 0.0
            frm = d.get('_from'); late = d.get('_late')
            if frm is None and not late:      # no simulated order: a debuff from one of the listed hits counts from the next hit on
                k_ = (u.name.lower(), s['slot'])
                frm = atl_.index(k_) + 1 if k_ in atl_ else wl_[k_] + 1 if k_ in wl_ else 0
                if atl_ and frm >= len(atl_) and not max(1, s.get('hits') or 1) > 1: late = 'comes from the last listed hit'
            p = 0.0 if late else rate / 100 * (1 - resist) * (1 - pg)
            # Spiritual Realm 'Ancient Crystal Orb': the boss and crystals resist harmful effects on non-crit hits, so a debuff
            # from a damaging skill lands only on a crit (target "debuff_needs_crit": true; skills that deal no damage are left as they are)
            pcr_ = fn.hit_probs(st, s, tg)[0] if s['mult'] and tg.get('debuff_needs_crit') else 1.0
            p = p * pcr_
            if eff not in seen: on[eff] = np.zeros(samples, bool); seen.add(eff)   # a listed debuff replaces the given state
            # a debuff that a passive adds to the unit's attacks rolls on EACH hit (Zan 2026-12-11: Shaina), and can start
            # between the hits of that skill: the hits after the one that landed it already get it
            # A debuff that is the skill's own effect on a multi-hit skill rolls ONCE, on the first hit, and the skill's later
            # hits already get it (Zan 2026-12-24: Sabrina S2's DEF break lands after hit 1, so hits 2 and 3 do broken-DEF
            # damage; applied to every multi-hit skill's own debuff, my generalisation). perhit maps the attacker position
            # of each swing of the source to its per-hit landing matrix, so every swing (the first, a team-up) gets it mid-swing.
            nh_ = max(1, s.get('hits') or 1); pk_ = (u.name.lower(), s['slot'], eff)
            each_ = min(nh_, PER_HIT_BRAND.get(s.get('c2u'), 0)) if eff == 'brand' else 0   # its text rolls on each of these hits
            per_hit_ = nh_ > 1 and not late and (each_ > 0 or not any(e[0] == DEBUFF_EFFECT[eff] for e in s['eff'])) and d.get('rate') is None
            once_ = nh_ > 1 and not late and not per_hit_
            p_hit_ = p
            def mat_():
                if per_hit_: return (rng.random((samples, nh_)) < p_hit_) & (np.arange(nh_) < (each_ or nh_))
                M_ = np.zeros((samples, nh_), bool); M_[:, 0] = rng.random(samples) < p_hit_; return M_
            if per_hit_ or once_:
                D_ = mat_(); dr0_ = D_.any(1)
                if per_hit_: p = 1 - (1 - p) ** (each_ or nh_)
            else: dr0_ = rng.random(samples) < p
            draws.append((eff, set(d['_hits']) if d.get('_hits') is not None else frm or 0, dr0_))
            # every LATER swing of the same source in this kill rolls again (Zan 2026-12-23: Shaina breaks on her own S1 and
            # again when she swings with Sabrina's team-up; a later roll changes the damage of the hits after it). The first
            # roll above covers the source's first move; each swing at or after the first hit it counts for is an extra roll
            # that counts for the hits after that swing.
            occ_ = []; dn_l = str(d.get('unit', '')).lower()
            for j_, a_ in enumerate(c.get('attackers') or []):
                if str(a_.get('unit', '')).lower() == dn_l and (d.get('_any') or a_.get('skill') == s['slot']): occ_.append(j_)
                elif any(str(w_.get('unit', '')).lower() == dn_l and (d.get('_any') or w_.get('skill', 1) == s['slot']) for w_ in a_.get('with') or []): occ_.append(j_)
            f0_ = (min(d['_hits']) if d.get('_hits') else None) if d.get('_hits') is not None else frm
            extra_ = [] if late or f0_ is None else [j_ for j_ in occ_ if j_ >= f0_ and (j_ + 1 < len(atl_) or per_hit_ or once_)]
            # the listed swing that is the source's first roll: its last swing before the first hit the roll counts for
            src_pos_ = None if late else max([j_ for j_ in occ_ if f0_ is None or j_ < f0_], default=None)
            def pk_at_(j_):   # key of the source's swing at position j_ (a source that breaks on any skill: the skill it uses there)
                a_ = (c.get('attackers') or [])[j_]
                if str(a_.get('unit', '')).lower() == dn_l: return (dn_l, a_.get('skill'), eff)
                return next(((dn_l, w_.get('skill', 1), eff) for w_ in a_.get('with') or [] if str(w_.get('unit', '')).lower() == dn_l), pk_)
            if (per_hit_ or once_) and src_pos_ is not None: perhit.setdefault(pk_at_(src_pos_), {})[src_pos_] = D_
            if eff == 'def_break' and not late and f0_ is not None: brk_rolls_.append((f0_, dr0_, f"{u.name}{'' if d.get('_any') else ' S' + str(s['slot'])}"))
            for j_ in extra_:
                if per_hit_ or once_: Dx_ = mat_(); perhit.setdefault(pk_at_(j_), {})[j_] = Dx_; drx_ = Dx_.any(1)
                else: drx_ = rng.random(samples) < p
                draws.append((eff, {k_ for k_ in (d['_hits'] if d.get('_hits') is not None else range(len(atl_))) if k_ > j_}, drx_))
                dr0_ = dr0_ | drx_
            p_each = p; p = float(dr0_.mean()) if extra_ else p
            debs.append(dict(unit=u.name, skill=s['slot'], skill_name=s['name'], effect=eff, rate=rate, rate_known=known, acc=acc,
                             resist=resist, glance_chance=pg, needs_crit=pcr_ if tg.get('debuff_needs_crit') and s['mult'] else None, chance=p, chance_each=p_each, swings=1 + len(extra_), late=late, from_hit=(frm or 0) + 1, auto=bool(d.get('_auto')), own=bool(d.get('_own')), any_skill=bool(d.get('_any')),
                             order_assumed=bool(d.get('_from') is None and not d.get('_late') and d.get('_hits') is None and (u.name.lower(), s['slot']) not in atl_ and (u.name.lower(), s['slot']) not in wl_)))
        followed_ = {}   # monster -> how many of its own attacks had been made when its passive attack last came (FOLLOW_UP)
        own_hits_ = lambda u_, f_: sum(1 for x_ in parts if x_['unit'] == u_.name and x_['skill'] in f_['after'] and not x_.get('team_up_of'))
        for ai_, a in enumerate([] if err else c.get('attackers') or []):
            for eff_ in seen:
                on[eff_] = np.zeros(samples, bool)
                for e2_, f2_, dr_ in draws:
                    if e2_ == eff_ and (ai_ in f2_ if isinstance(f2_, set) else f2_ <= ai_): on[eff_] = on[eff_] | dr_
            bb_next_[:] = False
            for e2_, f2_, dr_ in draws:
                if e2_ == 'buff_block' and ((ai_ + 1) in f2_ if isinstance(f2_, set) else f2_ <= ai_ + 1): bb_next_[:] = bb_next_ | dr_
            u, fn, L = built(a.get('unit'), a.get('_drop') or (), a.get('_add') or ())   # "_drop": team buffs not up in time, "_add": buffs given to this unit alone (see time_buffs)
            if not u: err = f"{a.get('unit')} has no build"; break
            s = u.skill(a.get('skill'))
            if not plan_skill(s): err = f"{u.name} skill {a.get('skill')} deals no damage"; break
            share = float(np.clip(left.mean() / max(1.0, float(tg.get('max_hp', 35000))), 0, 1))
            if a.get('_bar_reset'): bar_from_ = nhits
            if bar_: tg = dict(tg, barrier_hits=max(0, bar_ - (nhits - bar_from_)))   # one barrier for the whole team's hits
            if moves_twice(u): tg = dict(tg, unhit=bool(a.get('_unhit', any(str(x_.get('unit', '')).lower() == u.name.lower() for x_ in c['attackers'][:ai_]) or u.spec.get('first_turn_bonus'))))
            def swing(u, fn, s, co, present=None, lead=None):
                st = u.result['stats']; hits = max(1, s.get('hits') or 1); tab = {}; pc = pg = 0.0
                log_[0] = np.zeros((samples, hits), bool); log_[1] = np.zeros((samples, hits), bool)   # which hits crit and which glance
                if is_bomb(s) or not s['mult']:   # plants a bomb or leaves continuous damage, no hit of its own
                    return np.zeros(samples), dict(unit=u.name, skill=s['slot'], skill_name=s['name'], crit=0.0, noncrit=0.0, crit_chance=0.0, glance_chance=0.0, expected=0.0, effects_bonus=1.0, no_hit=True)
                for brk in (False, True):
                    for brd in (False, True):
                        tga = dict(tg, hp=share, def_break=brk, brand=brd, steel_will_buffs=0)
                        tab[(brk, brd)] = (float(np.ravel(fn.damage(st, [s], hit='crit', tg=tga, coop=co, lead=lead))[0]),
                                           float(np.ravel(fn.damage(st, [s], hit='noncrit', tg=tga, coop=co, lead=lead))[0])) + tuple(fn.hit_probs(st, s, tga)) \
                                          + (float(np.ravel(fn.damage(st, [s], hit='ad', tg=tga, coop=co, lead=lead))[0]),)
                dealt = np.zeros(samples); cmax = nmax = 0.0; stv_ = np.where(sbuf_, steel_f_, 1.0) if steel_n_ else 1.0
                for h in range(hits):
                    st_ = {e_: on[e_] for e_ in ('def_break', 'brand')}
                    for e_ in ('def_break', 'brand'):
                        D_ = perhit.get((u.name.lower(), s['slot'], e_), {}).get(ai_)
                        if D_ is not None and h and D_.shape[1] == hits: st_[e_] = st_[e_] | D_[:, :h].any(1)
                    dc = np.zeros(samples); dn = np.zeros(samples); pcv = np.zeros(samples); pgv = np.zeros(samples); da = np.zeros(samples)
                    for (brk, brd), (c_, n_, pc_, pg_, a_) in tab.items():
                        m_ = (st_['def_break'] == brk) & (st_['brand'] == brd)
                        if m_.any(): dc[m_] = c_ - a_; dn[m_] = n_ - a_; da[m_] = a_; pcv[m_] = pc_; pgv[m_] = pg_; pc, pg = pc_, pg_; cmax = max(cmax, c_); nmax = max(nmax, n_)
                    glance = rng.random(samples) < pgv; crit = (~glance) & (rng.random(samples) < pcv); log_[0][:, h] = crit; log_[1][:, h] = glance
                    # artifact additional damage can't crit and has no +-3% roll (Mozes, 2026-04-16); a glance is still taken to cut it
                    one = np.where(glance, 0.7, 1.0) * (np.where(crit, dc, dn) * (rng.triangular(1 - DAMAGE_ROLL, 1.0, 1 + DAMAGE_ROLL, samples) if DAMAGE_ROLL > 0 else 1.0) + da) / hits
                    dealt += one * stv_
                if present is not None: dealt = dealt * present
                # "effects_on_target": harmful effects on the target when the hits land (Kro, Brandia, Xiao Lin, Naomi ...)
                eb_ = debuff_bonus(u, s, int(c.get('effects_on_target') or 0))
                if eb_ != 1.0: dealt = dealt * eb_; cmax *= eb_; nmax *= eb_
                return dealt, dict(unit=u.name, skill=s['slot'], skill_name=s['name'], crit=cmax, noncrit=nmax, crit_chance=pc, glance_chance=pg, expected=float(dealt.mean()), effects_bonus=eb_)
            log_ = [None, None]
            dealt, part = swing(u, fn, s, bool(a.get('coop')), lead=False if a.get('with') == [] else None); real_ = not part.get('no_hit')
            if real_: left = hit_(left, dealt)
            left = leave_(left, u, fn, L, s, *log_)
            # Fend Off (Giants boss, Zan 2026-12-11): the boss counterattacks everyone right after the 7th hit it takes; every
            # hit of a multi-hit skill counts. Flag the plan when the target is still alive once that hit has landed.
            nhits += max(1, s.get('hits') or 1) if real_ else 0
            if lim_ and counter_p is None and nhits >= lim_: counter_p = float((left > 0).mean())
            part['buffs_missing'] = a.get('_drop_why') or []; parts.append(part)
            # a passive attack that comes right after this one and hits every enemy, this one included (Teshar's Tempest). Ready at
            # the start of a wave; without a kill in between, again once its cooldown has passed.
            fo_ = u.follow
            if fo_ and s['slot'] in fo_['after'] and (u.name not in followed_ or own_hits_(u, fo_) - followed_[u.name] >= fo_['every']):
                followed_[u.name] = own_hits_(u, fo_)
                if bar_: tg = dict(tg, barrier_hits=max(0, bar_ - (nhits - bar_from_)))
                share = float(np.clip(left.mean() / max(1.0, float(tg.get('max_hp', 35000))), 0, 1))
                dealt, fp_ = swing(u, fn, fo_, False); left = hit_(left, dealt)
                nhits += max(1, fo_.get('hits') or 1)
                if lim_ and counter_p is None and nhits >= lim_: counter_p = float((left > 0).mean())
                fp_.update(buffs_missing=[], follow_up=True); parts.append(fp_)
            # team-up: allies that swing with this hit ("with": [{"unit", "skill": 1}], "pulls": how many of them are pulled,
            # default all). With fewer pulls than allies the pick is random; "_weakest" (set by the worst-case pass) pulls
            # the weakest ones instead. Their hits are co-op attacks (artifact line 225).
            # (a filled-in partner that got no build is left out)
            wl = [w for w in a.get('with') or [] if not w.get('_auto') or built(w.get('unit'))[0]]
            if wl:
                sw_ = []
                for w in wl:
                    wu, wfn, wL_ = built(w.get('unit'))
                    if not wu: err = f"{w.get('unit')} has no build"; break
                    ws = wu.skill(w.get('skill', 1))
                    if not ws or not ws['mult']: err = f"{wu.name} skill {w.get('skill', 1)} deals no damage"; break
                    sw_.append((wu, wfn, ws, wL_))
                if err: break
                n_ = len(sw_)
                if a.get('_calls') and a.get('pulls') is None: a['pulls'] = team_up_pulls(u, s)   # by the finished build's DEF
                k_ = int(min(n_, max(0, a.get('pulls', n_) if a.get('pulls') is not None else n_)))
                if k_ >= n_: pres = np.ones((samples, n_), bool)
                elif a.get('_weakest') is not None: pres = np.zeros((samples, n_), bool); pres[:, list(a['_weakest'])] = True
                else: pres = np.argsort(np.argsort(rng.random((samples, n_)), 1), 1) < k_
                for j_, (wu, wfn, ws, wL_) in enumerate(sw_):
                    if bar_: tg = dict(tg, barrier_hits=max(0, bar_ - (nhits - bar_from_)))
                    full_, wp = swing(wu, wfn, ws, True); dealt = full_ * pres[:, j_]; left = leave_(hit_(left, dealt), wu, wfn, wL_, ws, *log_, present=pres[:, j_], pulled=True)
                    nhits += max(1, ws.get('hits') or 1)
                    if lim_ and counter_p is None and nhits >= lim_: counter_p = float((left > 0).mean())
                    wp.update(expected=float(dealt.mean()), full=float(full_.mean()), team_up_of=u.name, team_up_auto=bool(wl[j_].get('_auto')), pull_chance=float(pres[:, j_].mean()), buffs_missing=[]); parts.append(wp)
                if k_ < n_: a['_random'] = (k_, n_)
            # threshold (Zan 2026-12-20: one AoE must drop the wave below 30% so that another AoE finishes; the project
            # rule is that the first AoE takes over 70% of each enemy's HP): "leave_under": 30 on a hit = after it, and
            # the allies that swing with it, the target must be at or under 30% of its max HP. A run where it is not
            # counts as failed, whatever the later hits do.
            if a.get('leave_under') is not None:
                lu_ = float(a['leave_under']); m_ = left <= lu_ / 100 * mhp_; okm &= m_; has_thr = True
                sh_ = np.maximum(left, 0) / mhp_
                part.update(leave_under=lu_, leave_chance=float(m_.mean()), left_share=float(sh_.mean()), left_share_unlucky=float(np.percentile(sh_, 99)),
                            leave_needs=float(hp0 - lu_ / 100 * mhp_))
            # the target's own turns before the next planned hit: "enemy_turns" on the hit, else counted from the simulated order
            for _ in range(max(0, min(20, int(a['enemy_turns'] if a.get('enemy_turns') is not None else a.get('_enemy_turns') or 0)))): left = enemy_turn(left)
        if err: out.append(dict(name=c.get('name', ''), error=err, chance=0.0, need=goal_)); total = 0.0; continue
        dmg = dealt_all_ if (rev_ or shp_) else hp0 - left; p = float(((left <= floor_) & okm).mean())
        if bar_: tg = dict(tg, barrier_hits=bar_)
        row = dict(name=c.get('name', ''), need=goal_, chance=p, expected=float(dmg.mean()), low=float(np.percentile(dmg, 1)),
                   parts=parts, debuffs=debs, target=tg, hits=nhits)
        if turns_[0] or bomb_rows_: row['target_turns'] = turns_[0]
        if bomb_rows_: row['bombs'] = [dict(b_, off='after_turns' in b_) for b_ in bomb_rows_]
        if dot_['ticks'] or dot_['spread'] or dot_['burst']: row['dots'] = dot_
        elif dot_['blocked']: row['dots_blocked'] = True
        elif D[:, 0].any(): row['dots_left'] = float(D[:, 0].sum(1).mean())   # left on the target with no turn to tick on
        # the enemy survives the planned hits: it gets a turn before the team can finish it (Zan 2026-12-23: in Dragons that
        # is usually a slower run, not a lost one; in Giant's Keep a crystal turn loses the run). How much HP it keeps then,
        # and how the first DEF break decides it: the chance of the kill when that first roll lands and when it misses.
        kill_ = (left <= floor_) & okm; surv_ = ~kill_
        if surv_.any():
            sh_ = np.maximum(left[surv_], 0) / mhp_
            row.update(enemy_turn=float(surv_.mean()), left_when_alive=float(np.median(sh_)), left_when_alive_p90=float(np.percentile(sh_, 90)))
        else: row.update(enemy_turn=0.0)
        if brk_rolls_:
            f0b_, d0b_, nmb_ = min(brk_rolls_, key=lambda x: x[0])
            if 0 < d0b_.mean() < 1:
                row['first_break'] = dict(source=nmb_, lands=float(d0b_.mean()), kill_if_lands=float(kill_[d0b_].mean()), kill_if_misses=float(kill_[~d0b_].mean()))
        if c.get('_brk_unplanned'): row['def_break_unplanned'] = list(c['_brk_unplanned'])
        if c.get('_brk_assumed') and 'def_break' not in seen and bool(tg.get('def_break')): row['def_break_assumed'] = c['_brk_assumed']
        if lim_: row.update(counter_after_hits=lim_, counter_chance=counter_p or 0.0)
        if rev_: row.update(revive_pct=rev_ * 100, revived=float(revived_.mean()))
        if counter_el_: row.update(counter_element=counter_el_)
        if shp_: row.update(shield_pct=shp_ * 100)
        if has_thr: row.update(chance_damage_only=float((left <= floor_).mean()))
        if npct_ is not None: row.update(need_pct=npct_, share=float(dmg.mean() / mhp_), share_low=float(np.percentile(dmg, 1) / mhp_))
        # random pulls are judged in the worst case, never on averages (rule 2.14): rerun with the weakest allies pulled
        if any(a_.get('_random') for a_ in c.get('attackers') or []) and not c.get('_worst_pass'):
            c2 = json.loads(json.dumps({k_: v_ for k_, v_ in c.items()})); c2['_worst_pass'] = True
            for a_, a2_ in zip(c['attackers'], c2['attackers']):
                if a_.get('_random'):
                    k_, n_ = a_['_random']
                    mine_ = [p_ for p_ in parts if p_.get('team_up_of') == str(byname[str(a_['unit']).lower()].name)][:n_]
                    a2_['_weakest'] = sorted(range(len(mine_)), key=lambda i_: mine_[i_]['full'])[:k_]
                a2_.pop('_random', None)
            w_ = kill_checks(units, ctx, [c2], samples, seed)[0][0]
            row.update(chance_avg=p, chance=w_['chance'], worst=dict(chance=w_['chance'], expected=w_['expected'], low=w_['low'],
                       pulled=[p_['unit'] for p_ in w_['parts'] if p_.get('team_up_of') and p_.get('pull_chance')]))
            p = w_['chance']
        out.append(row)
        total *= p
    return out, (total if checks else None)

# ---------------------------------------------------------------- debuff landing odds (any content)
# Harmful effects that immunity (the Will set at battle start, or an Immunity buff) blocks until it is removed.
IMMUNITY_BLOCKS = {'Stun', 'Freeze', 'Sleep', 'Decrease DEF', 'Decrease ATK', 'Decrease ATK SPD', 'Increase Glancing Hit Chance',
                   'Brand', 'Silence', 'Provoke', 'Continuous DMG', 'Bomb', 'Unrecoverable', 'Beneficial Effects Blocked', 'Oblivion'}
# Resistable effects that immunity does not block (this tool's reading of the game; not confirmed by Zan).
NOT_BLOCKED = {'Decrease ATB', 'Absorb ATB', 'Increase Cooltime'}
STRIPS = {'Remove Buff', 'Steal Buff'}

def debuff_odds(units, ctx, plan):
    """Chance that each harmful effect of an opening sequence lands on one enemy (Zan 2026-12-20: for every kind of team).
    plan: {"enemy": {"res": 40, "element": null, "immunity": true}, "moves": [{"unit": "Galleon", "skill": 3}, ...]}
    moves are in the order they happen; left out = every built unit, fastest first, using its highest skill with such an
    effect. Per effect: skill rate (data rate + Effect Rate skill-ups; 100 when the data has none) x (1 - resist), resist =
    max(15%, enemy RES - ACC with the skill's artifact accuracy line). A glancing hit of a damaging skill stops debuffs and
    attack bar reduction, never a strip (project rules). Immunity ("immunity": true = Will on the enemy, still up because
    the enemy has not moved) blocks the IMMUNITY_BLOCKS effects until a strip lands; the chance it is still up is carried
    from move to move, and effects of one skill apply in the order the skill data lists them."""
    en = dict(res=DEBUFF_DEFAULT_RES, element=None, immunity=False); en.update(plan.get('enemy') or {})
    tg = dict(ctx.target, element=en.get('element') or None)
    byname = {u.name.lower(): u for u in units}
    moves = plan.get('moves') or []
    wanted = IMMUNITY_BLOCKS | NOT_BLOCKED | STRIPS
    if not moves:
        od_ = plan.get('_order') or []    # the simulated turn order, when the team asked for one
        for u in sorted([u for u in units if u.result and u.result.get('runes')], key=lambda u: (od_.index(u.name) if u.name in od_ else 99, -u.result['spd'])):
            sk = [s for s in u.skills if any(e[0] in wanted for e in s['eff'])]
            if sk: moves.append({'unit': u.name, 'skill': max(s['slot'] for s in sk)})
    p_imm = 1.0 if en.get('immunity') else 0.0; out = []
    for mv in moves:
        u = byname.get(str(mv.get('unit', '')).lower()); r = u.result if u else None
        if not r or not r.get('runes'): out.append(dict(unit=mv.get('unit'), error='no build')); continue
        s = u.skill(mv.get('skill'))
        if not s: out.append(dict(unit=u.name, error=f"no skill {mv.get('skill')}")); continue
        f, L = art_flat(r['arts'])
        fn = make_fn(u, ctx, L, f, r.get('ts') or {}, set(r['buffs']), 0, 10_000, relic=r.get('relic'))
        st = r['stats']; acc = float(np.ravel(st['acc'])[0]) + L.get({1: 407, 2: 408, 3: 409}.get(s['slot'], 0), 0)
        resist = max(0.15, (float(en.get('res', DEBUFF_DEFAULT_RES)) - acc) / 100)
        pg = fn.hit_probs(st, s, tg)[1] if s['mult'] else 0.0
        effs = []
        for e in s['eff']:
            if e[0] not in wanted: continue
            known = e[1] > 0; rate = min(100.0, e[1] + skill_ups(s)[1]) if known else 100.0
            base = rate / 100 * (1 - resist)
            if e[0] in STRIPS:
                p = base; before = p_imm; p_imm = p_imm * (1 - p)
                effs.append(dict(effect=e[0], rate=rate, rate_known=known, chance=p, strip=True, immunity_before=before, immunity_after=p_imm))
            else:
                blocked = p_imm if e[0] in IMMUNITY_BLOCKS else 0.0
                ncr_ = fn.hit_probs(st, s, tg)[0] if s['mult'] and en.get('debuff_needs_crit') else 1.0   # Spiritual Realm orb
                effs.append(dict(effect=e[0], rate=rate, rate_known=known, chance=base * (1 - pg) * (1 - blocked) * ncr_, blocked=blocked,
                                 turns=e[2] if e[0] in IMMUNITY_BLOCKS else None, aoe=bool(e[3])))
        out.append(dict(unit=u.name, skill=s['slot'], skill_name=s['name'], acc=acc, resist=resist, glance_chance=pg, effects=effs,
                        immunity_left=p_imm))
    return dict(enemy=en, moves=out)

# ---------------------------------------------------------------- main optimisation
# grind ranges by pool and grade (same table as sw_review.py), stat code -> (low, high)
GRIND_RANGE = {
    'reg': {'hero': {1: (230, 450), 2: (4, 7), 3: (12, 22), 4: (4, 7), 5: (12, 22), 6: (4, 7), 8: (3, 4)},
            'legend': {1: (430, 550), 2: (5, 10), 3: (18, 30), 4: (5, 10), 5: (18, 30), 6: (5, 10), 8: (4, 5)}},
    'anc': {'hero': {1: (230, 510), 2: (4, 9), 3: (12, 26), 4: (4, 9), 5: (12, 26), 6: (4, 9), 8: (3, 5)},
            'legend': {1: (430, 610), 2: (5, 12), 3: (18, 34), 4: (5, 12), 5: (18, 34), 6: (5, 12), 8: (4, 6)}},
}
# Skills whose damage grows with the harmful effects on the target (SWARFARM effect "Debuff Bonus Damage", quantity = %).
# Most add the % for EACH effect (Kro, Brandia, Xiao Lin, Naomi); the units below add it once when the target has any.
# Lucien, Jarrett and Dhalsim need one specific debuff, so they are left out.
HIT_GROWTH = {('Baleygr', 3): 0.10}   # (monster, skill slot): each later hit adds this share of the first hit
DEBUFF_BONUS_ONCE = {'Arang', 'Asima', 'Tesarion', 'Manannan', 'Tosi', 'Sige'}
DEBUFF_BONUS_SKIP = {'Lucien', 'Jarrett', 'DHALSIM'}
def debuff_bonus(unit, s, n):
    """Damage factor of skill s for n harmful effects on the target: the skill's own line plus the unit's passives."""
    if not n or unit.name in DEBUFF_BONUS_SKIP: return 1.0
    q = sum(float(e[2] or 0) for sk_ in [s] + [x_ for x_ in unit.m['skills'] if x_.get('passive') and x_.get('slot') != s.get('slot')] for e in sk_.get('eff') or [] if e[0] == 'Debuff Bonus Damage')
    return 1.0 + q / 100 * (1 if unit.name in DEBUFF_BONUS_ONCE else n)

def _gem_row(hp, pct, flat, spd, cr, cd, ra):
    return {1: hp, 2: pct, 3: flat, 4: pct, 5: flat, 6: pct, 8: spd, 9: cr, 10: cd, 11: ra, 12: ra}
# Enchanted gem ranges (Zan 2026-12-20: the regular table is the game wiki's, the ancient one Zan's list).
GEM_RANGE = {
    'reg': {'magic': _gem_row((130, 220), (3, 7), (10, 16), (2, 4), (2, 4), (3, 5), (3, 6)),
            'rare': _gem_row((200, 310), (5, 9), (15, 23), (3, 6), (3, 5), (4, 6), (5, 8)),
            'hero': _gem_row((290, 420), (7, 11), (20, 30), (5, 8), (4, 7), (5, 8), (6, 9)),
            'legend': _gem_row((400, 580), (9, 13), (28, 40), (7, 10), (6, 9), (7, 10), (8, 11))},
    'anc': {'common': _gem_row((100, 210), (2, 6), (8, 16), (1, 4), (1, 4), (2, 6), (2, 6)),
            'magic': _gem_row((130, 280), (3, 9), (10, 20), (2, 5), (2, 5), (3, 7), (3, 8)),
            'rare': _gem_row((200, 370), (5, 11), (15, 27), (3, 7), (3, 6), (4, 8), (5, 10)),
            'hero': _gem_row((290, 480), (7, 13), (20, 34), (5, 9), (4, 8), (5, 10), (6, 11)),
            'legend': _gem_row((400, 640), (9, 15), (28, 44), (7, 11), (6, 10), (7, 12), (8, 13))},
}
GEM_GRADES = ['common', 'magic', 'rare', 'hero', 'legend']
def held_gems(D):
    """Enchanted gems in the export: {(pool 'reg'|'anc', set id (99 = any set), stat): best grade held}.
    craft_type 1 = gem, 3 = Immemorial gem (any set), 5 = ancient gem."""
    held = {}
    for c in D.get('rune_craft_item_list', []) or []:
        if c.get('amount', 0) <= 0: continue
        t_, cid = c['craft_type'], c['craft_type_id']
        g_ = cid % 10
        if t_ not in (1, 3, 5) or not 1 <= g_ <= 5: continue
        pool = 'anc' if t_ == 5 else 'reg'; grade = GEM_GRADES[g_ - 1]
        if grade not in GEM_RANGE[pool]: continue
        key = (pool, cid // 10000, (cid // 100) % 100)
        if key not in held or GEM_GRADES.index(grade) > GEM_GRADES.index(held[key]): held[key] = grade
    return held

def held_grinds(D):
    """Grindstones in the export: {(pool 'reg'|'anc', set id (99 = any set), stat): best grade held ('hero'|'legend')}."""
    held = {}
    for c in D.get('rune_craft_item_list', []) or []:
        if c.get('amount', 0) <= 0: continue
        t_, cid = c['craft_type'], c['craft_type_id']
        grade = {4: 'hero', 5: 'legend', 14: 'hero', 15: 'legend'}.get(cid % 100)
        if not grade or t_ not in (2, 4, 6): continue
        key = ('anc' if t_ == 6 else 'reg', cid // 10000, (cid // 100) % 100)
        if held.get(key) != 'legend': held[key] = grade
    return held

def with_standing(team):
    """Standing calls (Zan 2026-12-20: per-monster calls that had to be retyped each time): merges team["standing"]
    under each unit's own settings. Returns a new team; team["_standing"] lists who got one."""
    calls = team.get('standing')
    if not calls or team.get('_standing') is not None: return team
    low = {str(k).lower(): v for k, v in calls.items()}; content = str(team.get('content', '')).lower(); got = []
    def merge(s):
        nm = str(s.get('name', '')).lower(); out = {}
        for key in (nm, f"{nm}|{content}"):
            for k, v in (low.get(key) or {}).items():
                out[k] = dict(out.get(k) or {}, **v) if isinstance(v, dict) and k in ('floors', 'speed', 'min_sets', 'slot_main') else v
        if not out: return s
        got.append(s.get('name'))
        for k, v in s.items():
            out[k] = dict(out.get(k) or {}, **v) if isinstance(v, dict) and isinstance(out.get(k), dict) and k in ('floors', 'speed', 'min_sets', 'slot_main') else v
        return out
    team = dict(team)
    if team.get('units'): team['units'] = [merge(dict(s)) for s in team['units']]
    if team.get('decks'): team['decks'] = [dict(d, units=[merge(dict(s)) for s in d.get('units') or []]) for d in team['decks']]
    team['_standing'] = got
    return team

def weaker_skill_pass(team, first, acc, data, log=print, quick=False):
    """Second build for a monster whose own planned kill works with one skill and fails with the other (Zan 2026-12-24, Agrius on
    the Steel Fortress boss: auto may use either, so runes and artifacts belong to the skill that fails). The team is built again
    with that monster scored on both skills: the planned one must still kill, and the other one takes everything beyond that.
    Kept only when every planned kill is as sure as before (or 99%+), nobody loses their build and the weaker skill kills more
    often, or as often with at least 1% more damage. Returns the result to use, with what happened in ctx.weaker_skill. Team "weaker_skill": false turns it off."""
    units, ctx, check, notes = first
    kr = getattr(ctx, 'kill_results', None)
    if not kr or team.get('weaker_skill', True) is False or team.get('_build_only'): return first
    todo = {}
    for r in kr[0]:
        for q in r.get('relies_on') or []:
            i = next((i for i, u in enumerate(units) if u.name == q['unit']), None)
            if i is None or not q['alone'] or r['chance'] < 0.99 or q['chance'] >= 0.99: continue
            sp = team['units'][i]; u = units[i]
            if u.goal != 'damage' or u.locked or any(sp.get(k) is not None for k in ('use_runes', 'cap', 'extra_skills')): continue
            if i not in todo or q['low'] / q['need'] < todo[i][1]['low'] / todo[i][1]['need']: todo[i] = (r, q)
    if not todo: return first
    t2 = dict(team, units=[dict(s) for s in team['units']])
    for i, (r, q) in todo.items():
        # its first hit lands before the boss passives that answer an attack (Steel Will's shield and buffs)
        tg = {('defense' if k == 'def' else k): v for k, v in r['target'].items() if not str(k).startswith('_') and k not in ('steel_will_buffs', 'shield_pct')}
        t2['units'][i]['_both'] = dict(main=q['skill'], skill=q['alt'], hp=float(q['need']), buffs=q['buffs'], target=tg)
        log(f"{q['unit']}: S{q['skill']} makes {r['name']}, S{q['alt']} does not: building again for S{q['alt']}")
    # quick search first; the normal one only when the other skill then kills some of the time, where a stronger build matters
    for mode in (['quick', None] if quick else [None]):
        try: second = _optimise(dict(json.loads(json.dumps(t2)), _search=mode), acc, data, log=log)
        except SystemExit: return first
        res2 = {r['name']: r for r in (getattr(second[1], 'kill_results', None) or ([], None))[0]}
        now_ = [x['chance'] for r, q in todo.values() for x in res2.get(r['name'], {}).get('relies_on') or [] if x['unit'] == q['unit']]
        if not any(0.05 < c < RELIABLE_RATE for c in now_): break
    ok = all(u2.result for u, u2 in zip(units, second[0]) if u.result) and all(
        r['name'] in res2 and not res2[r['name']].get('error') and res2[r['name']]['chance'] >= min(0.99, r['chance'] - 0.002) for r in kr[0] if not r.get('error'))
    info = []
    for i, (r, q) in todo.items():
        q2 = next((x for x in res2.get(r['name'], {}).get('relies_on') or [] if x['unit'] == q['unit']), None)
        info.append(dict(unit=q['unit'], check=r['name'], skill=q['skill'], alt=q['alt'], need=q['need'], before=q['low'], after=q2['low'] if q2 else None, chance_before=q['chance'], chance=q2['chance'] if q2 else 1.0))
    better = lambda x: x['after'] is None or x['chance'] > x['chance_before'] + 0.01 or (x['chance'] >= x['chance_before'] - 0.005 and x['after'] > x['before'] * 1.01)
    ok = ok and any(better(x) for x in info) and all(better(x) or (x['after'] >= x['before'] and x['chance'] >= x['chance_before'] - 0.005) for x in info)
    out = second if ok else first
    for x in info:
        x['kept'] = ok
        head = f"Built for the weaker skill: {x['unit']} makes {x['check']} with S{x['skill']} but not with S{x['alt']}, and auto may use either. "
        if not ok: x['text'] = head + f"No build from your runes does better with S{x['alt']} ({x['chance_before']:.0%} of the time, unlucky 1 in 100: {x['before']:,.0f} against {x['need']:,.0f} HP) while every planned kill still works, so the first build stands."
        elif x['after'] is None: x['text'] = head + f"The runes and artifacts were picked again for S{x['alt']}, and now both skills kill."
        else: x['text'] = head + f"The runes and artifacts were picked again for S{x['alt']}, with S{x['skill']} still killing: S{x['alt']} went from {x['chance_before']:.0%} to {x['chance']:.0%} (unlucky 1 in 100: {x['before']:,.0f} to {x['after']:,.0f} against {x['need']:,.0f} HP)."
        out[3].append(x['text'])
    out[1].weaker_skill = info
    return out

def pin_units(team, units, free=()):
    """The team file with every built monster held on the runes, artifacts and relic it has now, except those named in free."""
    t = dict(team, units=[dict(s) for s in team['units']])
    for s, u in zip(t['units'], units):
        if u.name in free or u.locked or not u.result or not u.result.get('runes'): continue
        s.update(use_runes=[r['id'] for r in u.result['runes']], use_arts=[a['id'] for a in u.result['arts'] if a], relic=(u.result.get('relic') or {}).get('id') or 'none')
    return t

def kill_rate(res):
    """(chance that every planned kill works, how close the unlucky damage comes) to compare two builds of one team."""
    kr = (getattr(res[1], 'kill_results', None) or ([], None))[0]; p = 1.0; near = 0.0
    for r in kr:
        if r.get('error'): return 0.0, 0.0
        p *= r['chance']; near += min(1.0, r['low'] / r['need']) if r.get('need') else 1.0
    return p, near

def plan_of(res):
    """The simulated moves of a built team, per wave up to the move that ends it: [[(monster, skill)]]."""
    w = getattr(res[1], 'wave_results', None) or ({1: res[1].turn_results} if getattr(res[1], 'turn_results', None) else {})
    return [[(m['name'], m['skill']) for m in t['moves'] if t.get('ends_at') is None or m['n'] <= t['ends_at']] for _, t in sorted(w.items())]

def widen_pass(team, first, acc, data, log=print):
    """Second, wider search for the monsters of a planned kill that misses (Zan 2026-12-26: a wider search found up to 6% more
    on one monster, and it is only worth the time where a kill needs it). Everyone else keeps the build of the quick search.
    Up to WIDE_UNITS monsters get the wide search; more than that, or a team the quick search could not finish, gets the
    normal one, because a wide search can take minutes per monster. What it did is in ctx.widened."""
    out, info, mode = first, None, None
    for _ in range(2):
        units, ctx = out[0], out[1]; kr = (getattr(ctx, 'kill_results', None) or ([], None))[0]
        # damage can't repair a kill that only fails on the move order or a skill on cooldown
        miss = [r for r in kr if not r.get('error') and r['chance'] < RELIABLE_RATE and (r.get('chance_no_turns') is None or r['chance_no_turns'] < RELIABLE_RATE)]
        unbuilt = any(not u.result for u in units)
        who = [u.name for u in units] if unbuilt else list(dict.fromkeys(p['unit'] for r in miss for p in r.get('parts') or []))
        spec = {u.name: s for u, s in zip(units, team['units'])}
        who = [n for n in who if n in spec and not spec[n].get('use_runes') and not spec[n].get('locked')]
        if not who: break
        now = None if unbuilt or len(who) > WIDE_UNITS else 'wide'
        if info and now is None: break   # the normal search has been done already
        log('Searching wider for ' + ', '.join(who))
        t2 = pin_units(team, units, who)
        if not unbuilt:
            for s, u in zip(t2['units'], units):
                if u.name in who: s['_spd_was'] = u.result['spd']
        try: second = _optimise(dict(json.loads(json.dumps(t2)), _search=now), acc, data, log=log)
        except SystemExit: break
        built = lambda res: sum(bool(u.result) for u in res[0])
        a, b = kill_rate(out), kill_rate(second)
        kept = built(second) > built(out) or (built(second) == built(out) and (b[0] > a[0] + 0.002 or (b[0] >= a[0] - 0.002 and b[1] > a[1] + 1e-6)))
        # outside the speed rules a new build has to leave every move as it was
        if any(getattr(u, 'loose', False) for u in second[0]) and plan_of(second) != plan_of(out): kept = False
        info = dict(units=list(dict.fromkeys((info['units'] if info else []) + who)), kept=kept or bool(info and info['kept']), before=info['before'] if info else a[0], after=b[0] if kept else a[0])
        if kept:
            second[3].extend(n for n in out[3] if n.startswith('Build order:') and n not in second[3])
            out = second
        if now == 'wide': break
    if not info: return out
    a, b = info['before'], info['after']
    info['text'] = 'Wider search for ' + ', '.join(info['units']) + (f": all planned kills together went from {a:.1%} to {b:.1%}." if info['kept'] and b > a + 0.002 else ': it found stronger builds, but the success rate stays about the same.' if info['kept'] else ': it found nothing better, so the first builds stand.')
    out[1].widened = info; out[3].append(info['text'])
    return out

def deep_wide(u):
    """Why the deep search of one monster ran out of time, and what would let it finish: {why: list of causes, mains: {slot: main stat
    to keep} or None}. Measured 2027-01-02 on bruisers with 20 seconds each: a speed minimum the build only just reaches is what
    makes the proof long. Fixing the three main stats and three times the time together finished 7 of 8 searches, either one alone
    about a third. Fixing only the sets, a crit rate minimum or a speed cap made no clear difference."""
    r, sp = u.result, u.spec; why = []
    if not (r.get('deep') or {}).get('held_spd'):
        if r.get('lo', 0) > u.m['spd'] and r['spd'] <= r['lo'] + 3: why.append(f"it only just reaches the {r['lo']:.0f} speed it has to have")
        plus = r.get('rune_spd', 0) + r.get('swift_b', 0); lim = sp.get('speed') or {}   # limits on the "+" speed the game shows
        if not why and lim.get('min_plus') and plus <= lim['min_plus'] + 3: why.append(f"it only just reaches the +{lim['min_plus']:.0f} speed it has to have")
    fixed = {int(k): v for k, v in (sp.get('slot_main') or {}).items()}; free = [k for k in (2, 4, 6) if len(fixed.get(k) or ()) != 1]
    if free: why.append('any main stat is allowed on slot' + 's ' * (len(free) > 1) + ' ' * (len(free) == 1) + (', '.join(map(str, free[:-1])) + ' and ' if len(free) > 1 else '') + str(free[-1]))
    return dict(why=why, mains={str(x['slot']): ST[x['main']] for x in r['runes'] if x['slot'] in (2, 4, 6)} if free else None)

def deep_text(u):
    """What the deep search can say about one monster's build, in a few sentences."""
    d = u.result['deep']; pct = lambda x: f'{x:.1%}'; b = d.get('bound'); mate = d.get('mates', 'first_pick' in d)
    held = ['these artifacts'] + ['this relic'] * bool(u.result.get('relic')) + ['the runes teammates left'] * mate
    held = ', '.join(held[:-1]) + ' and ' + held[-1] if len(held) > 1 else held[0]
    if mate and d.get('auras'): held += ', keeping the aura sets it brings'
    out = f'its runes are the best there are for this goal with {held}' if b == 0 else f'other runes could add at most {max(b, 0.001):.1%} with {held}' if b is not None else f'no better runes turned up with {held}, but that is not proven'
    if d.get('held_spd'): out += f", at the {u.result['spd']} speed it has (the speed rules of this team leave it no other)"
    if u.goal == 'speed': out += ' (speed first, then bulk)'
    if d.get('tried'): out += f". {d['tried']} other artifact and relic combination{'s were' if d['tried'] > 1 else ' was'} tried with {'their' if d['tried'] > 1 else 'its'} own runes, and none did better"
    if d.get('wide'):
        w = d['wide']['why']; out += '. The time ran out before the proof was finished' + (', because ' + ' and '.join(w) if w else '')
    if 'first_pick' in d:
        g, top = d['first_pick'], d['first_pick_limit']
        out += '. With first pick of every rune, no better build turned up' if g < 5e-4 else f'. With first pick of every rune it would gain at least {pct(g)}, which its teammates would pay for'
        if top is not None and top >= g + 5e-4: out += f' (at most {pct(top)} with those artifacts)'
    return out + '.'

def deep_pass(team, first, acc, data, log=print):
    """The deep search ("search": "deep"): starts from the finished team and digs for better builds (see _optimise). With planned
    kills the result stands only when they are at least as sure as before, and never when a monster loses its build or a rule
    breaks. What it did is in ctx.deep = {kept, text, units: {name: info}}."""
    units = first[0]
    def stand(text, **info):
        first[1].deep = dict(dict(kept=False, units={}), **info, text=text); first[3].append(text); return first
    if team.get('_build_only'): return first
    if any(not u.result for u in units): return stand('Deep search: skipped, because not every monster got a build. Loosen the rules of the ones without a build first.')
    both = {u.name: u.spec['_both'] for u in units if u.spec.get('_both')}   # built for its weaker skill: the deep search does the same
    t = pin_units(team, units); raw = {s['name']: s for s in team['units']}
    for s in t['units']:
        r_ = raw[s['name']]
        if s['name'] in both: s['_both'] = both[s['name']]
        if s.get('use_runes') and not r_.get('use_runes'): s['_deep_free'] = {k: r_.get(k) for k in ('use_arts', 'relic')}   # held only until the deep search starts
    # the normal result is always there to fall back on, so nothing that goes wrong in here may cost the player the run
    try: second = _optimise(dict(json.loads(json.dumps(t)), _deep=True, trade_back=False, retry_failed=False), acc, data, log=log)
    except (Exception, SystemExit) as e:
        log(f'Deep search stopped: {type(e).__name__}: {e}'); return stand(f'Deep search: it stopped with an error ({type(e).__name__}), so the builds are those of the normal search.')
    rate, rate2 = kill_rate(first), kill_rate(second); kills = bool(getattr(first[1], 'kill_results', None))
    broke = lambda res: sum('BROKEN' in n or 'BREAKS' in n for n in res[3])
    weak = lambda res: sum(q['chance'] < RELIABLE_RATE for r in (getattr(res[1], 'kill_results', None) or ([], None))[0] for q in r.get('relies_on') or [])
    info = dict(units={u.name: dict(u.result['deep']) for u in second[0] if u.result and u.result.get('deep')})
    if any(not u.result for u in second[0]) or sum(u.priority * (info['units'].get(u.name) or {}).get('gain', 0) for u in second[0]) < -1e-6: return stand('Deep search: it found no better team, so the first builds stand.', **info)
    if broke(second) > broke(first): return stand('Deep search: the stronger builds it found broke a rule of this team, so the first builds stand.', **info)
    if kills and not (rate2[0] > rate[0] + 0.002 or (rate2[0] >= rate[0] - 0.002 and rate2[1] >= rate[1] - 1e-6)) or weak(second) > weak(first):
        return stand('Deep search: it found builds with higher scores, but a planned kill got less sure with them, so the first builds stand.', **info)
    up = [(n, d['gain']) for n, d in info['units'].items() if abs(d.get('gain') or 0) >= 5e-4]
    info.update(kept=True, text='Deep search: ' + (', '.join(f'{n} {g:+.1%}' for n, g in up) + ' against the normal search.' if up else 'it found nothing better than the normal search.'))
    second[1].deep = info; second[3].append(info['text']); second[3].extend(f"Deep search, {n}: {d['text']}" for n, d in info['units'].items() if d.get('text'))
    for k in ('widened', 'weaker_skill'):
        if getattr(first[1], k, None) is not None: setattr(second[1], k, getattr(first[1], k))
    second[3].extend(n for n in first[3] if n not in second[3] and n.startswith(('Priority:', 'Build order:', 'Trade-back:', 'Wider search', 'Built for the weaker skill:')))
    return second

def usual_gear(acc, uid):
    """The runes and artifacts a monster carries in most of its saved decks (what it wears now on a tie): (runes, artifacts)."""
    u = acc.units.get(uid) or {}
    worn = (tuple(sorted(r['rune_id'] for r in u.get('runes') or [])), tuple(sorted(a['rid'] for a in u.get('artifacts') or [])))
    seen = [(tuple(sorted(e.get('rune_id_list') or [])), tuple(sorted(e.get('artifact_id_list') or []))) for d in acc.D.get('deck_list') or [] for e in d.get('equip') or [] if e.get('unit_id') == uid] + [worn]
    out = []
    for k, n in ((0, 6), (1, 2)):
        c = Counter(x[k] for x in seen if len(x[k]) == n)
        out.append(list(max(c, key=lambda g: (c[g], g == worn[k]))) if c else [])
    return tuple(out)

def held_attempt(team, cur, picks, acc, data):
    """The finished team again with other gear on some monsters (picks: name -> (rune ids or None, artifact ids or None)) and
    everything else held. None when somebody else holds a piece, a move changes, spare speed drops under the tightest monster's, a
    minimum breaks or a planned kill gets less sure."""
    tight = lambda res: min([r['spare'] for r in getattr(res[1], 'speed_slack', None) or []] or [0])
    broken = lambda res: sum('BROKEN' in n for n in res[3])
    t = pin_units(team, cur[0]); held = {}
    for s, u in zip(t['units'], cur[0]):
        if u.name in picks:
            r_, a_ = picks[u.name]
            if r_: s['use_runes'] = r_
            if a_: s['use_arts'] = a_
        for i in (s.get('use_runes') or []) + (s.get('use_arts') or []):
            if i in held: return None      # somebody else on the team has it
            held[i] = u.name
    try: new = _optimise(dict(json.loads(json.dumps(t)), weaker_skill=False, alternatives=False), acc, data, log=lambda *a: None)
    except SystemExit: return None
    if any(not u.result for u in new[0]) or plan_of(new) != plan_of(cur) or tight(new) < tight(cur) or broken(new) > broken(cur): return None
    for u, o in zip(new[0], cur[0]):
        sp = u.spec.get('speed') or {}; plus = u.result['rune_spd'] + u.result['swift_b']
        if u.name in picks and not sp.get('min_plus', 0) <= plus <= sp.get('max_plus', 10_000): return None
        if set((x['key'] for x in u.result.get('short') or [])) - set((x['key'] for x in o.result.get('short') or [])): return None
    old = {r['name']: r for r in cur[1].kill_results[0]}
    for r in new[1].kill_results[0]:
        o = old.get(r['name'])
        if not o or bool(r.get('error')) != bool(o.get('error')): return None
        if not r.get('error') and (r['chance'] < min(o['chance'], 1) - 0.002 or (o['chance'] < RELIABLE_RATE and r['low'] < o['low'] * 0.995)): return None
    return new

def break_misses(checks):
    """The planned kills that count on a DEF break which can miss, twice: without any DEF break, and with it only for the last hit."""
    miss, late = [], []
    for c in checks or []:
        if not any(d.get('effect') == 'def_break' for d in c.get('debuffs') or []) or not c.get('attackers'): continue
        a, b = json.loads(json.dumps(c)), json.loads(json.dumps(c))
        a['debuffs'] = [d for d in a['debuffs'] if d.get('effect') != 'def_break']; a['target'] = dict(a.get('target') or {}, def_break=False)
        for d in b['debuffs']:
            if d.get('effect') == 'def_break' and not d.get('_late'): d.pop('_from', None); d['_hits'] = [len(b['attackers']) - 1]
        miss.append(a); late.append(b)
    return miss, late

def break_miss_pass(team, first, acc, data, log=print):
    """Between artifacts that leave every planned kill as sure as it was, take the ones that do more in the runs where DEF break
    misses or lands late (Zan 2026-12-26: additional damage on Liam decides exactly those Necropolis runs, while the overall odds
    are the same). Kills that happen anyway without the break are left out. A swap needs BREAK_MISS_GAIN more damage from that monster in those runs and may not cost it more than that in a
    normal run. Team "break_miss": false turns it off. What changed is in ctx.break_miss."""
    units, ctx = first[0], first[1]; plan = getattr(ctx, 'kill_plan', None)
    if not plan or not getattr(ctx, 'kill_results', None) or team.get('break_miss', True) is False or team.get('_build_only') or any(not u.result for u in units): return first
    miss, late = break_misses(plan)
    sure = lambda cs: [r['chance'] >= RELIABLE_RATE for r in kill_checks(units, ctx, json.loads(json.dumps(cs)), 2000)[0]]
    keep_ = [i for i, (a, b) in enumerate(zip(sure(miss), sure(late))) if not (a and b)]   # the others die anyway
    miss, late = [miss[i] for i in keep_], [late[i] for i in keep_]
    if not miss: return first
    spec = {u.name: x for u, x in zip(units, team['units'])}; built_for = {w.get('unit') for w in getattr(ctx, 'weaker_skill', None) or []}
    names = {c.get('name') for c in miss}; normal = [c for c in plan if c.get('name') in names]
    hitters = list(dict.fromkeys(p['unit'] for r in ctx.kill_results[0] if r['name'] in names for p in r.get('parts') or []))
    pool = ctx.arts_pool; cur, info = first, []
    def worth(us, cx, name, checks, n, on=0):   # this monster's own share of each enemy's HP, averaged over the kills
        # on: the enemy survives such a run, so the fight goes on and the monster attacks again (skill 1, the others are cooling)
        rs = kill_checks(us, cx, [dict(json.loads(json.dumps(c)), attackers=json.loads(json.dumps(c['attackers'])) + [dict(unit=name, skill=1)] * on) for c in checks], n)[0]
        return sum(sum(p['expected'] for p in r.get('parts') or [] if p['unit'] == name) / max(1.0, r['need']) for r in rs) / max(1, len(rs))
    for name in hitters:
        x = spec.get(name) or {}
        if x.get('locked') or x.get('use_arts') or x.get('use_runes') or name in built_for or artifact_aimed(x): continue
        us, cx = cur[0], cur[1]; u = next(v for v in us if v.name == name); have = list(u.result['arts'])
        if len(have) != 2 or any(a is None for a in have): continue
        taken = {a['id'] for v in us if v is not u for a in v.result['arts'] if a}
        def wear(arts):   # the finished build with other artifacts: only their flat main stats touch the stat totals
            f0, f1 = art_flat(have)[0], art_flat(arts)[0]; st = dict(keep['stats'])
            for k, t in (('hp', 'HP'), ('atk', 'ATK'), ('df', 'DEF')): st[k] = st[k] + f1[t] - f0[t]
            u.result = dict(keep, arts=list(arts), stats=st)
        keep = u.result; rows = []
        fits = (ELEM_ID[u.m['element']], {v: k for k, v in STYLE.items()}.get(u.m['archetype'], 0))
        try:
            mine = [[c for c in cs if any(name in [x.get('unit') for x in [a] + (a.get('with') or [])] for a in c['attackers'])] for cs in (miss, late, normal)]
            bad = lambda n: (worth(us, cx, name, mine[0], n, 1) + worth(us, cx, name, mine[1], n, 1)) / 2
            hits = [({**ctx.target, **{('defense' if k == 'def' else k): v for k, v in (c.get('target') or {}).items()}, 'def_break': False, 'brand': False}, x.get('skill') or 1) for c in mine[0] for a in c['attackers'] for x in [a] + (a.get('with') or []) if x.get('unit') == name]
            hits = [(t, u.skill(n)) for t, n in dict(((repr(t), n), (t, n)) for t, n in hits).values()]
            def rough():   # one swing of each planned skill on an unbroken target, fast enough to sort every artifact
                r = u.result; f, L = art_flat(r['arts']); fn = make_fn(u, cx, L, f, r.get('ts') or {}, set(r['buffs']), 0, 10_000, relic=r.get('relic'))
                return sum(float(np.ravel(fn.damage(r['stats'], [k], tg=dict(t, hp=h)))[0]) for t, k in hits for h in (1.0, 0.5))
            if not hits or any(k is None for _, k in hits): continue
            bad0 = bad(1500)
            for k, old in enumerate(have):
                one = []
                for a in pool:
                    if a['type'] != old['type'] or a['id'] in taken or a['id'] == old['id'] or a[('attr', 'style')[a['type'] - 1]] not in (fits[a['type'] - 1], 98): continue
                    wear([a if q == k else h for q, h in enumerate(have)]); one.append((rough(), a))
                rows.append([a for _, a in sorted(one, key=lambda y: -y[0])[:5]] + [old])
            pairs = []
            for a in rows[0]:
                for b in rows[1]:
                    if a is have[0] and b is have[1]: continue
                    wear([a, b]); pairs.append((bad(300), a, b))
            good0 = None; options = []
            for _, a, b in sorted(pairs, key=lambda y: -y[0])[:5]:
                if good0 is None: u.result = keep; good0 = worth(us, cx, name, mine[2], 1500)
                wear([a, b]); bad1 = bad(1500); good = worth(us, cx, name, mine[2], 1500)
                if bad0 > 0 and good0 > 0 and bad1 / bad0 >= 1 + BREAK_MISS_GAIN and good / good0 >= 2 - bad1 / bad0: options.append((bad1 / bad0, good / good0, a, b))
        finally: u.result = keep
        for gain, normal_, a, b in options[:3]:
            new = held_attempt(team, cur, {name: (None, [a['id'], b['id']])}, acc, data)
            if new: cur = new; info.append(dict(unit=name, gain=gain - 1, normal=normal_ - 1)); break
    if not info: return first
    carry_over(first, cur, [r['unit'] for r in info])
    txt = 'Artifacts picked for the runs where DEF break misses or lands late: ' + ', '.join(f"{r['unit']} ({r['gain']:+.0%} damage in those runs, {r['normal']:+.0%} in a normal one)" for r in info) + '. No planned kill got less sure.'
    cur[1].break_miss = dict(units=info, text=txt); cur[3].append(txt)
    return cur

def carry_over(first, cur, changed):
    """A rerun with held gear has no other options and fewer notes: take over what still describes the builds."""
    was = {u.name: u.result for u in first[0]}
    for u in cur[0]:
        if u.name not in changed and was[u.name].get('alts'): u.result['alts'] = was[u.name]['alts']
        if u.name not in changed and was[u.name].get('deep'): u.result['deep'] = was[u.name]['deep']
    for k in ('weaker_skill', 'widened', 'break_miss', 'deep'):
        if getattr(first[1], k, None) is not None and getattr(cur[1], k, None) is None: setattr(cur[1], k, getattr(first[1], k))
    stale = tuple(f'Deep search, {n}:' for n in changed)   # what it said about a build that is no longer worn
    cur[3].extend(n for n in first[3] if n not in cur[3] and n.startswith('Deep search') and not n.startswith(stale))
    cur[3].extend(f"Deep search, {n}: its gear was changed after the search (see the other notes), so how close it is to its best is not known." for n in changed if any(x.startswith(f'Deep search, {n}:') for x in first[3]))
    cur[3].extend(n for n in first[3] if n not in cur[3] and n.startswith(('Priority:', 'Build order:', 'Trade-back:', 'Built for the weaker skill:', 'Wider search', 'Artifacts picked for')))

RANDOM_PLANS = 60   # random fights played per boss by random_skill_check
def random_skill_check(team, res):
    """How often a boss dies as fast as planned when everyone picks a ready attack at random, as auto does (Zan 2026-12-28: a
    Necropolis boss that revives must also die when Liam uses S1 or S2). The planned kill takes the highest ready skill of each
    monster, so on its own it reads too high for auto. Known picks stay: SURE_SKILL, "ai", attack bar skills, and skills that deal no
    damage (taken as used whenever ready). Only bosses whose kill names nobody are played, with the cooldowns the planned run
    leaves. Two chances: "chance" = dead before the enemy turn that follows the planned kill, "on_time" = dead by the planned move.
    Reported only: it never changes a kill's own chance. Team "random_skills": false turns it off. Sets kill row "random_skills" =
    {chance, on_time, worst: {unit, skill, chance, others}, text}; "worst" is about the first of the two that is under 99%."""
    units, ctx, _, notes = res; rows = (getattr(ctx, 'kill_results', None) or ([], None))[0]
    if team.get('random_skills', True) is False or team.get('_build_only') or not getattr(ctx, 'wave_plans', None): return res
    for r, c in zip(rows, getattr(ctx, 'kill_plan', None) or []):
        if not c.get('_auto_atk') or r.get('error') or r['chance'] < 0.5 or not r['target'].get('boss') or c.get('_after') or not r.get('kill_move'): continue
        plan = ctx.wave_plans.get(int(c.get('wave') or 1))
        if not plan or not plan.get('enemies'): continue
        base = {k: v for k, v in c.items() if k not in ('attackers', 'debuffs')}
        base['debuffs'] = [{k: v for k, v in d.items() if k not in ('_hits', '_from', '_late')} for d in c.get('debuffs') or [] if not d.get('_auto')]
        if not base['debuffs']: base.pop('debuffs')
        rng = random.Random(11); seen = {}; plays = []
        for _ in range(RANDOM_PLANS):
            t = turn_sim(units, ctx, dict(plan, _ai={}, _rng=rng, turns=max(30, int(plan.get('turns') or 0)))); foes = 0; mv = []
            for m in t['moves']:
                if m['side'] == 'E':
                    foes += 1
                    if foes > r.get('enemy_turns', 0): break
                mv.append(m)
            def dead(mv):
                key = tuple((m['name'], m['skill']) for m in mv)
                if key not in seen:
                    seen[key] = 0.0; at = boss_hits(units, c, mv)
                    if at:
                        k = fill_def_break(units, ctx, fill_team_ups(units, ctx, [dict(json.loads(json.dumps(base)), attackers=at)]))
                        time_debuffs(units, k, lambda c_: mv); time_buffs(units, k, lambda c_: mv)
                        got = kill_checks(units, ctx, json.loads(json.dumps(k)), 300)[0][0]; seen[key] = 0.0 if got.get('error') else got['chance']
                return seen[key]
            plays.append(([(m['name'], m['skill']) for m in mv], dead(mv), dead([m for m in mv if m['n'] <= r['kill_move']])))
        mean = lambda xs: sum(xs) / len(xs)
        info = dict(chance=mean([x[1] for x in plays]), on_time=mean([x[2] for x in plays]), worst=None)
        by = 1 if info['chance'] < 0.99 else 2
        # the first pick that costs the most: runs where this monster opens with this skill against the runs where it does not
        for u in units:
            op = [(next((s for n, s in key if n == u.name), None), x[by]) for x in plays for key in [x[0]]]
            for sl in {s for s, _ in op if s}:
                a, b = [p for s, p in op if s == sl], [p for s, p in op if s != sl]
                if min(len(a), len(b)) < 6: continue
                w = dict(unit=u.name, skill=sl, chance=mean(a), others=mean(b))
                if w['others'] - w['chance'] >= 0.15 and (not info['worst'] or w['others'] - w['chance'] > info['worst']['others'] - info['worst']['chance']): info['worst'] = w
        r['random_skills'] = info; w = info['worst']; n = r.get('enemy_turns', 0)
        if min(info['chance'], info['on_time']) < 0.99:
            info['text'] = (f"with every monster picking a ready attack at random, as auto does, it dies before enemy turn {n + 1} in about {info['chance']:.0%} of runs, and by move {r['kill_move']} as planned in {info['on_time']:.0%}. The chance above assumes the highest ready skill every time."
                + (f" The costliest first pick is {w['unit']} S{w['skill']}: about {w['chance']:.0%} dead {'before enemy turn ' + str(n + 1) if by == 1 else 'by move ' + str(r['kill_move'])}, against {w['others']:.0%} with another skill." if w else ''))
            notes.append(f"Kill check {r['name']}: {r['random_skills']['text']}")
    return res

def boss_hits(units, c, moves):
    """The attackers of a boss kill from simulated moves, each with its move number; a boss turn in between brings its barrier back."""
    byn = {u.name.lower(): u for u in units}; out = []; reset = False
    for m in moves:
        if m['side'] != 'A': reset = reset or str(c.get('name') or '').endswith(str(m['name'])); continue
        u = byn.get(m['name'].lower()); s = u.skill(m['skill']) if u and m.get('skill') else None
        if not s or not s['mult']: continue
        out.append(dict(unit=u.name, skill=s['slot'], _n=m['n'], **({'_bar_reset': True} if reset else {}))); reset = False
    return out

def usual_gear_pass(team, first, acc, data, log=print):
    """Gives tanks and other supports the gear they already use everywhere, unless a swap improves a planned kill (Zan
    2026-12-26: Euldong and Bernard kept their usual artifacts and no kill got worse). Tries all supports' usual builds at
    once, then one by one, runes and artifacts first and artifacts alone second. A change is kept only when no planned kill gets less
    sure, the moves stay the same, nobody has less spare speed than the tightest monster had, and every minimum still holds. Team
    "usual_gear": false turns it off; a unit's own "usual_gear" true / false adds or leaves out that monster."""
    units, ctx = first[0], first[1]
    if not getattr(ctx, 'kill_results', None) or team.get('usual_gear', True) is False or team.get('_build_only') or any(not u.result for u in units): return first
    cand = {}
    for u, s in zip(units, team['units']):
        if u.locked or s.get('use_runes') or s.get('use_arts') or not s.get('usual_gear', u.goal not in ('damage', 'bruiser') and not artifact_aimed(s)): continue
        have_r, have_a = {r['id'] for r in u.result['runes']}, {a['id'] for a in u.result['arts'] if a}
        r_, a_ = usual_gear(acc, u.uid)
        opts = []
        if r_ and set(r_) != have_r: opts.append((r_, a_ or None))   # no artifacts of its own: the picked ones stay
        if a_ and set(a_) != have_a: opts.append((None, a_))
        if opts: cand[u.name] = opts
    cur = first; kept = {}
    if cand:
        log('Trying the usual gear of ' + ', '.join(cand))
        full = {n: o[0] for n, o in cand.items()}; arts_ = {n: o[-1] for n, o in cand.items()}
        for picks in ([full, arts_] if len(cand) > 1 and full != arts_ else [full] if len(cand) > 1 else []):
            new = held_attempt(team, cur, picks, acc, data)
            if new: cur = new; kept = dict(picks); break
        for n, opts in cand.items():
            for o in opts:
                if n in kept and (kept[n][0] or not o[0]): break
                new = held_attempt(team, cur, {n: o}, acc, data)
                if new: cur = new; kept[n] = o; break
    if not kept: return first
    was = {u.name: u.result for u in units}; carry_over(first, cur, kept)
    info = [dict(unit=n, runes=bool(o[0]), artifacts=bool(o[1]), before=was[n]['score'], after=next(u.result['score'] for u in cur[0] if u.name == n)) for n, o in kept.items()]
    txt = 'Usual gear kept: ' + ', '.join(f"{x['unit']} ({' and '.join(w for w in ('runes', 'artifacts') if x[w])})" for x in info) + '. A swap improved no planned kill, so there is nothing to move for them.'
    cur[1].usual_gear = dict(units=info, text=txt); cur[3].append(txt)
    return cur

def optimise(team, acc, data, log=print):
    """Builds the team (see _optimise). With planned kills the search is quick first and wider only where a kill misses
    (widen_pass). Then the team is built once more when a kill hangs on which skill a monster uses. "search": "deep" digs for
    better builds from there (deep_pass). Last, supports get their usual gear back where it costs no kill."""
    team = json.loads(json.dumps(team))
    deep = team.get('search') == 'deep' and not team.get('_build_only')
    quick = bool(team.get('kill_checks')) and team.get('search', 'auto') in ('auto', 'deep') and not team.get('_build_only')
    first = _optimise(dict(json.loads(json.dumps(team)), **({'_search': 'quick'} if quick else {})), acc, data, log=log)
    if quick: first = widen_pass(team, first, acc, data, log=log)
    first = weaker_skill_pass(team, first, acc, data, log=log, quick=quick)
    if deep: first = deep_pass(team, first, acc, data, log=log)
    first = break_miss_pass(team, first, acc, data, log=log)
    return random_skill_check(team, usual_gear_pass(team, first, acc, data, log=log))

def _optimise(team, acc, data, log=print):
    apply_settings(team.get('settings'))
    team = with_standing(team)
    tiers_ = {str(x.get('name', '')).lower(): x for x in team.get('speed_tiers') or []}
    if tiers_ and any(s.get('tier') for s in team['units']):
        team = dict(team); team['units'] = [dict(s) for s in team['units']]
        for s in team['units']:
            tr_ = tiers_.get(str(s.get('tier') or '').lower())
            if s.get('tier') and not tr_: sys.exit(f"{s['name']}: speed tier '{s['tier']}' is not in speed_tiers")
            if tr_:
                sp_ = dict(s.get('speed') or {})
                for k_ in ('min_plus', 'max_plus'):
                    if tr_.get(k_) is not None and sp_.get(k_) is None: sp_[k_] = tr_[k_]
                s['speed'] = sp_
    hard_style_default(team, team['units'])
    units = [Unit(s, acc, data) for s in team['units']]
    ctx = Ctx(team, units, data)
    if team.get('kill_checks'): team = dict(team, kill_checks=fill_team_ups(units, ctx, fill_second_moves(units, provisional_attackers(units, ctx, team['kill_checks']))))
    # a Fight set raises everyone's ATK by 8% of base: worth about 1.6% damage per damage dealer (8% of base over a total of
    # about five times base), and FIGHT_SUPPORT_VALUE of its bulk on a unit that deals no damage. Team "fight_value": false = off.
    if ctx.content not in ('rta', 'arena', 'siege', 'wgb') and team.get('fight_value', True) is not False:
        dd_ = [u for u in units if u.goal == 'damage']
        for u in units:
            u.fight_w = 0.016 * sum(o.priority for o in dd_ if o is not u) / max(0.1, u.priority) if u.goal == 'damage' else FIGHT_SUPPORT_VALUE if dd_ else 0.0
    byname = {u.name.lower(): u for u in units}
    ctx.def_break_auto = ctx.target['def_break'] is None
    ctx.def_break_plan = {}
    if ctx.target['def_break'] is None:
        # full DEF unless a break is planned (Zan 2026-12-22): each unit's build score counts DEF break only as the chance
        # that a planned source has landed it before that unit's hits
        ctx.target['def_break'] = False
        ctx.def_break_plan = plan_def_break(units, ctx, team)
        for u in units:
            if u.name in ctx.def_break_plan: u.brk_p = ctx.def_break_plan[u.name]['p']
    # team buffs from teammates' skills
    team_buffs = set()
    for u in units:
        # passives that always give the buff count too (Frodo, Silver Tail: Increase ATK on all allies at the start of their turn)
        for s in list(u.skills) + [s_ for s_ in u.passives if any(e_[1] == 100 for e_ in s_['eff'])]:
            for nm, ch, q, aoe, selfe in s['eff']:
                if s.get('passive') and ch != 100: continue
                if aoe and nm == 'Increase ATK': team_buffs.add('atk_up')
                if aoe and nm in ('Increase CRI Rate', 'Increase CRIT Rate'): team_buffs.add('cr_up')
                if aoe and nm == 'Increase DEF': team_buffs.add('def_up')
                if aoe and nm == 'Increase ATK SPD': team_buffs.add('spd_up')
    # pool
    pool_kind = team.get('pool', 'all')
    team_ids = {u.uid for u in units}
    def pool_ok(kind, i):
        if pool_kind == 'all': return True
        for (k, dt, owner) in acc.use.get((kind, i), ()):
            if owner in team_ids: continue
            if pool_kind in ('rta', 'siege-def') and k == pool_kind: return False
            if isinstance(pool_kind, dict) and k == 'deck' and dt in pool_kind.get('deck_types', []): return False
        return True
    runes = [r for r in acc.runes if pool_ok('r', r['id'])]
    arts = [a for a in acc.arts if pool_ok('a', a['id'])]
    excl = set(team.get('exclude_runes', []))
    runes = [r for r in runes if r['id'] not in excl]
    excla = set(team.get('exclude_artifacts', []))
    arts = ctx.arts_pool = [a for a in arts if a['id'] not in excla]
    # turn order
    for n in team.get('turn_order', []):
        if n.lower() not in byname: sys.exit(f"turn_order names '{n}', which is not one of the units in the team file")
    if len(byname) < len(units): sys.exit('Two units in the team file share a name, which is not supported: run them in separate team files')
    order = [byname[n.lower()] for n in team.get('turn_order', [])]
    booster = None
    if order:
        bq = max((boost_of(s) for s in order[0].skills), key=lambda x: x[0])
        if bq[0] > 0: booster = (order[0], bq[0], bq[1])
    used_r, used_a = set(), set()
    team_sets = Counter()
    notes = []
    pt_ = plan_targets(units, team); fh_ = full_hp_plan(units, team)
    notes.extend(fh_)
    if pt_: notes.append('Damage is scored against the enemy each monster is planned to kill: ' + '; '.join(pt_) + '. Everyone else is scored against the enemy picked for the team.')
    _nib = [u.name for u in units if u.spec.get('_not_in_box')]
    if _nib: notes.append('Not in the box, built as a fresh level 40 copy with max skill-ups (monster storage, advanced storage or a base 2-3 star monster): ' + ', '.join(_nib) + '.')
    if getattr(ctx, 'def_break_auto', False):
        dbp_ = getattr(ctx, 'def_break_plan', {})
        notes.append("DEF break in the build scores: full DEF unless a break is planned" + (": " + "; ".join(f"{n_} counts it {v_['p']:.0%} of the time (from {', '.join(v_['frm'])}, skill rate x the resist chance at its ACC floor)" for n_, v_ in dbp_.items()) + '.' if dbp_ else ", and none is (name a source in a planned kill, or list the move order).")
                     + " The planned kills check it again with the final builds and turn order.")
    st_ = [n_ for n_ in team.get('_standing') or [] if any(n_ == s_.get('name') for s_ in team['units'])]
    for u in units: notes.extend(f"{u.name}: {NOT_COUNTED[p_['c2u']]}." for p_ in getattr(u, 'passives', []) if p_.get('c2u') in NOT_COUNTED)
    if st_: notes.append('Standing calls applied to: ' + ', '.join(st_) + '. What the team file says for a monster wins over its standing call.')
    if CHANGED: notes.append('Settings changed from the defaults: ' + ', '.join(f"{SETTING_KEYS[k_][4]} = {v_:g} (default {SETTING_KEYS[k_][1]:g})" for k_, v_ in CHANGED.items()) + '.')
    rune_by_id = {r['id']: r for r in acc.runes}; art_by_id = {a['id']: a for a in acc.arts}
    relic_by_id = {r['id']: r for r in acc.relics}
    def current_build(u):
        """The build a unit has now: (runes, artifacts, relic, label) or None when it has no full build of finished 6-star
        runes. RTA build when content or pool is rta, siege defense build when pool is siege-def, else the runes it wears."""
        D = acc.D; lk = u.spec.get('locked'); cands = []
        if isinstance(lk, dict): cands.append((lk.get('runes') or [], lk.get('artifacts') or [], 'the build named in the team file'))
        if team.get('content') == 'rta' or pool_kind == 'rta':
            cands.append(([x['rune_id'] for x in D.get('world_arena_rune_equip_list') or [] if x.get('occupied_id') == u.uid],
                          [x['artifact_id'] for x in D.get('world_arena_artifact_equip_list') or [] if x.get('occupied_id') == u.uid], 'RTA build'))
        if pool_kind == 'siege-def':
            g = D.get('guildsiege_defense_deck_equip_list') or {}
            for v in (g.values() if isinstance(g, dict) else g):
                for e in (v.get('equip') or [] if isinstance(v, dict) else []):
                    if e.get('unit_id') == u.uid: cands.append((e.get('rune_id_list') or [], e.get('artifact_id_list') or [], 'siege defense build'))
        rel = next((relic_by_id[x['rid']] for x in (u.u.get('relics') or []) if x.get('rid') in relic_by_id), None)
        def full(c):
            rs = [rune_by_id[i] for i in c[0] if i in rune_by_id]
            if len(rs) == 6 and len({r['slot'] for r in rs}) == 6:
                return sorted(rs, key=lambda r: r['slot']), [art_by_id[i] for i in c[1] if i in art_by_id], rel, c[2]
        for c in cands:   # the build the team file or the pool points at wins
            if full(c): return full(c)
        # otherwise the strongest of its other saved builds for this goal (most accounts keep builds in decks, not worn)
        if team.get('content') == 'rta': return None
        rest = [([r['rune_id'] for r in (u.u.get('runes') or [])], [a['rid'] for a in (u.u.get('artifacts') or [])], 'worn runes')]
        for dk in D.get('deck_list') or []:
            for e in dk.get('equip') or []:
                if e.get('unit_id') == u.uid: rest.append((e.get('rune_id_list') or [], e.get('artifact_id_list') or [], 'a saved deck'))
        g = D.get('guildsiege_defense_deck_equip_list') or {}
        for v in (g.values() if isinstance(g, dict) else g):
            for e in (v.get('equip') or [] if isinstance(v, dict) else []):
                if e.get('unit_id') == u.uid: rest.append((e.get('rune_id_list') or [], e.get('artifact_id_list') or [], 'siege defense build'))
        best = None
        for c in rest:
            b = full(c)
            if not b: continue
            sc = build_stats(u, b[0], b[1], b[2], set(u.spec['buffs']) if 'buffs' in u.spec else set(team_buffs))[4]
            if best is None or sc > best[0]: best = (sc, b)
        return best[1] if best else None
    def build_stats(u, rs, arts, rel, buffs, ts=None):
        f, L = art_flat(arts)
        fn = make_fn(u, ctx, L, f, dict(team_sets) if ts is None else {**dict.fromkeys(team_sets, 0), **ts}, buffs, 0, 10_000, relic=rel)
        V = np.array([sum(r['v'] for r in rs)]); S = np.array([[r['set'] for r in rs]])
        counts = {st: (S == st).sum(1) for st in SETS}; nint = (S == INTANG).sum(1)
        st = {k: float(v[0]) for k, v in fn(V, counts, nint, S, detail=True).items()}
        return fn, L, V, st, float(np.ravel(fn(V, counts, nint, S)[0])[0])
    # units kept as they are (unit "locked"): their runes and artifacts are reserved first, whatever their place in the
    # list, and their speed counts in turn order, faster/slower rules and keep_speed_order (Zan's RTA principles 2026-12-18)
    for u in units:
        if not u.locked: continue
        cb = current_build(u)
        if cb is None: sys.exit(f"{u.name} is locked, but it has no full build of six finished 6-star runes to keep")
        rs, ua, urel, lab = cb
        buffs = set(u.spec['buffs']) if 'buffs' in u.spec else set(team_buffs)
        fn, L, V, st, sc = build_stats(u, rs, ua, urel, buffs)
        swift_on = int(st['spd']) - u.m['spd'] - int(V[0, SPD]) - (passive_stats(u.m)['spd'] if u.spec.get('passive_stats', True) and ctx.passive_stats_on else 0) - math.ceil(u.m['spd'] * (ctx.lead_pct(u, 'spd') + ctx.tower) - 1e-9) > 0
        u.result = dict(score=sc, runes=rs, arts=ua, relic=urel, spd=int(st['spd']), spd0=int(st['spd0']), stats=st, rune_spd=int(V[0, SPD]),
                        swift_b=math.ceil(u.m['spd'] * 0.25 - 1e-9) if swift_on else 0, lo=0, hi=10_000,
                        acc_art=L.get({1: 407, 2: 408, 3: 409}.get(u.spec.get('acc_skill'), 0), 0), buffs=sorted(buffs),
                        skills=[s['slot'] for s in fn.skills], skill_objs=list(fn.skills), ignores_def=fn.ignores_def, def_rule=fn.def_rule,
                        def_w=fn.def_w, locked=lab, ts=dict(team_sets))
        used_r |= {r['id'] for r in rs}; used_a |= {a['id'] for a in ua}
        sets = Counter(r['set'] for r in rs)
        for tsid in (19, 20, 21, 22, 23): team_sets[tsid] += sets[tsid] // 2
        notes.append(f"{u.name}: kept as is ({lab}), combat SPD {u.result['spd']}; its runes and artifacts are reserved")
        log(f"{u.name}: kept as is ({lab}), in-game SPD +{u.result['rune_spd'] + u.result['swift_b']}, combat SPD {u.result['spd']}")
    # keep_speed_order: the combat SPD of every unit's current build; nobody may pass anybody (gaps may shrink)
    keep = bool(team.get('keep_speed_order')); cur_spd = {}
    if keep:
        free = []
        for u in units:
            if u.locked: cur_spd[u.uid] = (u.result['spd'], u.result['spd0']); continue
            cb = current_build(u)
            if cb is None: free.append(u.name); continue
            st = build_stats(u, cb[0], cb[1], cb[2], set(u.spec['buffs']) if 'buffs' in u.spec else set(team_buffs))[3]
            cur_spd[u.uid] = (int(st['spd']), int(st['spd0']))
        if free: notes.append('Speed order: no full current build, so free to land anywhere: ' + ', '.join(free))
    for u in units:
        sk_ = (u.skill(u.spec['skill']) if u.spec.get('skill') else strongest_skill(u.dmg_skills)) if u.goal == 'damage' else None
        if is_bomb(sk_):
            notes.append(f"{u.name}: built for the bomb of S{sk_['slot']} ({sk_['name']}): ATK and the Bomb DMG artifact line count; crit, the enemy's DEF and element do not")
    for u in units:
        if u.cond_crit():
            notes.append(f"{u.name}: {', '.join(u.cond_crit())} always crits only under a condition the tool doesn't model, so CRIT Rate still counts; set \"crit\": \"always\" if the condition will hold")
        if u.crit == 'auto' and u.dmg_skills and any(u.always_crit(s) for s in u.dmg_skills):
            ac = [f"S{s['slot']}" for s in u.dmg_skills if u.always_crit(s)]
            notes.append(f"{u.name}: {', '.join(ac)} always crit" + ('' if u.needs_cr(u.dmg_skills) else ', so CRIT Rate counts for nothing on this unit (to make CRIT Rate count again, set "crit" to the list of skill numbers that always crit)'))
    for u in units:
        accf = {k.upper(): v for k, v in (u.spec.get('floors') or {}).items()}.get('ACC')
        if accf is not None and accf > 85:
            notes.append(f'{u.name}: ACC floor {accf} is above 85; resist chance bottoms out at 15% (100% RES - 85% ACC), so ACC past 85 adds nothing')
    # Speed chain (2026-12-22, a player's feedback): every "must move before" pair from the turn order, faster_than /
    # slower_than and keep_speed_order, as (faster unit, slower unit, gap). A unit built early (high priority, or first
    # in the list) used to take any speed, leaving the units it must outspeed, or be outsped by, no room: with Shaina at
    # 177 first, Sabrina had to sit at 169-172 behind her and failed. build_unit now also keeps room for the unbuilt units
    # on either side of it, down the whole chain, from their own speed minimums and maximums.
    # Ties (Zan 2026-12-22): outside RTA the player picks the slot order of teammates with the same speed, and that order
    # decides who moves first, so a speed gap of 0 is enough. The leader sits in the first slot, so it always wins a tie:
    # a unit that must move before the leader still needs 1 more speed. In RTA ties can't be ordered: at least 1.
    lead_u = byname.get(str(team.get('leader') or '').lower())
    def gap_for(fast, slow, base=None):
        g = ctx.margin if base is None else base
        return max(g, 1) if ctx.content == 'rta' or slow is lead_u else g
    def speed_pairs():
        out = []
        for j in range(len(order) - 1):
            out.append((order[j], order[j + 1], 1 if j == 0 and booster else gap_for(order[j], order[j + 1])))
        for o in units:
            osp = o.spec.get('speed') or {}
            f_ = byname.get(str(osp.get('faster_than', '')).lower()); s_ = byname.get(str(osp.get('slower_than', '')).lower())
            if f_ and f_ is not o: out.append((o, f_, gap_for(o, f_)))
            if s_ and s_ is not o: out.append((s_, o, gap_for(s_, o)))
        if keep:
            for a_ in units:
                for b_ in units:
                    if a_ is not b_ and a_.uid in cur_spd and b_.uid in cur_spd and cur_spd[a_.uid][0] > cur_spd[b_.uid][0]: out.append((a_, b_, 1))
        return out
    SPD_PAIRS = speed_pairs()
    def own_speed_range(v):
        """Combat SPD range a unit's own limits allow (min / max, "+" limits, SPD floors); exact speed once built."""
        if v.result: return v.result['spd'], v.result['spd']
        sp_ = v.spec.get('speed') or {}; fl_ = {k.upper(): x for k, x in (v.spec.get('floors') or {}).items()}
        fix_ = v.m['spd'] + math.ceil(v.m['spd'] * (ctx.lead_pct(v, 'spd') + ctx.tower) - 1e-9)
        plo = max(sp_.get('min_plus', 0) or 0, fl_.get('SPD+', 0) or 0)
        lo_ = max(sp_.get('min', 0) or 0, fl_.get('SPD', 0) or 0, plo + fix_ - 1 if plo else 0)
        hi_ = min(sp_.get('max', 10_000) or 10_000, (sp_['max_plus'] + fix_) if sp_.get('max_plus') else 10_000)
        return lo_, hi_
    def chain_lo(v, seen, memo):
        """Lowest combat SPD v can end up at: its own minimum, or above every unbuilt unit it must outspeed (memoised per
        call; a unit already on the path is skipped, so contradictory rules cannot loop)."""
        if v in memo: return memo[v]
        lo_ = own_speed_range(v)[0]
        if not v.result:
            for a_, b_, g_ in SPD_PAIRS:
                if a_ is v and b_ not in seen: lo_ = max(lo_, chain_lo(b_, seen | {v}, memo) + g_)
        memo[v] = lo_; return lo_
    def chain_hi(v, seen, memo):
        if v in memo: return memo[v]
        hi_ = own_speed_range(v)[1]
        if not v.result:
            for a_, b_, g_ in SPD_PAIRS:
                if b_ is v and a_ not in seen: hi_ = min(hi_, chain_hi(a_, seen | {v}, memo) - g_)
        memo[v] = hi_; return hi_
    def build_unit(u, taken_r, taken_a, ts_base, quiet=False, deep=None):
        """build_once(), then again with the unit's "soft_floors" as targets when no build meets them as minimums: the stats
        first, the speed minimum ("SPD+") only if that is still not enough. The result says what was relaxed."""
        tgt_ = {str(k).upper() for k in u.spec.get('target_floors') or []}; soft = tgt_ | {str(k).upper() for k in u.spec.get('soft_floors') or []}
        tries = list(dict.fromkeys((frozenset(tgt_), frozenset(soft - {'SPD+'}), frozenset(soft))))
        n0 = len(notes)
        if deep and any(deep.get('auras') or ()):   # the teammates count on the aura sets this monster brings: keep at least those
            need_ = {SETS[k_]: n_ for k_, n_ in zip((19, 20, 21, 22, 23), deep['auras']) if n_}; spec_ = u.spec
            u.spec = dict(spec_, min_sets={**{str(k_).capitalize(): v_ for k_, v_ in (spec_.get('min_sets') or {}).items()}, **{k_: max(n_, int({str(a_).capitalize(): b_ for a_, b_ in (spec_.get('min_sets') or {}).items()}.get(k_, 0))) for k_, n_ in need_.items()}})
            try: return build_unit(u, taken_r, taken_a, ts_base, quiet, dict(deep, auras=None))
            finally: u.spec = spec_
        for i, rel in enumerate(tries):
            if i: del notes[n0:]
            if deep and deep.get('relaxed', rel) != rel: continue   # a deep search stays with the minimums its start met
            u.relaxed = rel; res = build_once(u, taken_r, taken_a, ts_base, quiet, deep)
            if res: res['relaxed'] = rel; return res
        return None
    def build_once(u, taken_r, taken_a, ts_base, quiet=False, deep=None):
        """One unit's best build from the runes and artifacts nobody in taken_r / taken_a holds, under the speed rules
        against every unit that has a result right now. Returns the result dict (nothing is reserved) or None.
        deep: {"start": a result to improve or None, "auras": aura sets to keep or None} runs the deep search on top."""
        nt = [] if quiet else notes
        sp = u.spec.get('speed') or {}
        lo, hi = sp.get('min', 0), sp.get('max', 10_000)
        lo0, hi0 = 0, 10_000   # bounds on the no-lead combat SPD (RTA, ctx.two_lead)
        why = []   # which other units set this unit's speed window (for the "no build" note)
        if not u.spec.get('use_runes'):
            mlo, mhi = {}, {}
            for a_, b_, g_ in SPD_PAIRS:
                if a_ is u and not b_.result:
                    need = chain_lo(b_, {u}, mlo) + g_
                    if need > lo: lo = need; why.append(f'at least {need} to stay ahead of {b_.name}, who needs {need - g_}+')
                if b_ is u and not a_.result:
                    cap = chain_hi(a_, {u}, mhi) - g_
                    if cap < hi: hi = cap; why.append(f'at most {cap} to stay behind {a_.name}, who is capped at {cap + g_}')
        # rules other units hold against this one (2026-12-20: a faster_than / slower_than that named a unit built later
        # used to be dropped silently; it now binds that later unit when its turn comes)
        for o in units:
            if o is u or not o.result: continue
            osp = o.spec.get('speed') or {}
            if str(osp.get('faster_than', '')).lower() == u.name.lower(): hi = min(hi, o.result['spd'] - gap_for(o, u)); why.append(f"below {o.name} ({o.result['spd']})")
            if str(osp.get('slower_than', '')).lower() == u.name.lower(): lo = max(lo, o.result['spd'] + gap_for(u, o)); why.append(f"above {o.name} ({o.result['spd']})")
            if keep and u.uid in cur_spd and o.uid in cur_spd:
                if cur_spd[o.uid][0] > cur_spd[u.uid][0]: hi = min(hi, o.result['spd'] - 1); hi0 = min(hi0, o.result['spd0'] - 1)
                elif cur_spd[o.uid][0] < cur_spd[u.uid][0]: lo = max(lo, o.result['spd'] + 1); lo0 = max(lo0, o.result['spd0'] + 1)
        # turn-order constraints from units already done
        if order and u in order:
            i = order.index(u)
            for j, o in enumerate(order):
                if o.result is None or o is u: continue
                if j < i: hi = min(hi, o.result['spd'] - (1 if j == 0 and booster else gap_for(o, u))); why.append(f"behind {o.name} ({o.result['spd']}) in the move order")
                if j > i: lo = max(lo, o.result['spd'] + gap_for(u, o)); why.append(f"ahead of {o.name} ({o.result['spd']}) in the move order")
                if ctx.two_lead:
                    if j < i: hi0 = min(hi0, o.result['spd0'] - (1 if j == 0 and booster else gap_for(o, u)))
                    if j > i: lo0 = max(lo0, o.result['spd0'] + gap_for(u, o))
            if booster and i > 0 and booster[0].result:
                SB = booster[0].result['spd']
                ms = min_speed_at(SB, i - 1, ctx.tick, booster[1], booster[2])
                if ms is None: nt.append(f'{u.name}: no speed keeps the turn order behind a {SB} booster')
                else: lo = max(lo, ms); u.minspd = ms
                if ctx.two_lead:
                    ms0 = min_speed_at(booster[0].result['spd0'], i - 1, ctx.tick, booster[1], booster[2])
                    if ms0 is None: nt.append(f"{u.name}: no speed keeps the turn order behind a {booster[0].result['spd0']} booster without the speed lead")
                    else: lo0 = max(lo0, ms0)
        for key, sign in (('faster_than', 1), ('slower_than', -1)):
            o = byname.get(str(sp.get(key, '')).lower())
            if o and o.result:
                if sign > 0: lo = max(lo, o.result['spd'] + gap_for(u, o)); why.append(f"above {o.name} ({o.result['spd']})")
                else: hi = min(hi, o.result['spd'] - gap_for(o, u)); why.append(f"below {o.name} ({o.result['spd']})")
        # a monster searched again while its teammates are held still (widen_pass) may always keep the speed it had: when the
        # team only worked by building it first, the rules above would otherwise leave it no speed at all
        was_ = u.spec.get('_spd_was')
        if was_ is not None:
            u.loose = not lo <= was_ <= hi; lo, hi = min(lo, was_), max(hi, was_)
        # the same for the deep search, which then holds it at exactly that speed, so no move can change
        st_ = (deep or {}).get('start'); held_spd = bool(st_) and not (lo <= st_['spd'] <= hi and lo0 <= st_['spd0'] <= hi0)
        if held_spd: lo = hi = st_['spd']; lo0 = hi0 = st_['spd0']
        buffs = set(u.spec['buffs']) if 'buffs' in u.spec else set(team_buffs)
        sm = {int(k): {STID[x] for x in v} for k, v in (u.spec.get('slot_main') or {}).items()}
        slot_ok = lambda r, sm=sm: (r['slot'] not in sm) or (r['main'] in sm[r['slot']])
        pool = [r for r in runes if r['id'] not in taken_r]
        apool = [a for a in arts if a['id'] not in taken_a]
        # "use_runes" / "use_arts" (ids): this unit takes exactly these pieces (a build the player picked, or the build of
        # an earlier run held still while one monster is rebuilt). Such units pick first and skip the speed rules.
        if u.spec.get('use_runes'):
            ids_ = {int(x) for x in u.spec['use_runes']}; pool = [r for r in pool if r['id'] in ids_]; lo, hi, lo0, hi0 = 0, 10_000, 0, 10_000
        if u.spec.get('use_arts'):
            ids_ = {int(x) for x in u.spec['use_arts']}; apool = [a for a in apool if a['id'] in ids_]
        want_alts = bool(team.get('alternatives')) and not u.spec.get('use_runes'); alts_now, alts_best = [], []
        tracked = sorted(set(tracked_sets(u.spec, u.goal)) | ({19} if getattr(u, 'fight_w', 0) else set()))
        # relics are shared (one relic can be on many monsters), so each unit may take any relic; "relic" in the unit
        # spec fixes one by id ("none" for no relic), team "relics": false turns them off
        rsel = u.spec.get('relic')
        if team.get('relics', True) is False or rsel == 'none': rcands = [None]
        elif rsel: rcands = [x for x in acc.relics if x['id'] == rsel] or [None]
        else:
            rcands = [None] + acc.relics
            # Relics by role (Zan 2026-12-16): ATK relics only on units that deal ATK-based damage; supports and tanks
            # take HP relics. "relic_main": "any" lifts the rule, "hp" / "atk" / "def" forces a main stat.
            rmain = str(u.spec.get('relic_main', 'auto')).lower()
            atk_dmg = u.goal in ('damage', 'bruiser') and any('{ATK}' in (s['mult'] or '') for s in u.dmg_skills)
            if rmain in ('hp', 'atk', 'def'): rcands = [None] + [x for x in acc.relics if x['main'] == rmain]
            elif rmain != 'any' and not atk_dmg: rcands = [None] + [x for x in acc.relics if x['main'] != 'atk']
        cur_rel = [max(rcands, key=lambda x: (x or {}).get('mainval', -1) * ((x or {}).get('main') == {'Attack': 'atk', 'Defense': 'def', 'HP': 'hp'}.get(u.m['archetype'], 'atk')))]
        def ts_for(u):  # unit spec "team_sets": {"Fight": 4} overrides the aura sets counted from units done so far
            ts = dict(ts_base)
            for k, v in (u.spec.get('team_sets') or {}).items(): ts[SETID[k.lower()]] = v
            return ts
        def fn_factory(f, L, relax=False, u=u, lo=lo, hi=hi, buffs=buffs, lo0=lo0, hi0=hi0):
            if relax:
                spec2 = dict(u.spec); spec2.pop('floors', None); spec2.pop('sonia_proof', None); spec2.pop('ignore_def_vs', None)
                uu = Unit.__new__(Unit); uu.__dict__.update(u.__dict__); uu.spec = spec2
                return make_fn(uu, ctx, L, f, ts_for(u), buffs, 0, 10_000, relic=cur_rel[0])
            return make_fn(u, ctx, L, f, ts_for(u), buffs, lo, hi, relic=cur_rel[0], spd0_lo=lo0, spd0_hi=hi0)
        def pick_relic(rs, arts):
            f2, L2 = art_flat(arts); best_r = (-1e18, cur_rel[0])
            for x in rcands:
                cur_rel[0] = x
                v = score_many([rs], fn_factory(f2, L2), tracked)[0]
                if v > best_r[0]: best_r = (v, x)
            cur_rel[0] = best_r[1]
            return best_r[1]
        # start with the artifacts that help the floors most (ACC lines), then iterate
        acc_line = {1: 407, 2: 408, 3: 409}.get(u.spec.get('acc_skill'), 0)
        attr = ELEM_ID[u.m['element']]; style = {v: k for k, v in STYLE.items()}.get(u.m['archetype'], 0)
        c1 = [a for a in apool if a['type'] == 1 and a['attr'] in (attr, 98)]
        c2 = [a for a in apool if a['type'] == 2 and a['style'] in (style, 98)]
        ufl = {k.upper() for k in (u.spec.get('floors') or {})} | {k.upper() for k in UNIT_FLOORS.get(u.m['name'], {})} | ({'DEF'} if u.spec.get('sonia_proof') else set())
        want_main = 'DEF' if ufl & {'DEF', 'DEF+'} else 'HP' if ufl & {'HP', 'HP+'} else None
        cur_arts = [max(c, key=lambda a: (a['L'].get(acc_line, 0), AMAIN[a['main']] == want_main, a['mainval'])) for c in (c1, c2) if c]
        best = (-1e18, None)
        width_ = SEARCH_QUICK if deep else search_width(team)   # the deep search only needs a start
        for it in range(3):
            f, L = art_flat(cur_arts)
            fn = fn_factory(f, L)
            sc, rs = beam(pool, fn, tracked, slot_ok, *width_, alts=alts_now if want_alts else None)
            if rs is None and getattr(fn, 'limit_prog', None) is not None:   # second search, steered toward the limits
                fn.floor_prog = fn.limit_prog
                sc, rs = beam(pool, fn, tracked, slot_ok, *width_, alts=alts_now if want_alts else None)
            if rs is None:
                if best[1] is None:
                    nt.append(f'{u.name}: no build meets the constraints (combat speed {lo}-{hi if hi < 10_000 else "any"} from the turn order and speed rules'
                                 + (f', "+" speed {usp0.get("min_plus", 0)}-{usp0.get("max_plus", "any")}' if (usp0 := u.spec.get("speed") or {}).get("min_plus") or usp0.get("max_plus") else '')
                                 + f', floors {u.spec.get("floors") or "none"})'
                                 + (f'; the speed window comes from: {"; ".join(dict.fromkeys(why))}' if why else '')
                                 + '. If the two speed ranges cannot both hold, loosen one of them.')
                break
            sc, rs = refine(rs, pool, fn, tracked, slot_ok)
            new_arts = pick_arts(u, rs, fn_factory, apool) or cur_arts
            old_rel = cur_rel[0]
            new_rel = pick_relic(rs, new_arts)
            f2, L2 = art_flat(new_arts)
            sc2 = score_many([rs], fn_factory(f2, L2), tracked)[0]
            if sc2 > best[0]: best = (sc2, rs, new_arts, new_rel); alts_best = list(alts_now)
            if [a['id'] for a in new_arts] == [a['id'] for a in cur_arts] and new_rel is old_rel: break
            cur_arts = new_arts
        deep_info = None
        if deep:
            def factory_(f, L, rel): cur_rel[0] = rel; return fn_factory(f, L)
            def repick_(rs, arts_, rel): cur_rel[0] = rel; a_ = pick_arts(u, rs, fn_factory, apool) or arts_; return a_, pick_relic(rs, a_)
            old = deep.get('start')
            if best[1] is not None and u.spec.get('deep_start'):   # the build of an earlier run, when it still meets every rule
                pr_ = [next((r for r in pool if r['id'] == i), None) for i in u.spec['deep_start'].get('runes') or ()]; pa_ = [next((a for a in apool if a['id'] == i), None) for i in u.spec['deep_start'].get('arts') or ()]
                if len(pr_) == 6 and all(pr_) and all(slot_ok(r) for r in pr_):
                    for a_ in ([pa_] if len(pa_) == len(best[2]) and all(pa_) else []) + [best[2]]:
                        rl_ = pick_relic(pr_, a_); sc0 = score_many([pr_], factory_(*art_flat(a_), rl_), tracked)[0]
                        if sc0 > best[0]: best = (sc0, pr_, a_, rl_)
            if old:   # the build it has now, scored under today's rules
                sc0 = score_many([old['runes']], factory_(*art_flat(old['arts']), old.get('relic')), tracked)[0]
                if sc0 >= best[0]: best = (sc0, old['runes'], old['arts'], old.get('relic'))
            if best[1] is not None and best[0] > -1e17:
                got = deep_gear(u, factory_, pool, slot_ok, (c1, c2), rcands, repick_, best, time.time() + max(5.0, float(u.spec.get('deep_seconds') or DEEP_SECONDS)))
                best, deep_info = got[:4], dict(got[4], held_spd=held_spd)
        if best[1] is None:
            return None
        sc, rs, ua, urel = best
        cur_rel[0] = urel
        f, L = art_flat(ua); fn = fn_factory(f, L)
        V = np.array([sum(r['v'] for r in rs)]); S = np.array([[r['set'] for r in rs]])
        counts = {st: (S == st).sum(1) for st in SETS}; nint = (S == INTANG).sum(1)
        st = {k: float(v[0]) for k, v in fn(V, counts, nint, S, detail=True).items()}
        acc_line_v = L.get({1: 407, 2: 408, 3: 409}.get(u.spec.get('acc_skill'), 0), 0)
        swift_on = int(st['spd']) - u.m['spd'] - int(V[0, SPD]) - (passive_stats(u.m)['spd'] if u.spec.get('passive_stats', True) and ctx.passive_stats_on else 0) - math.ceil(u.m['spd'] * (ctx.lead_pct(u, 'spd') + ctx.tower) - 1e-9) > 0
        swift_b = math.ceil(u.m['spd'] * 0.25 - 1e-9) if swift_on else 0  # as the monster screen shows it
        alts_out = []
        if alts_best:
            win_ = {r['id'] for r in rs}
            for lab_, ars_ in alts_best:
                if len({r['id'] for r in ars_} - win_) < 1: continue
                s_ = score_many([ars_], fn, tracked)[0]
                if s_ > -1e17: alts_out.append(dict(label=lab_, runes=ars_, score=float(s_)))
        return dict(deep=deep_info, alts=alts_out, score=float(sc), runes=rs, arts=ua, relic=urel, spd=int(st['spd']), spd0=int(st['spd0']), stats=st, rune_spd=int(V[0, SPD]), swift_b=max(0, swift_b), lo=lo, hi=hi, acc_art=acc_line_v,
                        buffs=sorted(buffs), skills=[s['slot'] for s in fn.skills], skill_objs=list(fn.skills), ignores_def=fn.ignores_def, def_rule=fn.def_rule, def_w=fn.def_w, ts=dict(ts_for(u)))
    def aura_pairs(res):
        # one Intangible rune finishes a set here too, when it is the build's only broken set (rule 2.13)
        c = Counter(r['set'] for r in res['runes'])
        broken = [k for k, n in c.items() if k != INTANG and n % (4 if k in FOUR_SETS else 2)]
        if c[INTANG] and len(broken) == 1: c[broken[0]] += 1
        return tuple(c[tsid] // 2 for tsid in (19, 20, 21, 22, 23))
    # unit "priority" (default 1): a higher number picks its runes before the others, whatever the listed order
    # (Zan 2026-12-20: e.g. in Temple of Chaos Deragron's damage is worth more than anyone else's on the team).
    only = team.get('_build_only')
    build_order = sorted(units, key=lambda x: (not x.spec.get('use_runes'), -x.priority))
    if any(u.priority != 1 for u in units):
        notes.append('Priority: runes were picked in this order: ' + ', '.join(f"{u.name} (x{u.priority:g})" if u.priority != 1 else u.name for u in build_order if not u.locked) + '.')
    todo = [u for u in build_order if not u.locked and (only is None or u.name in only)]
    snap = (set(used_r), set(used_a), Counter(team_sets), len(notes))
    def build_pass(seq):
        for u in seq:
            u.result = build_unit(u, used_r, used_a, team_sets)
            if u.result is None: log(f'{u.name}: no build fits'); continue
            used_r.update(r['id'] for r in u.result['runes']); used_a.update(a['id'] for a in u.result['arts'])
            for tsid, n in zip((19, 20, 21, 22, 23), aura_pairs(u.result)): team_sets[tsid] += n
            log(f"{u.name}: {u.goal} score {u.result['score']:,.0f}, in-game SPD +{u.result['rune_spd'] + u.result['swift_b']}, combat SPD {u.result['spd']}")
    build_pass(todo)
    for s_ in team['units'] if team.get('_deep') else ():   # the builds to start from are in place: everything is free again
        if '_deep_free' not in s_: continue
        u = byname[s_['name'].lower()]
        for d_ in (s_, u.spec) if u.spec is not s_ else (s_,):
            d_.pop('use_runes', None); was_free = d_.pop('_deep_free', {})
            for k_ in ('use_arts', 'relic'):
                d_.pop(k_, None)
                if was_free.get(k_) is not None: d_[k_] = was_free[k_]
    # Fallback (2026-12-22): when a monster gets no build, the whole team is built once more with the monsters that failed
    # going first (highest priority first), then everyone else in the usual order. The second try is kept only when more
    # monsters get a build (counted by priority); otherwise the first stands. Team "retry_failed": false turns it off.
    failed = [u for u in todo if u.result is None]
    if failed and len(todo) > 1 and team.get('retry_failed', True):
        first = ({u.name: u.result for u in todo}, set(used_r), set(used_a), Counter(team_sets), notes[snap[3]:])
        used_r.clear(); used_r.update(snap[0]); used_a.clear(); used_a.update(snap[1]); team_sets.clear(); team_sets.update(snap[2]); del notes[snap[3]:]
        for u in todo: u.result = None
        log('Some monsters got no build: trying again with ' + ', '.join(u.name for u in failed) + ' first')
        pinned = [u for u in todo if u.spec.get('use_runes')]
        seq2 = pinned + [u for u in failed if u not in pinned] + [u for u in todo if u not in pinned and u not in failed]
        build_pass(seq2)
        got = lambda res: sum(u.priority for u in todo if res.get(u.name))
        second = {u.name: u.result for u in todo}
        if got(second) > got(first[0]):
            notes.insert(snap[3], f"Build order: {', '.join(u.name for u in failed)} got no build when built in the usual order"
                         f" ({', '.join(u.name for u in todo)}), so the team was built again with {'it' if len(failed) == 1 else 'them'} first:"
                         f" {', '.join(u.name for u in seq2)}.")
        else:
            for u in todo: u.result = first[0][u.name]
            used_r.clear(); used_r.update(first[1]); used_a.clear(); used_a.update(first[2]); team_sets.clear(); team_sets.update(first[3])
            del notes[snap[3]:]; notes.extend(first[4])
            notes.append(f"Build order: building {', '.join(u.name for u in failed)} first did not get more monsters a build, so the first try stands.")
    # Trade-back pass (team "trade_back": true). The loop above is greedy: a unit built early keeps a rune even when a
    # unit built later needed it more. Here each unit, last built first, is rebuilt as if every other free unit's runes
    # were on the table; the units it would take from are then rebuilt without those runes. The trade is kept only when
    # the summed relative change in the units' own goal scores is above "trade_min_gain" (%, default 1), no unit loses
    # more than "trade_max_loss" (%, default 5; each unit's change is multiplied by its "priority", and the loss allowed
    # is scaled by taker priority / loser priority), every unit still meets its floors and speed rules, and nobody's
    # aura-set pairs (Fight etc.) change. The two percentages are this tool's own defaults, not a rule from the guides.
    if team.get('trade_back'):
        min_gain = float(team.get('trade_min_gain', TRADE_MIN_GAIN)) / 100
        max_loss = float(team.get('trade_max_loss', TRADE_MAX_LOSS)) / 100
        movable = [u for u in sorted(units, key=lambda x: -x.priority) if not u.locked and u.result and u.result['score'] > 0]
        held = lambda skip, key: {x['id'] for o in units if o is not skip and o.result for x in o.result[key]}
        ntrade = 0
        for sweep in range(int(team.get('trade_passes', 1))):
            changed = False
            for u in reversed(movable):
                log(f'Trade-back: checking {u.name}')
                old = u.result
                fixed_r = {r['id'] for o in units if o.locked and o.result for r in o.result['runes']}
                fixed_a = {a['id'] for o in units if o.locked and o.result for a in o.result['arts']}
                ideal = build_unit(u, fixed_r, fixed_a, old['ts'], quiet=True)
                if ideal is None or ideal['score'] <= old['score'] * (1 + min_gain) or aura_pairs(ideal) != aura_pairs(old): continue
                ir = {r['id'] for r in ideal['runes']}; ia = {a['id'] for a in ideal['arts']}
                victims = [o for o in movable if o is not u and ({r['id'] for r in o.result['runes']} & ir or {a['id'] for a in o.result['arts']} & ia)]
                saved = {o.name: o.result for o in [u] + victims}
                u.result = ideal; total = u.priority * (ideal['score'] / old['score'] - 1); ok = True
                for v in victims:
                    v.result = None      # its old runes are free for the rebuild, minus what others now hold
                    nv = build_unit(v, held(v, 'runes'), held(v, 'arts'), saved[v.name]['ts'], quiet=True)
                    if nv is None or aura_pairs(nv) != aura_pairs(saved[v.name]) or (nv.get('relaxed') or frozenset()) - (saved[v.name].get('relaxed') or frozenset()):
                        ok = False; v.result = saved[v.name]; break
                    v.result = nv; total += v.priority * (nv['score'] / saved[v.name]['score'] - 1)
                    if nv['score'] < saved[v.name]['score'] * (1 - max_loss * u.priority / v.priority): ok = False; break
                if ok and total > min_gain:
                    changed = True; ntrade += 1
                    parts = [f"{o.name} {saved[o.name]['score']:,.0f} to {o.result['score']:,.0f} ({(o.result['score'] / saved[o.name]['score'] - 1) * 100:+.1f}%)" for o in [u] + victims]
                    msg = (f"Trade-back: {u.name} took runes or artifacts from {', '.join(v.name for v in victims) or 'the free pool'}: " + '; '.join(parts)
                           + f". Kept because the changes add up to {total * 100:+.1f}%.")
                    notes.append(msg); log(msg)
                else:
                    for o in [u] + victims: o.result = saved[o.name]
            if not changed: break
        if not ntrade: notes.append('Trade-back: no swap between monsters improved the team, so the first-pass builds stand.')
        used_r.clear(); used_r.update(held(None, 'runes')); used_a.clear(); used_a.update(held(None, 'arts'))
    # Deep search (team "_deep", set by deep_pass): every build so far is a start. First each monster gets the best build the free
    # runes allow. Then each one is worked out with first pick of everything except what locked monsters hold: that says how far
    # its build is from the best it could ever have, and when the difference is worth it, it takes those runes and the monsters it
    # took them from are worked out again. A trade stands under the same rule as above, with a smaller gain needed (0.1%).
    if team.get('_deep'):
        pinned = {s_['name'] for s_ in team['units'] if s_.get('use_runes')}
        free_ = [u for u in sorted(units, key=lambda x: -x.priority) if not u.locked and u.name not in pinned and u.result and u.result['score'] > 0]
        others = lambda skip, key: {x['id'] for o in units if o is not skip and o.result for x in o.result[key]}
        aim_ = {u.name: u.result for u in free_}; gain_ = float(team.get('trade_min_gain', CHANGED.get('TRADE_MIN_GAIN', 0.1))) / 100
        loss_ = float(team.get('trade_max_loss', TRADE_MAX_LOSS)) / 100; was_ = {u.name: u.result['score'] for u in free_}
        def ts_now(u):   # the aura sets its teammates bring right now
            return {k_: sum(n_) for k_, n_ in zip((19, 20, 21, 22, 23), zip(*([(0,) * 5] + [aura_pairs(o.result) for o in units if o is not u and o.result and o.result.get('runes')])))}
        for u in free_:   # the first builds were scored with only the sets of monsters built before them
            if 'team_sets' in u.spec: continue
            r = u.result; ts_ = ts_now(u); st_, sc_ = build_stats(u, r['runes'], r['arts'], r.get('relic'), set(r['buffs']), ts=ts_)[3:]
            if np.isfinite(sc_) and sc_ > 0: r.update(ts=ts_, stats=st_, score=sc_, spd=int(st_['spd']), spd0=int(st_['spd0'])); was_[u.name] = sc_
        gear_tag = lambda r: (tuple(sorted(a['id'] for a in r['arts'])), (r.get('relic') or {}).get('id'))
        def dig(u, taken_r, taken_a, start):
            """build_unit with the deep search; the speed rules read the teammates, so u has no result meanwhile."""
            keep_ = u.result; u.result = None; ref_ = start or keep_ or aim_[u.name]
            try:
                got = build_unit(u, taken_r, taken_a, ts_now(u), quiet=True, deep=dict(start=start, auras=aura_pairs(ref_), **({'relaxed': start['relaxed']} if start and 'relaxed' in start else {})))
                if got: got['deep_seen'] = (frozenset(taken_r), ts_now(u))   # what its proof counts on
                return got
            finally: u.result = keep_
        for u in free_:
            log(f'Deep search: {u.name}')
            new = dig(u, others(u, 'runes'), others(u, 'arts'), u.result)
            if new and new['score'] >= u.result['score'] * (1 - 1e-9): u.result = new
        limit_ = {}
        if len(free_) > 1:   # with every teammate held, first pick is the search it just had
            held_r = {r['id'] for o in units if o not in free_ and o.result for r in o.result['runes']}; held_a = {a['id'] for o in units if o not in free_ and o.result for a in o.result['arts']}
            for u in reversed(free_):
                log(f'Deep search: {u.name} with first pick')
                best_ = dig(u, held_r, held_a, u.result)
                if not best_: continue
                limit_[u.name] = (best_['score'], (best_['deep'] or {}).get('bound'), gear_tag(best_), ts_now(u))
                old = u.result; ir = {r['id'] for r in best_['runes']}; ia = {a['id'] for a in best_['arts']}
                if best_['score'] <= old['score'] * (1 + gain_): continue
                losers = [o for o in free_ if o is not u and ({r['id'] for r in o.result['runes']} & ir or {a['id'] for a in o.result['arts']} & ia)]
                saved = {o.name: o.result for o in [u] + losers}; u.result = best_; total = u.priority * (best_['score'] / old['score'] - 1); ok = True
                for v in losers: aim_[v.name] = v.result; v.result = None
                for v in losers:
                    log(f'Deep search: {v.name} without the runes {u.name} would take')
                    nv = dig(v, others(v, 'runes'), others(v, 'arts'), None)
                    if nv is None or (nv.get('relaxed') or frozenset()) - (saved[v.name].get('relaxed') or frozenset()): ok = False; break
                    v.result = nv; ch = nv['score'] / saved[v.name]['score'] - 1; total += v.priority * ch
                    # a monster built for speed keeps its speed: 1% of it is worth more to a team than 1% of a teammate's score
                    if ch < -loss_ * u.priority / v.priority or (v.goal == 'speed' and nv['spd'] < saved[v.name]['spd']): ok = False; break
                if ok and total > gain_:
                    notes.append(f"Deep search: {u.name} took runes or artifacts from {', '.join(v.name for v in losers) or 'the free pool'}: "
                                 + '; '.join(f"{o.name} {(o.result['score'] / saved[o.name]['score'] - 1) * 100:+.1f}%" for o in [u] + losers) + f". Kept because the changes add up to {total * 100:+.1f}%.")
                else:
                    for o in [u] + losers: o.result = saved[o.name]
        for u in free_:
            own = u.result['deep'] = dict(u.result.get('deep') or dict(bound=None, tried=0)); own['gain'] = u.result['score'] / was_[u.name] - 1
            if u.name in limit_:   # first pick, in shares of the build it ended with
                top_, b_ = limit_[u.name][:2]; own['first_pick'] = max(0.0, top_ / u.result['score'] - 1); own['first_pick_limit'] = None if b_ is None else max(0.0, top_ * (1 + b_) / u.result['score'] - 1)
            # a teammate has given runes back, or brings other aura sets, since this build was proven: only the first-pick limit still holds
            seen_, ts_ = u.result.pop('deep_seen', (frozenset(), None))
            if own.get('bound') is not None and (ts_ != ts_now(u) or seen_ - others(u, 'runes')):
                same_ = u.name in limit_ and limit_[u.name][1] is not None and limit_[u.name][2:] == (gear_tag(u.result), ts_now(u))
                own['bound'] = max(0.0, limit_[u.name][0] * (1 + limit_[u.name][1]) / u.result['score'] - 1) if same_ else None
                if own['bound'] is not None and own['bound'] < 1e-9: own['bound'] = 0
            own['auras'] = bool(any(aura_pairs(u.result))); own['mates'] = len([o for o in units if o.result]) > 1
            if own.pop('ran_out', False) and own['bound'] != 0: own['wide'] = deep_wide(u)
            own['text'] = deep_text(u)
        used_r.clear(); used_r.update(others(None, 'runes')); used_a.clear(); used_a.update(others(None, 'arts'))
        for tsid in (19, 20, 21, 22, 23): team_sets[tsid] = 0
        for u in units:
            if u.result and u.result.get('runes'):
                for tsid, n in zip((19, 20, 21, 22, 23), aura_pairs(u.result)): team_sets[tsid] += n
    # Aura sets from the FINAL builds (project rule: count aura sets from the final builds). Each unit was searched with only
    # the Fight / Determination / Enhance / Accuracy / Tolerance sets of the units built BEFORE it, so the first unit built
    # saw none (found 2026-12-21 on a Dragons team: its kill checks came out a few percent short). Every finished build is
    # now rescored with everyone else's completed aura sets; a unit's own "team_sets" still wins. team "final_aura": false
    # turns it off.
    for u in units:   # the build that stands decides whether its minimums were relaxed
        if u.result and 'relaxed' in u.result: u.relaxed = u.result['relaxed']
    if team.get('final_aura', True) and only is None:
        prs = {u.name: aura_pairs(u.result) for u in units if u.result and u.result.get('runes')}
        tot = [sum(p_[i] for p_ in prs.values()) for i in range(5)]; changed_ = []
        for u in units:
            r = u.result
            if u.name not in prs or 'team_sets' in u.spec: continue
            ts_new = {tsid: tot[i] - prs[u.name][i] for i, tsid in enumerate((19, 20, 21, 22, 23))}
            if all(ts_new[k] == (r.get('ts') or {}).get(k, 0) for k in ts_new): continue
            fn_, L_, V_, st_, sc_ = build_stats(u, r['runes'], r['arts'], r.get('relic'), set(r['buffs']), ts=ts_new)
            if not np.isfinite(sc_): continue
            r.update(ts=ts_new, stats=st_, score=sc_, spd=int(st_['spd']), spd0=int(st_['spd0'])); changed_.append(u.name)
        if changed_ and any(tot):
            notes.append('Aura sets are counted from the final builds (' + ', '.join(f"{SETS[tsid]} x{n}" for tsid, n in zip((19, 20, 21, 22, 23), tot) if n)
                         + ' on the team): ' + ', '.join(changed_) + ' rescored with the sets of monsters built after them.')
    # The Fight bonus and the safe-kill score only choose the runes. From here on a score is the build's own damage or bulk.
    for u in units if only is None else ():
        r = u.result
        if not r or not r.get('runes') or not (getattr(u, 'fight_w', 0) or getattr(u, 'sole_kill', None) or getattr(u, 'both', None)): continue
        u.plain = True
        r['score'] = build_stats(u, r['runes'], r['arts'], r.get('relic'), set(r['buffs']), ts=r.get('ts'))[4]
        for a_ in r.get('alts') or []: a_['score'] = build_stats(u, a_['runes'], r['arts'], r.get('relic'), set(r['buffs']), ts=r.get('ts'))[4]
    for u in units:
        if not u.result or not u.result.get('relaxed'): continue
        st_ = u.result['stats']; al_ = art_flat(u.result['arts'])[1].get({1: 407, 2: 408, 3: 409}.get(u.spec.get('acc_skill'), 0), 0)
        want_ = {k_.upper(): v_ for k_, v_ in (u.spec.get('floors') or {}).items()}
        if (u.spec.get('speed') or {}).get('min_plus'): want_['SPD+'] = max(want_.get('SPD+', 0), u.spec['speed']['min_plus'])
        key_ = {**STYLE_KEYS, **SOFT_KEYS, 'CR+': 'cr_plus', 'CD+': 'cd_plus', 'RES+': 'res_plus', 'ACC+': 'acc_plus'}
        have_ = {k_: float(np.ravel(st_[key_[k_]])[0]) + (al_ if k_ in ('ACC', 'ACC+') else 0) for k_ in u.result['relaxed'] if k_ in want_}
        u.result['short'] = [dict(key=k_, want=float(want_[k_]), have=round(h_, 1)) for k_, h_ in sorted(have_.items()) if h_ < want_[k_] - 1e-6]
        if u.result['short'] and u.result['relaxed'] <= {str(k_).upper() for k_ in u.spec.get('target_floors') or []}:
            notes.append(f"{u.name}: " + ', '.join(f"{x_['key'].rstrip('+')} {x_['have']:,.0f} of the {x_['want']:,.0f} in the logged build" for x_ in u.result['short']) + '. It is a target, not a minimum: the planned kills count how often its debuffs land.')
        elif u.result['short']:
            notes.append(f"{u.name}: SHORT OF THE LOGGED BUILD: " + ', '.join(f"{x_['key'].rstrip('+')} {x_['have']:,.0f} of {x_['want']:,.0f}" for x_ in u.result['short'])
                         + '. No build from your free runes meets every logged number, so this is the closest one. The planned kills show whether it still works.')
    # final turn-order check
    check = None
    if booster and all(o.result for o in order):
        SB = booster[0].result['spd']
        fol = [(o.name, o.result['spd']) for o in order[1:]]
        ups = {o.name: o.result and art_flat(o.result['arts'])[1].get(206, 0) for o in order[1:]}
        ups['_team'] = ctx.buff_effect.get('spd', 0)   # e.g. Miriam's passive
        bad = [se for se in range(max(50, SB - 150), SB + 1) if simulate(SB, fol, se, ctx.tick, booster[1], booster[2], ups)[:len(order)] != ['B'] + [n for n, _ in fol]]
        check = dict(SB=SB, boost=booster[1], spdbuff=booster[2], ok=not bad, first_bad=bad[0] if bad else None, order=[o.name for o in order])
        if ctx.two_lead:   # same check without the speed lead (RTA: the lead can be banned or not picked)
            SB0 = booster[0].result['spd0']; fol0 = [(o.name, o.result['spd0']) for o in order[1:]]
            bad0 = [se for se in range(max(50, SB0 - 150), SB0 + 1) if simulate(SB0, fol0, se, ctx.tick, booster[1], booster[2], ups)[:len(order)] != ['B'] + [n for n, _ in fol0]]
            check.update(SB0=SB0, ok0=not bad0, first_bad0=bad0[0] if bad0 else None)
            check['ok'] = check['ok'] and not bad0
    if ctx.two_lead and order and all(o.result for o in order):
        seq0 = [o.result['spd0'] for o in order]
        if not booster and any(a <= b for a, b in zip(seq0, seq0[1:])):
            notes.append('Turn order BREAKS without the speed lead: ' + ', '.join(f"{o.name} {o.result['spd0']}" for o in order))
        notes.append('RTA: turn order checked both with the speed lead and without it (bans and the leader pick decide the lead). '
                     'Combat SPD without lead: ' + ', '.join(f"{o.name} {o.result['spd0']}" for o in order))
    # every faster_than / slower_than rule, checked on the finished builds
    for u in units:
        if not u.result: continue
        usp = u.spec.get('speed') or {}
        for key, word in (('faster_than', 'faster than'), ('slower_than', 'slower than')):
            o = byname.get(str(usp.get(key, '')).lower())
            if o and o.result:
                gap = (u.result['spd'] - o.result['spd']) * (1 if key == 'faster_than' else -1)
                need_ = gap_for(u, o) if key == 'faster_than' else gap_for(o, u)
                if gap < need_: notes.append(f"SPEED RULE BROKEN: {u.name} ({u.result['spd']}) must be {word} {o.name} ({o.result['spd']}) by {need_}")
    # the move order, checked on the finished builds: kept or tested runes can break it, and the kill odds then describe
    # another plan (2026-12-24: a Dragons team read 99.98% with the boss killer opening wave 1)
    done_ = [o for o in order if o.result]
    if any(a_.result['spd'] < b_.result['spd'] for a_, b_ in zip(done_, done_[1:])):
        notes.append('MOVE ORDER BROKEN: the plan is ' + ', '.join(o.name for o in done_) + ', but these builds move '
                     + ', '.join(f"{o.name} ({o.result['spd']})" for o in sorted(done_, key=lambda o: -o.result['spd']))
                     + '. The kill odds are for the order the builds really move in, not for the plan.')
    if ctx.content != 'rta':   # ties the player settles with the slot order (Zan 2026-12-22)
        tied = [(a_, b_) for a_, b_, g_ in SPD_PAIRS if a_.result and b_.result and a_.result['spd'] == b_.result['spd'] and b_ is not lead_u]
        if tied: notes.append('Same speed: put ' + '; '.join(f"{a_.name} in an earlier team slot than {b_.name} (both {a_.result['spd']})" for a_, b_ in dict.fromkeys(tied))
                              + '. Teammates with the same speed move in the order of their team slots, which you pick when you set up the team; the leader is in the first slot.')
    if keep:
        done = [u for u in units if u.result and u.uid in cur_spd]
        bad = [f"{a.name} {cur_spd[a.uid][0]} -> {a.result['spd']} vs {b.name} {cur_spd[b.uid][0]} -> {b.result['spd']}"
               for a in done for b in done if cur_spd[a.uid][0] > cur_spd[b.uid][0] and a.result['spd'] <= b.result['spd']]
        ladder = sorted(done, key=lambda x: -x.result['spd'])
        notes.append(('SPEED ORDER BROKEN: ' + '; '.join(bad) + '. ' if bad else 'Speed order kept: ') +
                     'combat SPD before -> after: ' + ', '.join(f"{x.name} {cur_spd[x.uid][0]} -> {x.result['spd']}" for x in ladder))
    if ctx.content == 'rta':
        full = [u.name for u in units if u.result and u.result.get('def_w', 1) == 1]
        notes.append(f'RTA DEF rule: bulk scored with DEF at {RTA_DEF_WEIGHT:.1%} (DEF breaks, DEF ignore and fixed damage), '
                     'except units whose skills scale on DEF; unit "def_weight" overrides.'
                     + (f" Full DEF value: {', '.join(full)}." if full else ''))
    ctx.speed_ladder = lad_ = speed_ladder(units, ctx, team, data)
    if lad_ and (ctx.content in ('rta', 'arena', 'siege', 'wgb') or team.get('speed_tiers')) and len(lad_['rows']) > 1:
        notes.append('Speed ladder ("+" speed, combat speed with towers only): ' + ', '.join(f"{r_['name']} +{r_['plus']} ({r_['speeds'][0]})" + (f" tier {r_['tier']}" if r_['tier'] else (' NO TIER' if lad_['tiers'] else '')) for r_ in lad_['rows']) + '.')
        for c_ in lad_['cases'][1:]:
            if c_['flips']: notes.append(f"Speed ladder: ORDER CHANGES with \"{c_['label']}\": " + '; '.join(f"{a_} ({sa_}) passes {b_} ({sb_})" for a_, b_, sa_, sb_ in c_['flips']) + '.')
        for c_ in lad_['cases']:
            if c_['ties']: notes.append(f"Speed ladder: same speed, so the order is a coin flip, with \"{c_['label']}\": " + '; '.join(f"{a_} and {b_} ({s_})" for a_, b_, s_ in c_['ties']) + '.')
        for r_ in lad_['rows']:
            if r_.get('want') and str(r_['want']).lower() != str(r_['tier'] or '').lower(): notes.append(f"Speed ladder: {r_['name']} was asked for tier {r_['want']} but ended at +{r_['plus']}" + (f" (tier {r_['tier']})" if r_['tier'] else '') + '.')
    to = None
    if team.get('kill_checks'):
        # a planned kill that names no DEF break source gets the teammates that can break DEF (Zan 2026-12-22)
        # (kills that name nobody get their attackers from the simulated moves below)
        auto_kills = [c_ for c_ in team['kill_checks'] if c_.get('_auto_atk')]
        team = dict(team, kill_checks=[dict(c_, attackers=[]) if c_.get('_auto_atk') else fill_def_break(units, ctx, [c_], team['kill_checks'])[0] for c_ in team['kill_checks']])
    else: auto_kills = []
    def set_auto(moves_, wave_=None):
        team['kill_checks'] = [auto_attackers(units, ctx, c_, moves_) if c_.get('_auto_atk') and not c_.get('attackers') and (wave_ is None or int(c_.get('wave') or 1) == wave_) else c_
                               for c_ in team['kill_checks']]
    def order_kills(moves_, wave_=None):
        """Fills in the kills that name nobody. A kill marked "after_previous" starts once the planned kill listed before it on
        the same wave is finished, because the moves up to then went to another enemy: "_after" is the move that finished it."""
        prev_ = None; out_ = []
        for c_ in team['kill_checks']:
            if wave_ is None or int(c_.get('wave') or 1) == wave_:
                if c_.get('after_previous') and prev_ is not None: c_ = dict(c_, _after=prev_)
                if c_.get('_auto_atk') and not c_.get('attackers'): c_ = auto_attackers(units, ctx, c_, moves_)
                at_ = attacker_moves(c_, moves_)
                prev_ = max(m_['n'] for m_ in at_) if at_ and None not in at_ else 10 ** 6   # never finished: no move is left for the next kill
            out_.append(c_)
        team['kill_checks'] = out_
    def trim(t_, end_):   # the longer order was only needed to find who finishes the kill
        if t_ and auto_kills: t_['moves'] = [m_ for m_ in t_['moves'] if m_['n'] <= max(show_, end_ or 0)]
    def ai_of(cks_):
        # skills the planned kills name are used first: a unit's debuff skill, then its attack skill. DEF break sources
        # filled in automatically come last, so they never change the order of skills the player named.
        d_ = {}
        for auto_ in (False, True):
            for c_ in cks_:
                for key_ in ('debuffs', 'attackers'):
                    for a_ in c_.get(key_) or []:
                        if a_.get('skill') and bool(a_.get('_auto')) == auto_ and not a_.get('_any'):
                            l_ = d_.setdefault(str(a_.get('unit', '')).lower(), [])
                            if a_['skill'] not in l_: l_.append(a_['skill'])
        return d_
    if team.get('turn_sim') is not None:
        ts_ = dict(team['turn_sim'] or {}); ai_ = ai_of(team.get('kill_checks') or [])
        show_ = int(ts_.get('turns') or TURN_SIM_TURNS)
        if auto_kills: ts_['turns'] = max(show_, 30)
        ts_['_kills'] = kills_of(units, team.get('kill_checks') or []); ts_['_ai'] = ai_; ts_['_order'] = [o.name for o in order]; ts_['_leader'] = team.get('leader')
        ctx.turn_results = to = turn_sim(units, ctx, ts_); ctx.wave_plans = {1: ts_}
        # whole run, wave by wave (Zan 2026-12-11: in Cairos the attack bars reset at each wave start, and cooldowns tick
        # at the end of the turn a skill is used and once more per stage). "waves": [{"name", "enemies": [...]}, ...] and
        # a kill check's "wave": n. A wave ends when its last planned kill is finished; the cooldowns left then, less one
        # tick, are what the next wave starts with.
        if ts_.get('waves'):
            wave_to = {}; cds_ = {}; acted_ = set(); sim_ = []
            for wi_, wv_ in enumerate(ts_['waves'], 1):
                cks_ = [c_ for c_ in team.get('kill_checks') or [] if int(c_.get('wave') or 1) == wi_]
                aiw_ = ai_of(cks_)
                plan_ = dict(ts_, name=str(wv_.get('name') or f'Wave {wi_}'), enemies=wv_.get('enemies') or [], _ai=aiw_, _kills=kills_of(units, cks_), spd_cap=wv_.get('spd_cap'), atb_effects=wv_.get('atb_effects', True))
                tw_ = turn_sim(units, ctx, dict(plan_, _cd=cds_, _acted=acted_)); ctx.wave_plans[wi_] = dict(plan_, _cd=cds_, _acted=set(acted_))
                if not tw_: break
                if auto_kills or any(c_.get('after_previous') for c_ in cks_):
                    order_kills(tw_['moves'], wi_); cks_ = [c_ for c_ in team['kill_checks'] if int(c_.get('wave') or 1) == wi_]
                end_ = None
                for c_ in cks_:
                    at_ = attacker_moves(c_, tw_['moves'])
                    if not at_ or None in at_: end_ = None; break
                    end_ = max([end_ or 0] + [m_['n'] for m_ in at_])
                if not cks_:      # no planned kill on this wave: take it as one move each (a speed team clears a wave in one round)
                    left_ = {u.name.lower() for u in units if u.result and u.result.get('runes')}; end_ = None
                    for m_ in tw_['moves']:
                        if m_['side'] == 'A': left_.discard(m_['name'].lower())
                        if not left_: end_ = m_['n']; break
                    tw_['assumed'] = True
                tw_.update(wave=wi_, name=str(wv_.get('name') or f'Wave {wi_}'), ends_at=end_,
                           cd_start={k_: dict(v_) for k_, v_ in cds_.items() if any(v_.values())})
                wave_to[wi_] = tw_
                sim_.append((dict(plan_, _acted=None), end_))
                nxt_ = carry_cooldowns(units, cds_, tw_['moves'], end_, acted_)
                cds_ = nxt_; trim(tw_, end_)
            if wave_to:
                ctx.speed_slack = speed_slack(units, ctx, sim_)
                if ctx.speed_slack: notes.append(slack_text(ctx.speed_slack))
                ctx.wave_results = wave_to; ctx.turn_results = to = wave_to[min(wave_to)]
                for wi_, tw_ in sorted(wave_to.items()):
                    if wi_ == min(wave_to): continue
                    mv_w = [m_ for m_ in tw_['moves'] if tw_['ends_at'] is None or m_['n'] <= tw_['ends_at']]
                    notes.append(f"Turn order, {tw_['name']} (bars reset; cooldowns carried over" + (': ' + '; '.join(f"{k_} " + ', '.join(f"S{s_} {v_} left" for s_, v_ in v2_.items() if v_) for k_, v2_ in tw_['cd_start'].items()) if tw_['cd_start'] else ': none') + '): '
                                 + ', '.join(f"{m_['n']}. {m_['name']}" + (f" S{m_['skill']}" if m_['skill'] else '') + (' (ENEMY)' if m_['side'] == 'E' else '') for m_ in mv_w)
                                 + (' (no planned kill on this wave, so it is taken as one move each)' if tw_.get('assumed') else '' if tw_['ends_at'] else ' (its planned kills do not finish within the simulated moves)')
                                 + ('. Attack bar skill effects are off on this wave (Necropolis boss: The Time of the Dead)' if tw_.get('atb_off') else '')
                                 + (f". Attack speed capped at {tw_['spd_cap']:g}" if tw_.get('spd_cap') else ''))
        if to and (auto_kills or any(c_.get('after_previous') for c_ in team.get('kill_checks') or [])) and not getattr(ctx, 'wave_results', None):
            order_kills(to['moves']); trim(to, max([a_.get('_n') or 0 for c_ in team['kill_checks'] for a_ in c_['attackers']] or [0]))
        if to:
            notes.append('Turn order (attack bar simulation, final speeds): ' + ', '.join(f"{m_['n']}. {m_['name']}" + (f" S{m_['skill']}" if m_['skill'] else '') + (' (ENEMY)' if m_['side'] == 'E' else '') for m_ in to['moves'])
                         + '. Not modelled: Violent procs, enemy skills, attack bar reduction, later waves.')
            if to['first_enemy']:
                notes.append(f"Turn order: the first enemy turn is {to['first_enemy']['name']} at move {to['first_enemy']['n']}." + (f" Still waiting for their first turn then: {', '.join(to['late'])}." if to['late'] else ' Every monster of the team has moved by then.'))
    if auto_kills: set_auto(None)   # no turn order simulated (or a wave it did not reach)
    if team.get('debuff_plan') is not None:
        dp_ = dict(team['debuff_plan'] or {})
        if to and not dp_.get('moves'): dp_['_order'] = [m_['name'] for m_ in to['moves'] if m_['side'] == 'A']
        ctx.debuff_results = dz = debuff_odds(units, ctx, dp_)
        en_ = dz['enemy']
        for mv in dz['moves']:
            if mv.get('error'): notes.append(f"Debuff odds: {mv.get('unit')}: {mv['error']}"); continue
            if not mv['effects']: continue
            notes.append(f"Debuff odds vs {en_.get('res', DEBUFF_DEFAULT_RES)}% RES" + (' with Will (immunity)' if en_.get('immunity') else '') + f": {mv['unit']} S{mv['skill']} ({mv['acc']:.0f} ACC, resisted {mv['resist']:.0%}"
                         + (f", glancing {mv['glance_chance']:.0%}" if mv['glance_chance'] else '') + '): '
                         + ', '.join(f"{e_['effect']} {e_['chance']:.0%}" + ('' if e_['rate_known'] else ' (rate not in the data, taken as 100)') for e_ in mv['effects'])
                         + (f"; immunity still up {mv['immunity_left']:.0%}" if en_.get('immunity') else ''))
    if team.get('kill_checks'):
        kc_ = json.loads(json.dumps(team['kill_checks']))
        to1_ = to
        def to_of(c_): return (getattr(ctx, 'wave_results', None) or {}).get(int(c_.get('wave') or 1), to1_)
        if to:
            time_debuffs(units, kc_, lambda c_: to_of(c_)['moves'])
            time_buffs(units, kc_, lambda c_: to_of(c_)['moves'])
            for c_ in kc_:   # a skill left on cooldown by an earlier wave is not one of the mixes of a monster that moves twice
                for a_ in c_.get('attackers') or []:
                    cl_ = (to_of(c_).get('cd_start') or {}).get(str(a_.get('unit', '')).lower())
                    if cl_: a_['_cooling'] = [s_ for s_, v_ in cl_.items() if v_]
        ctx.kill_plan = json.loads(json.dumps(kc_)); res, tot = kill_checks(units, ctx, kc_)
        if to:
            # when does each planned kill finish in the simulated order, and has an enemy moved by then?
            for r, c_ in zip(res, team['kill_checks']):
                if r.get('error'): continue
                need_ = {str(a_.get('unit', '')).lower() for a_ in c_.get('attackers') or []}; hits_at_ = attacker_moves(c_, to_of(c_)['moves'])
                done_ = max(hits_at_, key=lambda m_: m_['n']) if hits_at_ and None not in hits_at_ else None
                foes_ = [m_ for m_ in to_of(c_)['moves'] if m_['side'] == 'E' and (done_ is None or m_['n'] < done_['n'])]; foe_ = foes_[0] if foes_ else None
                r['kill_move'] = done_['n'] if done_ else None
                r['enemy_first'] = dict(name=foe_['name'], n=foe_['n']) if foe_ and (done_ is None or foe_['n'] < done_['n']) else None
                if done_ is None: r['turn_note'] = 'its attackers do not all get their turn within the simulated moves'
                elif r['enemy_first']: r['turn_note'] = f"{r['enemy_first']['name']} moves at move {r['enemy_first']['n']}, before the kill is finished at move {done_['n']}"
                else: r['turn_note'] = f"finished at move {done_['n']}, before any enemy turn"
                if c_.get('_auto_atk'):
                    r['auto_attackers'] = True; r['enemy_turns'] = len(foes_); r['one_enemy'] = bool(c_.get('_one_enemy'))
                    if done_: r['turn_note'] = (f"finished at move {done_['n']}, " if r['chance'] >= 0.99 else f"not certain by move {done_['n']}, ") + (f"after {len(foes_)} enemy turn{'s' if len(foes_) != 1 else ''}" if foes_ else 'before any enemy turn')
                elif r['enemy_first']: r['enemy_turn'] = 1.0
                # the player's plan waits for a bomb or continuous damage after its last hit
                wait_ = int((c_.get('attackers') or [{}])[-1].get('enemy_turns') or 0)
                if wait_ and done_ is not None: r['turn_note'] = ('last hit' if not r['enemy_first'] else f"{r['enemy_first']['name']} moves before the last hit") + f" at move {done_['n']}, then the plan waits for {wait_} enemy turn{'s' if wait_ != 1 else ''}"
                if (r['enemy_first'] or done_ is None or wait_) and to['fails']:
                    r['chance_no_turns'] = r['chance']; r['chance'] = 0.0
                late_ = late_finisher(units, ctx, c_, r, to_of(c_)['moves'])
                if late_: r['late_finisher'] = late_
                # teammates that also move before the enemy's first turn but are not in this kill (Zan 2026-12-23: a
                # Zaiross plan without Liam read 0% while Liam finishes it in the game). Adding one changes later waves too:
                # a skill used here can still be on cooldown there.
                inkill_ = set(need_)
                for a_ in c_.get('attackers') or []:
                    for w_ in a_.get('with') or []: inkill_.add(str(w_.get('unit', '')).lower())
                free_ = []; again_ = []; cnt_ = Counter()
                listed_ = Counter(str(a_.get('unit', '')).lower() for a_ in c_.get('attackers') or [])
                for m_ in to_of(c_)['moves']:
                    if m_['side'] == 'E': break
                    if m_['n'] <= (c_.get('_after') or 0): continue   # spent on the enemy before this one
                    k_ = m_['name'].lower(); cnt_[k_] += 1
                    if k_ not in inkill_:
                        if m_['name'] not in free_: free_.append(m_['name'])
                    # a monster in the kill that moves more often than the kill lists it (a self attack bar refill: Luna's
                    # S3 at full HP; Zan 2026-12-24 retest: a Zaiross plan without Luna's second move read 0%)
                    elif k_ in need_ and cnt_[k_] > listed_[k_]: again_.append(dict(unit=m_['name'], n=m_['n'], skill=m_['skill']))
                if free_: r['also_move'] = free_
                if again_ and not c_.get('_auto_atk'): r['moves_again'] = again_   # an auto kill already lists the simulated moves
                # wave by wave: is the planned skill really the one used at that move? (a skill used in an earlier wave
                # can still be on cooldown: Zan's Punisher's Crypt plan needs Julie S3 ready on waves 1 and 3)
                if getattr(ctx, 'wave_results', None):
                    tw_ = to_of(c_); r['wave'] = tw_.get('wave'); bad_ = []
                    for a_, m3_ in zip(c_.get('attackers') or [], hits_at_):
                        an_ = str(a_.get('unit', '')).lower()
                        fw_ = byname[an_].follow if an_ in byname else None   # Tempest comes on the move of the skill it follows
                        if fw_ and m3_ and a_.get('skill') == fw_['slot'] and m3_['skill'] in fw_['after']: continue
                        if m3_ and a_.get('skill') and m3_['skill'] != a_['skill'] and not (an_ in byname and moves_twice(byname[an_])):
                            left_ = (tw_.get('cd_start') or {}).get(an_, {}).get(a_['skill'], 0)
                            bad_.append(f"{m3_['name']} uses S{m3_['skill']} at move {m3_['n']}, not S{a_['skill']}" + (f" (S{a_['skill']} is still on cooldown from an earlier wave: {left_} turn{'s' if left_ != 1 else ''} left)" if left_ else ''))
                    if bad_:
                        r['skill_note'] = '; '.join(bad_)
                        if r.get('chance_no_turns') is None: r['chance_no_turns'] = r['chance']
                        r['chance'] = 0.0
        # back at full HP for the next use? (reflect damage from the final build, every finished Shield set counted)
        for u in units:
            fh2_ = getattr(u, 'full_hp', None); ru_ = u.result
            if not fh2_ or not ru_ or not ru_.get('runes'): continue
            f_, L_ = art_flat(ru_['arts']); fn_ = make_fn(u, ctx, L_, f_, ru_.get('ts') or {}, set(ru_['buffs']), 0, 10_000, relic=ru_.get('relic'))
            st_ = ru_['stats']; H_ = float(np.ravel(st_['hp'])[0]); shl_ = sum(SHIELD_SET * v.m['hp'] * shield_sets(v.result['runes']) for v in units if v.result and v.result.get('runes'))
            steps_ = [(float(np.ravel(l_)[0]), n_) for l_, n_ in reflect_steps(fh2_, fn_.damage, st_, ctx.target)]
            for j_, (w_, _, needs_) in enumerate(fh2_['steps']):
                if not needs_ or not any(l_ for l_, _ in steps_[:j_]): continue
                miss_ = float(full_hp_walk(H_, [(l_, i_ == j_) for i_, (l_, _) in enumerate(steps_[:j_ + 1])], shl_, fh2_['heal']))
                lost_ = sum(l_ for l_, _ in steps_[:j_])
                info_ = dict(unit=u.name, skill=fh2_['skill'], hp=H_, reflect=lost_, shield=shl_, heal=fh2_['heal'], waves=j_, missing=miss_)
                for r, c_ in zip(res, kc_):
                    if int(c_.get('wave') or 1) != w_ or r.get('error') or not any(p_['unit'] == u.name and p_['skill'] == fh2_['skill'] for p_ in r['parts']): continue
                    r['full_hp'] = info_
                    if miss_ > 1e-9:
                        if r.get('chance_no_turns') is None: r['chance_no_turns'] = r['chance']
                        r['chance'] = 0.0
        if tot is not None:
            tot = 1.0
            for r in res: tot *= r.get('chance', 0.0)
        # kills that rely on one skill of a unit in auto (Zan 2026-12-22: units in auto pick skills at random): the chance
        # if that unit uses each of its other damage skills there instead; reported, not counted in the rate
        for r, c_ in zip(res, kc_):
            if r.get('error') or r.get('chance', 0) < 0.05: continue
            seq_ = bool(c_.get('_after'))   # the boss right after another planned kill: few hits, each one matters
            if c_.get('_auto_atk') and r['target'].get('boss') and not (seq_ and len(c_.get('attackers') or []) <= 2): continue   # a list of simulated moves, not a plan on one skill
            rel_ = []
            for j_, a_ in enumerate(c_.get('attackers') or []):
                au_ = byname.get(str(a_.get('unit', '')).lower())
                if not au_ or not a_.get('skill') or (au_.skill(a_['skill']) or {}).get('after') or (a_['skill'] == 1 and not seq_ and len(c_['attackers']) > 1) or SURE_SKILL.get(au_.name) == a_['skill'] or moves_twice(au_): continue
                alts_ = []
                for s_ in au_.dmg_skills:
                    if s_['slot'] == a_['skill']: continue
                    c2_ = json.loads(json.dumps(c_)); c2_['attackers'][j_]['skill'] = s_['slot']; c2_.pop('_worst_pass', None)
                    try: r2_ = kill_checks(units, ctx, [c2_], max(2000, KILL_SAMPLES // 4))[0][0]
                    except Exception: continue
                    if not r2_.get('error'): alts_.append((s_['slot'], r2_['chance'], r2_['low'], r2_['need']))
                if alts_:
                    w_ = min(alts_, key=lambda x: x[1])
                    if w_[1] < r['chance'] - 0.01: rel_.append(dict(unit=au_.name, skill=a_['skill'], alt=w_[0], chance=w_[1], low=w_[2], need=w_[3], alone=len(c_['attackers']) == 1, buffs=sorted((set(au_.result['buffs']) | set(a_.get('_add') or ())) - set(a_.get('_drop') or ()))))
            if rel_: r['relies_on'] = rel_
        # a passive that ignores DEF by the speed lead over a boss (Agrius): say so when the build falls just short of all of it
        for r, c_ in zip(res, kc_):
            if r.get('error') or not r['target'].get('boss'): continue
            for a_ in c_.get('attackers') or []:
                au_ = byname.get(str(a_.get('unit', '')).lower())
                rule_ = next((IGNORE_DEF_RULES[p_['name']] for p_ in au_.passives if IGNORE_DEF_RULES.get(p_['name'], ('',))[0] == 'boss_spd'), None) if au_ and au_.result and au_.result.get('arts') is not None else None
                if not rule_ or any(q_['unit'] == au_.name for q_ in r.get('def_ignored') or []): continue
                bf_ = (set(au_.result['buffs']) | set(a_.get('_add') or ())) - set(a_.get('_drop') or ())
                m_ = buff_mult(30, art_flat(au_.result['arts'])[1].get(206, 0), ctx.buff_effect.get('spd', 0)) if 'spd_up' in bf_ else 1
                want_ = float(r['target'].get('spd') or 175) * (0.7 if r['target'].get('slow') else 1) + rule_[1]
                sh_ = 1 - (want_ - au_.result['spd'] * m_) / rule_[1]
                if 0.5 < sh_ < 1 - 1e-9: r.setdefault('def_ignored', []).append(dict(unit=au_.name, share=sh_, more=math.ceil(want_ / m_ - 1e-9) - au_.result['spd']))
        # a kill that reads short: would it pass if a listed unit used another of its damage skills there? (Zan 2026-12-24:
        # a tester's Zaiross read 0% while it never failed; units in auto pick skills at random, and Julie favours S2 there.)
        # Reported, not counted in the rate: the other skill may be on cooldown, and auto may not pick it.
        for r, c_ in zip(res, kc_):
            if r.get('error') or r.get('chance', 1) >= 0.99: continue
            if c_.get('_auto_atk') and r['target'].get('boss'): continue
            bw_ = []
            for j_, a_ in enumerate(c_.get('attackers') or []):
                au_ = byname.get(str(a_.get('unit', '')).lower())
                if not au_ or not a_.get('skill') or SURE_SKILL.get(au_.name) == a_['skill']: continue
                best_ = None
                # a skill still on cooldown when this wave starts (used in an earlier wave) is not an option here
                cd0_ = (((getattr(ctx, 'wave_results', None) or {}).get(int(c_.get('wave') or 1)) or {}).get('cd_start') or {}).get(au_.name.lower(), {})
                for s_ in au_.dmg_skills:
                    if s_['slot'] == a_['skill'] or (cd0_.get(s_['slot']) or 0) > 0: continue
                    c2_ = json.loads(json.dumps(c_)); c2_['attackers'][j_]['skill'] = s_['slot']; c2_.pop('_worst_pass', None)
                    try: r2_ = kill_checks(units, ctx, [c2_], max(2000, KILL_SAMPLES // 4))[0][0]
                    except Exception: continue
                    if not r2_.get('error') and (best_ is None or r2_['chance'] > best_[1]): best_ = (s_['slot'], r2_['chance'], r2_['expected'])
                if best_ and best_[1] > r['chance'] + 0.01:
                    bw_.append(dict(unit=au_.name, skill=a_['skill'], alt=best_[0], chance=best_[1], expected=best_[2]))
            if bw_: r['better_with'] = sorted(bw_, key=lambda x: -x['chance'])
            # what this check takes as given that real runs often beat (Zan 2026-12-24: tell players the prediction is
            # cautious). Damage per hit is not one of them: on a tester's recorded Zaiross run it came out about 2% HIGH in total
            # (each hit within about 5%, either way), so the caution is in the plan, listed here only where it applies.
            why_ = []
            if r.get('worst'): why_.append('a random team-up is counted with the weakest partner joining every time')
            if r.get('moves_again'): why_.append('a unit that moves again before the enemy (' + ', '.join(g_['unit'] for g_ in r['moves_again']) + ') is not counted')
            if r.get('also_move'): why_.append('teammates that also move before the enemy (' + ', '.join(r['also_move']) + ') are not counted')
            if r.get('better_with'): why_.append('each unit is taken to use the skill the plan names, and a stronger one would change the result')
            if why_: r['cautious'] = why_
        ctx.kill_results = (res, tot)
        for r in res:
            if r.get('error'): notes.append(f"Kill check {r['name']}: could not be worked out ({r['error']})"); continue
            who = ' then '.join((f"(team-up) {p_['unit']} S{p_['skill']}" + (f" pulled {p_['pull_chance']:.0%}" if p_.get('pull_chance', 1) < 1 else '')) if p_.get('team_up_of') else f"{p_['unit']} S{p_['skill']}" for p_ in r['parts'])
            for d_ in r.get('debuffs') or []:
                if d_.get('late'):
                    notes.append(f"Kill check {r['name']}: {d_['unit']}{'' if d_.get('any_skill') else ' S' + str(d_['skill'])} {d_['late']}, so its {DEBUFF_LABEL.get(d_['effect'], d_['effect'])} is NOT counted. Make {d_['unit']} move before the hits that need it, or set its skill order with \"ai\"."); continue
                notes.append(f"Kill check {r['name']}: {d_['unit']} S{d_['skill']} lands {DEBUFF_LABEL.get(d_['effect'], d_['effect'])} {d_['chance']:.0%} of the time (skill rate {d_['rate']:.0f}%"
                             + ('' if d_['rate_known'] else ', not in the data so taken as 100') + f", ACC {d_['acc']:.0f} against RES {r['target'].get('res', KILL_DEFAULT_RES)}: resisted {d_['resist']:.0%}"
                             + (f", glancing {d_['glance_chance']:.0%}" if d_['glance_chance'] else '') + ')'
                             + ('' if d_.get('from_hit', 1) <= 1 else f". It counts for the later hits of that same skill" if d_['from_hit'] > sum(1 for p_ in r['parts'] if not p_.get('team_up_of')) else f". It counts from hit {d_['from_hit']} on"))
            if r.get('auto_attackers'):
                notes.append(f"Kill check {r['name']}: nobody was named, so the hits come from the simulated turn order (each monster using its highest ready skill). In auto most monsters pick skills at random, so real runs vary.")
                if r.get('one_enemy'): notes.append(f"Kill check {r['name']}: this counts single-target hits, all on this one enemy. The other enemies on that wave need hits of their own, and in auto the team may split its hits.")
            tu_ = [f"{p_['unit']} with {p_['team_up_of']}" for p_ in r['parts'] if p_.get('team_up_auto')]
            fam_ = {u.name for u in units if any(team_up_pair(u, x) for x in units)}
            tc_ = []; lead_ = None
            for p_ in r['parts']:
                if not p_.get('team_up_of'): lead_ = f"{p_['unit']} S{p_['skill']}"
                elif p_.get('team_up_auto') and p_['team_up_of'] not in fam_ and lead_ not in tc_: tc_.append(lead_)
            if tc_: notes.append(f"Kill check {r['name']}: {', '.join(tc_)} calls allies to attack together, so their skill 1 hits were added. Who joins is random.")
            tu_ = [x_ for x_, p_ in zip(tu_, [p_ for p_ in r['parts'] if p_.get('team_up_auto')]) if p_['team_up_of'] in fam_]
            if tu_:
                notes.append(f"Kill check {r['name']}: Boomerang Warriors and Chakram Dancers attack together, so these skill 1 hits were added: {', '.join(tu_)}.")
            au_ = [d_ for d_ in r.get('debuffs') or [] if d_.get('auto')]
            if au_:
                oa_ = [d_['unit'] for d_ in au_ if d_.get('order_assumed') and not d_.get('late')]
                notes.append(f"Kill check {r['name']}: no DEF break source was named, so it is filled in from the team: " + ', '.join(f"{d_['unit']} (every skill breaks DEF, so its first move)" if d_.get('any_skill') else f"{d_['unit']} S{d_['skill']}" for d_ in au_)
                             + '. It counts only as often as it lands, and only for the hits after that move'
                             + (f". No turn order is simulated, so {' and '.join(dict.fromkeys(oa_))} {'is' if len(set(oa_)) == 1 else 'are'} taken to move before the first hit: add enemy speeds (\"turn_sim\") to check it" if oa_ else '') + '.')
            if r.get('def_break_unplanned'):
                notes.append(f"Kill check {r['name']}: not counted as DEF break sources: {', '.join(r['def_break_unplanned'])}. No planned kill names that skill, and units in auto pick skills at random. Name it under \"DEF break must land from\" if your plan uses it.")
            if r.get('def_break_assumed'):
                notes.append(f"Kill check {r['name']}: DEF break is ASSUMED to be up for every hit ({r['def_break_assumed']}), so its landing chance and move order are not checked. Name the monster that breaks DEF in this kill, or leave \"DEF break on enemy\" automatic, to have it checked.")
            for eff_ in ('def_break', 'brand', 'buff_block'):
                src_ = [d_ for d_ in r.get('debuffs') or [] if d_['effect'] == eff_ and not d_.get('late')]
                if len(src_) > 1:
                    miss_ = 1.0
                    for d_ in src_: miss_ *= 1 - d_['chance']
                    notes.append(f"Kill check {r['name']}: {len(src_)} sources of {DEBUFF_LABEL.get(eff_, eff_)} ({', '.join(d_['unit'] + ' S' + str(d_['skill']) for d_ in src_)}): at least one lands {1 - miss_:.0%} of the time by the last hit.")
            for p_ in r['parts']:
                if p_.get('leave_under') is not None:
                    notes.append(f"Kill check {r['name']}: after {p_['unit']} S{p_['skill']} the target must be at or under {p_['leave_under']:g}% HP (the hits so far must deal {p_['leave_needs']:,.0f}). "
                                 f"It is in {p_['leave_chance']:.1%} of runs: typically {p_['left_share']:.0%} HP is left, unlucky 1 in 100: {p_['left_share_unlucky']:.0%}. A run that misses it counts as failed.")
            if r.get('enemy_turn') and r.get('enemy_turn') > 0.0005:
                notes.append(f"Kill check {r['name']}: the target survives the planned hits in {r['enemy_turn']:.1%} of runs and gets a turn"
                             + (f", typically with {r['left_when_alive']:.0%} HP left (1 in 10 of those: {r['left_when_alive_p90']:.0%} or more)" if r.get('left_when_alive') is not None else '')
                             + ". Whether that loses the run depends on the content (a crystal turn in Giant's Keep does; in Dragon's Lair it is usually a slower run).")
            for l_ in dot_bomb_text(r): notes.append(f"Kill check {r['name']}: {l_}")
            if r.get('first_break'):
                fb_ = r['first_break']
                notes.append(f"Kill check {r['name']}: the first DEF break roll ({fb_['source']}) lands {fb_['lands']:.0%}: the kill happens {fb_['kill_if_lands']:.1%} of the time when it lands and {fb_['kill_if_misses']:.1%} when it misses.")
            if r.get('late_finisher'):
                q_ = r['late_finisher']
                notes.append(f"SLOW FINISHER on {r['name']}: {q_['after']} does not kill it alone and {q_['unit']} finishes it at move {q_['move']}, waiting for {' and '.join(q_['idle'])}, not needed there. "
                             f"With {q_['unit']} moving right after {q_['after']} it would be done at move {q_['could']}. Change the move order, then check the other waves again.")
            if r.get('moves_again') and r.get('chance', 1) < 0.99:
                notes.append(f"Kill check {r['name']}: " + '; '.join(f"{g_['unit']} moves again at move {g_['n']}" + (f" (S{g_['skill']})" if g_['skill'] else '') for g_ in r['moves_again'])
                             + " before the enemy's first turn, which this kill does not list. If that move hits the target in the game, add it to the kill.")
            if r.get('also_move') and r.get('chance', 1) < 0.99:
                notes.append(f"Kill check {r['name']}: {', '.join(r['also_move'])} also {'moves' if len(r['also_move']) == 1 else 'move'} before the enemy's first turn but {'is' if len(r['also_move']) == 1 else 'are'} not in this kill. If they hit it in the game, add them; a skill used here may still be on cooldown in a later wave.")
            for q_ in r.get('better_with') or []:
                notes.append(f"Kill check {r['name']}: with {q_['unit']} using S{q_['alt']} instead of S{q_['skill']} it would happen {q_['chance']:.1%} of the time (about {q_['expected']:,.0f} damage). Units in auto pick skills at random, so in your runs it may already pass when S{q_['alt']} is ready.")
            if r.get('cautious'):
                notes.append(f"Kill check {r['name']}: this reading is cautious: " + '; '.join(r['cautious']) + ". Damage per hit has matched real runs within about 5% either way, so if this kill works in your runs, these are the likely reasons.")
            if r.get('mixes'):
                r['mix_note'] = mix_text(r); notes.append(f"Kill check {r['name']}: {r['mix_note']}")
            for q_ in r.get('relies_on') or []:
                notes.append(f"Kill check {r['name']}: relies on {q_['unit']} using S{q_['skill']}. Units in auto pick skills at random; with S{q_['alt']} there instead it happens {q_['chance']:.1%} of the time (unlucky 1 in 100: {q_['low']:,.0f} against {q_['need']:,.0f} HP).")
            for q_ in r.get('def_ignored') or []:
                notes.append(f"Kill check {r['name']}: TOO SLOW TO IGNORE ALL DEF: {q_['unit']} ignores {q_['share']:.1%} of this boss's DEF. The rest needs about {q_['more']} more combat speed (or a higher SPD increasing effect), and the last few percent matter a lot for damage.")
            for p_ in r['parts']:
                for w_ in p_.get('buffs_missing') or []: notes.append(f"Kill check {r['name']}: {w_}, so it is NOT counted.")
            notes.append(f"Kill check {r['name']}: {who} deal about {r['expected']:,.0f} (unlucky 1 in 100: {r['low']:,.0f}) against {r['need']:,.0f} HP: happens {r['chance']:.1%} of the time" + (f". Turn order: {r['turn_note']}" + (' (counted as a failed run)' if r.get('chance_no_turns') is not None else '') if r.get('turn_note') else ''))
            eb_ = [p_ for p_ in r['parts'] if p_.get('effects_bonus', 1.0) != 1.0]
            if eb_: notes.append(f"Kill check {r['name']}: counted with {r['target'].get('_effects', '?')} harmful effects on the target: " + ', '.join(f"{p_['unit']} S{p_['skill']} x{p_['effects_bonus']:.2f}" for p_ in eb_) + '.')
            if r.get('need_pct') is not None:
                notes.append(f"Kill check {r['name']}: the goal is {r['need_pct']:g}% of the target's max HP ({r['need']:,.0f}), not a kill. The listed hits take about {r['share']:.0%} of its HP (unlucky 1 in 100: {r['share_low']:.0%}).")
            if r.get('skill_note'):
                notes.append(f"Kill check {r['name']}: {r['skill_note']}. The planned hit does not happen, so this kill counts as failed.")
            if r.get('full_hp'): notes.append(f"Kill check {r['name']}: " + full_hp_text(r['full_hp']))
            if r.get('counter_after_hits'):
                notes.append(f"Kill check {r['name']}: the target counterattacks after hit {r['counter_after_hits']} (Fend Off). This plan lands {r['hits']} hits" + (f", and the target is still alive after hit {r['counter_after_hits']} in {r['counter_chance']:.0%} of runs: expect the counterattack. Use fewer, bigger hits." if r['counter_chance'] > 0.005 else ', and it is dead before the counterattack.'))
            if r.get('worst'):
                notes.append(f"Kill check {r['name']}: the team-up pulls are random, so the chance above is the WORST case ({', '.join(r['worst']['pulled']) or 'nobody'} pulled: about {r['worst']['expected']:,.0f} damage). With average pulls it happens {r['chance_avg']:.1%} of the time.")
        if tot is not None:
            notes.append(f"Expected success rate: {tot:.1%} that every planned kill happens (each hit rolls crit, glancing and +-{DAMAGE_ROLL * 100:g}% damage; listed debuffs count only as often as they land; " + ('the simulated turn order decides which debuffs are up in time' + ('' if to['fails'] else ', and an enemy turn before a kill is flagged but not counted as a failure') if to else 'enemy turns are not counted') + ")" + ('' if tot >= RELIABLE_RATE else f'. Under the {RELIABLE_RATE * 100:g}% a reliable team needs.'))
    # upgrade hunt (rule 2.22: once a team is built, hunt held grinds ranked by how much each lowers the fail chance).
    # Each grindable line of each picked rune is tried with the best grindstone held for that set and stat, at the
    # middle of its range, only where that beats the line's current grind. Ranked by the gain in the success rate when
    # the team has planned kills, else by the gain in the monster's goal score.
    if team.get('upgrade_hunt'):
        held = held_grinds(acc.D); gems = {} if team.get('upgrade_hunt') == 'grinds' else held_gems(acc.D)
        kc2 = kc_ if team.get('kill_checks') else None
        def rate_(): return kill_checks(units, ctx, json.loads(json.dumps(kc2)), 6000)[1] if kc2 else None
        def best_(tab, pool_, set_, stat):
            a_, b_ = tab.get((pool_, set_, stat)), tab.get((pool_, 99, stat))
            if a_ and b_: return a_ if GEM_GRADES.index(a_) >= GEM_GRADES.index(b_) else b_
            return a_ or b_
        base_rate = rate_(); cands = []; debuffers = {d_.get('unit') for c_ in (kc2 or []) for d_ in c_.get('debuffs') or []}
        for u in units:
            if not u.result or u.locked or not u.result.get('runes'): continue
            buffs_ = set(u.result['buffs']); rs0 = list(u.result['runes']); sc0 = u.result['score']
            def add_(i_, r_, deltas, **kw):
                v2 = r_['v'].copy()
                for ix_, dv_ in deltas: v2[ix_] += dv_
                rs2 = rs0[:i_] + [dict(r_, v=v2)] + rs0[i_ + 1:]
                st2, sc2 = build_stats(u, rs2, u.result['arts'], u.result.get('relic'), buffs_, ts=u.result.get('ts'))[3:5]   # the aura sets this build was scored with
                cands.append(dict(unit=u.name, slot=r_['slot'], rune_id=r_['id'], set=SETS.get(r_['set'], str(r_['set'])) if isinstance(SETS, dict) else str(r_['set']),
                                  score_gain=sc2 / sc0 - 1 if sc0 else 0.0, rate=None, rate_gain=None, shared=acc.uses('r', r_['id']),
                                  _u=u, _i=i_, _d=deltas, _st=st2, **kw))
            for i_, r_ in enumerate(rs0):
                raw = r_['raw']; pool_ = 'anc' if raw['class'] > 10 else 'reg'; secs = raw['sec_eff']
                for li_, s_ in enumerate(secs):
                    stat = s_[0]; cur = s_[3] if len(s_) > 3 else 0
                    if stat not in GRIND_RANGE[pool_]['legend']: continue
                    grade = held.get((pool_, raw['set_id'], stat)); g99 = held.get((pool_, 99, stat))
                    grade = 'legend' if 'legend' in (grade, g99) else grade or g99
                    if not grade: continue
                    lo_, hi_ = GRIND_RANGE[pool_][grade][stat]; mid = (lo_ + hi_) // 2
                    if mid <= cur: continue
                    if stat == 8 and len(acc.uses('r', r_['id'])) > 1: continue   # never grind SPD on a rune several saved decks share (Mozes, project rule)
                    add_(i_, r_, [(IDX[stat], mid - cur)], kind='grind', line=li_, stat=ST[stat], grade=grade, grind_now=cur, grind_to=mid, changes_speed=stat == 8)
                # gems: one gemmed line per rune (an existing gem is the only line that can be regemmed); the new stat may
                # not be the main stat, the innate or another line; slot 1 takes no DEF line and slot 3 no ATK line.
                # A regem to the same stat keeps the grind; any other gem loses it, and the best held grind is put on.
                if not gems: continue
                gemmed = [li_ for li_, s_ in enumerate(secs) if len(s_) > 2 and s_[2]]
                taken = {raw['pri_eff'][0]} | ({raw['prefix_eff'][0]} if raw.get('prefix_eff') and raw['prefix_eff'][0] else set())
                for li_ in (gemmed[:1] if gemmed else range(len(secs))):
                    s_ = secs[li_]; old = s_[0]; oldv = s_[1]; oldg = s_[3] if len(s_) > 3 else 0
                    for new_ in ST:
                        if new_ in taken or (new_ != old and any(x_[0] == new_ for x_ in secs)): continue
                        if (r_['slot'] == 1 and new_ in (5, 6)) or (r_['slot'] == 3 and new_ in (3, 4)): continue
                        if old == 8 and new_ != 8: continue           # never gem a SPD line away: it would break the tune
                        if new_ == 8 and len(acc.uses('r', r_['id'])) > 1: continue   # no new SPD on a rune several decks share
                        grade = best_(gems, pool_, raw['set_id'], new_)
                        if not grade: continue
                        lo_, hi_ = GEM_RANGE[pool_][grade][new_]; mid = (lo_ + hi_) // 2
                        if new_ == old:
                            if mid <= oldv: continue
                            deltas = [(IDX[new_], mid - oldv)]; ng = oldg; gnote = None
                        else:
                            ng = 0; gnote = None
                            gg = held.get((pool_, raw['set_id'], new_)); g99 = held.get((pool_, 99, new_))
                            gg = 'legend' if 'legend' in (gg, g99) else gg or g99
                            if gg and new_ in GRIND_RANGE[pool_][gg]:
                                ng = sum(GRIND_RANGE[pool_][gg][new_]) // 2; gnote = gg
                            deltas = [(IDX[old], -(oldv + oldg)), (IDX[new_], mid + ng)]
                        add_(i_, r_, deltas, kind='gem', line=li_, stat=ST[new_], grade=grade, replaces=ST[old], old_value=oldv + oldg,
                             gem_to=mid, then_grind=ng if new_ != old else 0, grind_grade=gnote, regem=bool(gemmed), same_stat=new_ == old,
                             grind_now=oldv + oldg, grind_to=mid + ng, changes_speed=new_ == 8)
        if kc2:
            # the success rate is rerun for every grind, and for the gems most likely to matter (best goal-score gains,
            # plus ACC gems on the monsters whose debuffs the kills need), to keep the hunt short
            gm = sorted((c_ for c_ in cands if c_['kind'] == 'gem' and c_['score_gain'] > -0.02), key=lambda c_: -c_['score_gain'])
            pick = {id(c_) for c_ in gm[:24]} | {id(c_) for c_ in sorted((c_ for c_ in gm if c_['stat'] == 'ACC' and c_['unit'] in debuffers), key=lambda c_: -c_['score_gain'])[:12]}
            for c_ in cands:
                if c_['kind'] == 'gem' and id(c_) not in pick: continue
                u = c_['_u']; st0 = u.result['stats']; u.result['stats'] = c_['_st']
                try: c_['rate'] = rate_()
                finally: u.result['stats'] = st0
                c_['rate_gain'] = c_['rate'] - base_rate
            cands = [c_ for c_ in cands if c_['rate_gain'] is not None and c_['rate_gain'] > -0.0005 and (c_['rate_gain'] > 0.0005 or c_['score_gain'] > 0.001)]
            cands.sort(key=lambda c_: (-round(c_['rate_gain'], 3), -c_['score_gain']))
        else: cands = [c_ for c_ in cands if c_['score_gain'] > 0.001]; cands.sort(key=lambda c_: -c_['score_gain'])
        # one gem per rune, and no grind on a line that a listed gem replaces
        seen_gem, seen_line, kept_ = {}, set(), []
        for c_ in cands:
            k_ = (c_['unit'], c_['rune_id'])
            if c_['kind'] == 'gem':
                if k_ in seen_gem or (not c_['same_stat'] and k_ + (c_['line'],) in seen_line): continue
                seen_gem[k_] = c_
            else:
                g_ = seen_gem.get(k_)
                if g_ and g_['line'] == c_['line'] and not g_['same_stat']: continue
                seen_line.add(k_ + (c_['line'],))
            kept_.append(c_)
        cands = kept_
        top = cands[:12]; all_rate = None
        if kc2 and top:      # all of the listed grinds together
            keep_ = {}
            for c_ in top:
                u = c_['_u']
                if u.name not in keep_: keep_[u.name] = (u, u.result['stats'], [dict(x_, v=x_['v'].copy()) for x_ in u.result['runes']])
                for ix_, dv_ in c_['_d']: keep_[u.name][2][c_['_i']]['v'][ix_] += dv_
            try:
                for u, st0, rs2 in keep_.values(): u.result['stats'] = build_stats(u, rs2, u.result['arts'], u.result.get('relic'), set(u.result['buffs']), ts=u.result.get('ts'))[3]
                all_rate = rate_()
            finally:
                for u, st0, rs2 in keep_.values(): u.result['stats'] = st0
        for c_ in top:
            for k_ in ('_u', '_i', '_d', '_st'): c_.pop(k_, None)
        ctx.upgrades = dict(base_rate=base_rate, all_rate=all_rate, items=top, held=len(held) + len(gems), held_grinds=len(held), held_gems=len(gems))
        if not held and not gems: notes.append('Upgrade hunt: the export lists no grindstones or gems, so there is nothing to try.')
        elif not top: notes.append('Upgrade hunt: no held grindstone or gem improves these builds' + (' or the success rate.' if kc2 else '.'))
        else:
            for c_ in top[:8]:
                notes.append((f"Upgrade hunt: grind {c_['stat']} on {c_['unit']}'s slot {c_['slot']} {c_['set']} rune with a held {c_['grade']} grindstone (+{c_['grind_now']} now, about +{c_['grind_to']})" if c_['kind'] == 'grind' else
                              f"Upgrade hunt: {'regem' if c_['regem'] else 'gem'} {c_['unit']}'s slot {c_['slot']} {c_['set']} rune: {c_['replaces']} {c_['old_value']} becomes {c_['stat']} about {c_['gem_to']} with a held {c_['grade']} gem"
                              + (f", then a held {c_['grind_grade']} grindstone for about +{c_['then_grind']}" if c_['then_grind'] else '') + (' (the grind is kept)' if c_['same_stat'] else ''))
                             + (f": success rate {base_rate:.1%} -> {c_['rate']:.1%}" if kc2 else '') + f", goal score {c_['score_gain']:+.1%}"
                             + ('. It changes speed: run again to recheck the turn order' if c_['changes_speed'] else '')
                             + (f". The rune is also used by: {', '.join(c_['shared'])}" if c_['shared'] else '') + '.')
            if all_rate is not None: notes.append(f"Upgrade hunt: with all {len(top)} listed changes done, the success rate would be about {all_rate:.1%} (now {base_rate:.1%}). Grind and gem values are the middle of each range.")
    for u in units:   # build styles: what each style asked for and what the build reached
        if u.style and u.result and not u.result.get('locked') and u.result.get('runes'):
            u.result['style'] = style_report(u); notes.append(style_note(u, u.result['style']))
    return units, ctx, check, notes

# ---------------------------------------------------------------- real turn order (attack bar simulation)
# The three functions below are a copy of atb_sim.py's model (checked against SWGT's and swcalc's code, 2026-12-11), kept
# here so the optimizer and the team builder page need no second file. Change both together.
def _atb_no_data(data, name, *a):
    sys.exit(f'{name}: the turn order needs its skills')

# ---- extra turns and full attack bars, sorted by skill text (the data's effect tags leave out the condition). Skill id -> when:
#   sure      using the skill is enough                 kill   an enemy dies from it (counted where a planned kill ends on that move)
#   crit      every hit crits (counted at 100% CR)      full   the monster is at full HP (counted until the first enemy turn)
#   attack    a passive: once per turn, after attacking death  a passive: whenever anyone dies (counted like "kill")
#   maybe     random, or up to the enemy (stun lands, buff stripped, dice, "X% chance"): NOT counted
# An extra turn tag on a skill that is not listed counts only when the data gives it a 100% chance.
EXTRA_TURN = {**{i: 'sure' for i in (10313, 2207, 2210, 2214, 8306, 8310, 4207, 4210, 7108, 7110, 10708, 10710, 11815, 12316, 12317, 12318, 12319, 12320,
                                    12416, 12417, 12418, 12419, 12420, 12514, 12606, 12610, 12708, 12709, 6522, 13707, 13709, 13715, 6260, 6275, 16206, 16210,
                                    18136, 18137, 18138, 18139, 18140, 18216, 18217, 18218, 18219, 18220, 18415, 18435, 21511, 22111, 23907, 23908, 23910,
                                    24015, 24407, 24408, 24410, 24515, 26011, 8016, 8017, 8018, 8019, 8020, 8036, 8037, 8038, 8039, 8040)},
              **{i: 'kill' for i in (1813, 1863, 1878, 6201, 6202, 6203, 6204, 6205, 6251, 6252, 6253, 6254, 6255, 6266, 6267, 6268, 6269, 6270, 2013, 2063, 2078,
                                     2820, 10715, 3217, 13914, 14414, 2915, 9711, 2012, 2062, 2077)},
              **{i: 'crit' for i in (3314, 14012, 14512)},
              **{i: 'attack' for i in (14211, 14711, 14726)},   # Dhalsim, Poison Master, Kyle (Water)
              **{i: 'maybe' for i in (10222, 8813, 6814, 6911, 7201, 7202, 7203, 7204, 7205, 10806, 10808, 10809, 10813, 11007, 11008, 11009, 11706, 11709, 13115, 6913, 7512)}}
FULL_BAR = {**{i: 'sure' for i in (9114, 14907, 14908, 14910, 15708, 15709, 17406, 17409, 17906, 17909, 24006, 24008, 24010, 24506, 24508, 24510)},
            **{i: 'kill' for i in (17214, 17714)}, **{i: 'full' for i in (5508, 5509, 5515)}, **{i: 'death' for i in (15512, 21015)}}
ALLY_TURN = {2615, 9714, 18815}   # gives a teammate a turn at once (taken as the one with the lowest attack bar)
KILL_CD = {2062: 1, 2077: 1}      # Raoq 2A: a kill also takes 1 turn off his cooldowns
SPD_PER_BUFF = {11511: 15}        # Chilling's The Cunning: about 15 flat speed per beneficial effect on him (Zan 2027-01-02). The speed buff
                                  # multiplies it too: SWGT's 39 for two buffs, one of them the speed buff, is 2 x 15 x 1.3
COUNTED_BUFFS = {'Increase ATK', 'Increase DEF', 'Increase CRI Rate', 'Increase CRIT Rate', 'Increase CRI Resist', 'Immunity', 'Shield', 'Recovery',
                 'Invincible', 'Endure', 'Reflect DMG', 'Counter', 'Soul Protection', 'Defend', 'Threat'}   # besides the speed buff
CHARGED = {8016, 8017, 8018, 8019, 8020, 8036, 8037, 8038, 8039, 8040}   # Samurai skill 4 needs charging up: used only when "ai" names it

def atb_buff_pct(base, effect_pct=0, team_pct=0):
    return math.floor(base * (1 + effect_pct / 100) + 1e-9) + math.floor(base * team_pct / 100 + 1e-9)

# buffs a skill gives to one ally: when it also fills a bar, the ally it fills gets them (Teon, Zan 2026-12-24)
# passives whose size is not published: nothing is added for them, and the report says so
NOT_COUNTED = {
    13414: "Red Battlefield (allies' damage up to +50%, building up as anyone takes damage) is not counted: how fast it builds is not known. "
           'To try a value, set "damage_boost" on the allies (e.g. 20)',
}
# passives that attack by themselves right after the monster's own attack with one of the "after" skills. The size is not in the
# bestiary data; Tempest's 3.7 x ATK and the skills it follows are the values swcalc.cz uses, and a 1x clip (2026-12-26) of its
# hits next to S2's agrees. It hits every enemy, so an enemy the
# monster did not aim at takes only this hit: plan it as {"unit": "Teshar", "skill": 3}. Its stun is not counted.
FOLLOW_UP = {3213: dict(mult='3.7*{ATK}', after=(1, 2))}
ONE_ALLY_BUFF = {'Increase ATK': 'atk_up', 'Increase CRI Rate': 'cr_up', 'Increase CRIT Rate': 'cr_up'}

def atb_skill_effects(s):
    """Attack-bar-relevant effects of one skill, from SWARFARM effects [name, chance, qty, aoe, self]."""
    mult = sum(float(x) for u in s.get('ups', []) for x in re.findall(r'Attack Bar Recovery[^+]*\+(\d+)%', u)) / 100
    cd = s.get('cd')
    if cd: cd = cd - sum(1 for u in s.get('ups', []) if 'Cooltime Turn -1' in u)
    e = dict(slot=s['slot'], name=s.get('name', ''), cd=cd or 0, fill=0, team_atb=0, self_atb=0, team_spd=0, target_spd=0,
             self_spd=0, extra_turn=False, passive='(Passive)' in s.get('name', ''), gives={}, marks=[])
    sid = s.get('c2u'); e.update(turn_if=EXTRA_TURN.get(sid), bar_if='sure', attack=bool(s.get('mult', 1)), ally_turn=sid in ALLY_TURN, kill_cd=KILL_CD.get(sid, 0), charged=sid in CHARGED)
    for nm, ch, qty, aoe, selfe in s.get('eff', []):
        if nm == 'Increase ATB':
            if selfe: e['self_atb'] = max(e['self_atb'], qty * (1 + mult))
            elif aoe: e['team_atb'] = max(e['team_atb'], qty * (1 + mult))
            else: e['fill'] = 100 if qty in (0, 100) else qty * (1 + mult)
        elif nm == 'Increase ATK SPD':
            if aoe: e['team_spd'] = qty or 2
            elif selfe: e['self_spd'] = qty or 1
            else: e['target_spd'] = qty or 2
        elif nm in ONE_ALLY_BUFF and not aoe and not selfe: e['gives'][ONE_ALLY_BUFF[nm]] = qty or 1
        elif nm == 'Additional Turn' and selfe:
            e['extra_turn'] = True; e['turn_if'] = e['turn_if'] or ('sure' if ch == 100 else 'maybe')
        if nm in COUNTED_BUFFS and (ch == 100 or (ch == 0 and not e['passive'])):   # only the ones that are sure to come
            e['marks'].append((nm, 'all' if aoe else 'self' if selfe else 'one', qty if 0 < qty <= 5 else 2))   # a shield's number can be its size
    if sid in SPD_PER_BUFF: e['self_spd'] = 0; e['spd_per_buff'] = SPD_PER_BUFF[sid]   # the data tags the passive as a speed buff
    if sid in EXTRA_TURN: e['extra_turn'] = True
    if sid in FULL_BAR: e['self_atb'] = 100; e['bar_if'] = FULL_BAR[sid]
    if sid in ALLY_TURN or sid == 9114: e['fill'] = 100   # 9114: Yeonhong fills an ally's bar and her own
    return e

def atb_simulate(plan, data=None, log=None):
    tick = plan.get('tick', 0.07); team_eff = (plan.get('team_buff_effect') or {}).get('spd', 0)
    U = []
    for i, u in enumerate(plan['units']):
        if u.get('skills'):
            sk = [dict(dict(slot=0, name='', cd=0, fill=0, team_atb=0, self_atb=0, team_spd=0, target_spd=0, self_spd=0,
                            extra_turn=False, passive=False), **x) for x in u['skills']]
        else:
            m = _atb_no_data(data, u['name'], u.get('element'), u.get('awaken'))
            sk = [atb_skill_effects(s) for s in m['skills']]
        every = [s for s in sk if s['passive'] and s['self_spd']]   # e.g. Agrius: speed buff on himself every turn
        pas = [s for s in sk if s['passive']]; key = str(u.get('label', u['name'])).lower()
        sk = [s for s in sk if not s['passive']]
        U.append(dict(name=u.get('label', u['name']), side='A', spd=u['spd'], eff=u.get('spd_up_effect', 0), bar=float(u.get('bar', 0)), buff=0,
                      buff_self_new=False, skills=sk, cdleft={s['slot']: int((u.get('cd_start') or {}).get(s['slot'], 0)) for s in sk}, ai=u.get('ai'), order=i,
                      every_spd=max([s['self_spd'] for s in every] + [u.get('self_spd_every_turn', 0)]), joined_by=u.get('joined_by'),
                      pas=pas, extra=u.get('extra_turns'), sure_crit=bool(u.get('sure_crit')), kills=set((plan.get('kill_turns') or {}).get(key, ())),
                      nturn=0, foe=False, acted=bool(u.get('first_turn_bonus')) or key in (plan.get('acted') or ()),
                      per_buff=sum(s.get('spd_per_buff', 0) for s in pas), marks={k: [n, False] for k, n in (u.get('start_buffs') or {}).items()}))
    for j, e in enumerate(plan.get('enemies', [])):
        U.append(dict(name=e.get('name', f'Enemy{j + 1}'), side='E', spd=e['spd'], eff=0, bar=0.0, buff=0, buff_self_new=False,
                      skills=[], cdleft={}, ai=None, order=100 + j, every_spd=0, pas=[], extra=None, sure_crit=False, kills=set(), nturn=0, foe=False, acted=False, per_buff=0, marks={}))
    allies = [u for u in U if u['side'] == 'A']
    # Necropolis boss 'The Time of the Dead': every unit's attack speed is capped ("spd_cap") and skill effects that move the
    # attack bar don't activate ("atb_effects": false). The cap's value has no hard data.
    cap_ = plan.get('spd_cap') or 0; atb_on = plan.get('atb_effects', True) is not False
    def n_buffs(u): return (u['buff'] > 0) + len(u['marks'])
    def eff_spd(u):
        v = u['spd'] + u['per_buff'] * n_buffs(u)   # Chilling: faster with every buff on him
        if u['buff'] > 0: v *= 1 + atb_buff_pct(30, u['eff'], team_eff) / 100
        return min(v, cap_) if cap_ else v
    def pick(u):
        ready = [s for s in u['skills'] if u['cdleft'][s['slot']] <= 0 and (not s.get('charged') or s['slot'] in (u['ai'] or ()))]
        if not ready: return None
        if u['ai']:
            for sl in u['ai']:
                for s in ready:
                    if s['slot'] == sl: return s
        atb = [s for s in ready if s['fill'] or s['team_atb']]
        if atb: return max(atb, key=lambda s: s['slot'])
        if rng and not u['ai']:   # auto: any ready attack, except where the pick is known or the skill only helps the team
            sure = [s for s in ready if s['slot'] == (plan.get('sure') or {}).get(u['name']) or not s.get('attack', True)]
            return max(sure, key=lambda s: s['slot']) if sure else rng.choice(ready)
        return max(ready, key=lambda s: s['slot'])
    foe_moved = False; rng = plan.get('rng')   # rng: skills are picked at random, see random_skill_check
    def happens(when, u, killed, bonus):   # does this extra turn or full bar really come? unit "extra_turns": "always" / "never" overrides
        if u['extra'] == 'never': return when == 'sure'
        return when in (None, 'sure') or (u['extra'] == 'always' and not bonus) or (when in ('kill', 'death') and killed) or (when == 'crit' and u['sure_crit']) or (when == 'full' and not foe_moved)
    seq = []; turns = plan.get('turns', 12); ticks = 0
    while len(seq) < turns and ticks < 100000:
        ticks += 1
        for u in U: u['bar'] += tick * 100 * eff_spd(u) / 100
        for _once in (1,):   # one move per tick: after every turn, everyone gains a tick (Zan's ATB guide; matches SWGT)
            ready = [u for u in U if u['bar'] >= 100]
            if not ready or len(seq) >= turns: break
            mover = max(ready, key=lambda u: (round(u['bar'], 9), u['side'] == 'A', u['spd'], -u['order']))
            extra = True; again = bonus = False   # again: this turn was itself given by an "attack" passive, which works once per turn
            while extra and len(seq) < turns:
                extra = False
                bars_before = {u['name']: round(u['bar'], 2) for u in U}
                mover['bar'] = 0.0; mover['nturn'] += 1; killed = mover['nturn'] in mover['kills']; cd_cut = 0
                unhit = mover['side'] == 'A' and mover['acted'] and not mover['foe']; mover['acted'] = True; mover['foe'] = False
                if mover['side'] == 'E':
                    foe_moved = True
                    for a in allies: a['foe'] = True   # it may have been hit
                s = pick(mover) if mover['side'] == 'A' else None
                note = []; given = None; counts = {a['name']: n_buffs(a) for a in allies if a['per_buff']}
                def mark(a, k, n): a['marks'][k] = [max(n, a['marks'].get(k, [0])[0]), a is mover]
                for p in mover['pas']:   # a passive that buffs the whole team does it on each of its owner's turns
                    for k, who, n in p.get('marks') or (): [mark(a, k, n) for a in allies if who == 'all']
                if s:
                    for k, who, n in s.get('marks') or (): [mark(a, k, n) for a in allies if who == 'all' or (who == 'self' and a is mover)]
                    if s['cd']: mover['cdleft'][s['slot']] = s['cd']
                    if s['fill'] and atb_on:
                        cand = [a for a in allies if a is not mover]
                        if cand:
                            tgt = min(cand, key=lambda a: (math.trunc(a['bar'] + 1e-9), -a['order']))   # swcalc: whole %, tie -> later slot
                            if s.get('ally_turn'): tgt['bar'] = max(x['bar'] for x in U) + 100   # moves next, whoever else is ready
                            else: tgt['bar'] += s['fill']
                            note.append(f"fills {tgt['name']} +{s['fill']:g}% -> {tgt['bar']:.1f}%")
                            if s.get('gives'): given = dict(to=tgt['name'], buffs=s['gives'])
                            for k, who, n in s.get('marks') or (): who == 'one' and mark(tgt, k, n)
                            if s['target_spd']: tgt['buff'] = max(tgt['buff'], s['target_spd']); note.append(f"SPD buff on {tgt['name']}")
                    if s['team_atb'] and atb_on:
                        for a in allies:
                            if a is not mover: a['bar'] += s['team_atb']
                        note.append(f"team +{s['team_atb']:g}% ATB")
                    if s['team_spd']:
                        for a in allies:
                            a['buff'] = max(a['buff'], s['team_spd'])
                        mover['buff_self_new'] = True; note.append('team SPD buff')
                    if s['self_spd']:
                        mover['buff'] = max(mover['buff'], s['self_spd']); mover['buff_self_new'] = True
                    if s['self_atb'] and atb_on and happens(s.get('bar_if'), mover, killed, bonus): mover['bar'] += s['self_atb']; note.append(f"self +{s['self_atb']:g}% ATB")
                    extra = s['extra_turn'] and happens(s.get('turn_if'), mover, killed, bonus)
                    for p in mover['pas']:
                        if p.get('turn_if') == 'attack' and s.get('attack', True) and not again and mover['extra'] != 'never': extra = again = True; note.append(f"extra turn ({p['name']})"); break
                        if p.get('turn_if') not in (None, 'attack', 'sure') and happens(p['turn_if'], mover, killed, bonus): extra = True; cd_cut = p.get('kill_cd', 0); note.append(f"extra turn ({p['name']})")
                    else: again = False
                if killed and atb_on:
                    for a in allies:
                        if any(p.get('bar_if') == 'death' for p in a['pas']): a['bar'] += 100; note.append(f"{a['name']} +100% ATB (a death)")
                if mover.get('every_spd'):
                    mover['buff'] = max(mover['buff'], mover['every_spd']); mover['buff_self_new'] = True; note.append('self SPD buff (passive)')
                seq.append(dict(n=len(seq) + 1, name=mover['name'], side=mover['side'], skill=s['slot'] if s else None,
                                skill_name=s['name'] if s else '', notes='; '.join(note), bars=bars_before, unhit=unhit, cd_cut=cd_cut, given=given))
                # a teammate that joins this attack (Boomerang Warrior + Chakram Dancer) has its cooldowns drop by 1 (Zan 2026-12-24)
                for a in allies:
                    if a is not mover and a['name'] == mover.get('joined_by'): a['cdleft'] = {k: max(0, v - 1) for k, v in a['cdleft'].items()}
                # end of turn: cooldowns and own buff count down
                if mover['buff'] > 0 and not mover['buff_self_new']: mover['buff'] -= 1
                mover['buff_self_new'] = False
                mover['marks'] = {k: [n - (not new), False] for k, (n, new) in mover['marks'].items() if n - (not new) > 0}
                more = [f"{a['name']} has {n_buffs(a)} buff{'' if n_buffs(a) == 1 else 's'}: +{a['per_buff'] * n_buffs(a)} SPD" for a in allies if a['per_buff'] and n_buffs(a) != counts[a['name']]]
                if more: seq[-1]['notes'] = '; '.join(note + more)
                for k in list(mover['cdleft']):
                    if s and k == s['slot']: continue
                    if mover['cdleft'][k] > 0: mover['cdleft'][k] -= 1
                if s and s['cd']: mover['cdleft'][s['slot']] = s['cd'] - 1
                bonus = True
                if cd_cut: mover['cdleft'] = {k: max(0, v - cd_cut) for k, v in mover['cdleft'].items()}
                if extra and log: log(f"  {mover['name']} takes an additional turn")
    return seq


def speed_ladder(units, ctx, team, data):
    """Every built unit by in-game "+" speed, with its combat speed under towers only and under every speed lead the team
    could bring (the chosen leader and each unit whose own leader skill is a speed lead for this content), and the pairs
    whose order changes or ties from one case to the next (a lead is a % of base speed, so units with different base
    speeds can swap). Team "speed_tiers": [{"name": "A", "min_plus": 200}, {"name": "B", "min_plus": 150, "max_plus": 190}]
    names the band each unit falls in. RTA: a lead is never guaranteed (bans, leader pick), so the order should hold in
    every case (project rule)."""
    us = [u for u in units if u.result and u.result.get('runes')]
    if not us: return None
    areas = CONTENT[ctx.content][2]
    def cs(u, ls):
        pct = 0.0
        if ls and ls.get('attr') == 'Attack Speed' and not (ls.get('area') == 'Element' and ls.get('element') != u.m['element']): pct = ls['amount'] / 100
        return int(u.m['spd'] + u.result['rune_spd'] + math.ceil(u.m['spd'] * (pct + ctx.tower + (0.25 if u.result.get('swift_b') else 0)) - 1e-9))
    cases = [('No speed lead (towers only)', None)]
    seen = set()
    def add(label, ls):
        if not ls or ls.get('attr') != 'Attack Speed': return
        k = (ls.get('amount'), ls.get('area'), ls.get('element'))
        if k in seen: return
        seen.add(k); cases.append((label, ls))
    if ctx.lead: add(f"Chosen lead: +{ctx.lead['amount']}% speed" + (f" for {ctx.lead['element']}" if ctx.lead.get('area') == 'Element' else ''), ctx.lead)
    for u in us:
        ls = u.m.get('leader')
        if ls and ls.get('area') in areas: add(f"{u.name} leads: +{ls['amount']}% speed" + (f" for {ls['element']}" if ls.get('area') == 'Element' else ''), ls)
    tiers = team.get('speed_tiers') or []
    def tier(plus):
        for x in tiers:
            if plus >= (x.get('min_plus') or 0) and (x.get('max_plus') is None or plus <= x['max_plus']): return x.get('name')
        return None
    rows = []
    for u in us:
        plus = u.result['rune_spd'] + u.result.get('swift_b', 0)
        rows.append(dict(name=u.name, base=u.m['spd'], plus=plus, tier=tier(plus) if tiers else None, want=u.spec.get('tier'), speeds=[cs(u, ls) for _, ls in cases]))
    rows.sort(key=lambda r: (-r['speeds'][0], -r['plus']))
    ref = {r['name']: r['speeds'][0] for r in rows}; out_cases = []
    for i, (label, ls) in enumerate(cases):
        sp = {r['name']: r['speeds'][i] for r in rows}; flips = []; ties = []
        names = [r['name'] for r in rows]
        for a in range(len(names)):
            for b in range(a + 1, len(names)):
                x, y = names[a], names[b]
                if sp[x] == sp[y]: ties.append([x, y, sp[x]])
                elif ref[x] != ref[y] and (sp[x] > sp[y]) != (ref[x] > ref[y]): flips.append([y, x, sp[y], sp[x]])
        out_cases.append(dict(label=label, order=sorted(names, key=lambda n: -sp[n]), flips=flips, ties=ties))
    return dict(cases=out_cases, rows=rows, tiers=tiers)

def carry_cooldowns(units, cds, moves, end, acted):
    """Cooldowns left when the next wave starts, after this wave's moves up to its end (one more tick per cleared wave).
    Adds the monsters that moved to acted."""
    nxt = {}
    for u in units:
        if not u.result or not u.result.get('runes'): continue
        st = {s['slot']: int((cds.get(u.name.lower()) or {}).get(s['slot'], 0)) for s in u.skills}
        cdv = {s['slot']: atb_skill_effects(s)['cd'] for s in u.skills}
        for m in moves:
            if m['side'] != 'A' or (end is not None and m['n'] > end): continue
            if m.get('joined') == u.name: st = {k: max(0, v - 1) for k, v in st.items()}   # joined a teammate's attack
            if m['name'].lower() != u.name.lower(): continue
            for k in st:
                if k != m['skill'] and st[k] > 0: st[k] -= 1
            if m['skill'] and cdv.get(m['skill']): st[m['skill']] = cdv[m['skill']] - 1
            if m.get('cd_cut'): st = {k: max(0, v - m['cd_cut']) for k, v in st.items()}
            acted.add(u.name.lower())
        nxt[u.name.lower()] = {k: max(0, v - 1) for k, v in st.items()}
    return nxt

SLACK_MAX = 10   # speed points tried by speed_slack
def speed_slack(units, ctx, waves):
    """How much speed each monster can lose before the moves up to the last planned kill of any wave change (Zan 2026-12-26: a
    Steel Fortress team whose Teon had none to spare). waves = [(turn_sim plan, move that ends the wave)] as the run was
    simulated. Returns [{unit, spare, more, wave, move, was, now}]; "more": it still held at SLACK_MAX, the most tried."""
    def play():
        cds, acted, out = {}, set(), []
        for plan, end in waves:
            t = turn_sim(units, ctx, dict(plan, _cd=cds, _acted=acted))
            out.append([(m['name'], m['side'], m['skill']) for m in t['moves'] if end is None or m['n'] <= end])
            cds = carry_cooldowns(units, cds, t['moves'], end, acted)
        return out
    if not waves or any(end is None for _, end in waves): return []
    base = play(); rows = []
    for u in units:
        if not u.result or not u.result.get('runes'): continue
        spd = u.result['spd']; row = dict(unit=u.name, spare=SLACK_MAX, more=True)
        try:
            for d in range(1, SLACK_MAX + 1):
                u.result['spd'] = spd - d; got = play()
                diff = next(((w, i) for w, (a, b) in enumerate(zip(base, got)) for i in range(len(a)) if i >= len(b) or a[i] != b[i]), None)
                if diff is None: continue
                w, i = diff; b = got[w]
                row = dict(unit=u.name, spare=d - 1, more=False, wave=waves[w][0]['name'], move=i + 1, was=base[w][i][0], now=b[i][0] if i < len(b) else None)
                break
        finally: u.result['spd'] = spd
        rows.append(row)
    return rows

def slack_text(rows):
    def one(r):
        if r['more']: return f"{r['unit']} {r['spare']} or more"
        why = f"{r['now']} takes {r['was']}'s place at move {r['move']}" if r['now'] and r['now'] != r['was'] else f"{r['was']}'s skill changes at move {r['move']}"
        return f"{r['unit']} {r['spare']} (with {r['spare'] + 1} less, {why} on {r['wave']})"
    return 'Spare speed, how much each monster can lose before the moves up to the planned kills change: ' + '; '.join(one(r) for r in sorted(rows, key=lambda r: r['spare'])) + '.'

def start_buffs(u, units):
    """Buffs on a finished build when the battle starts: Will (Immunity, 1 turn), and any teammate's Shield set (3 turns)."""
    out = {'Immunity': 1} if shield_sets(u.result['runes'], 'will') else {}
    if any(shield_sets(v.result['runes']) for v in units if v.result and v.result.get('runes')): out['Shield'] = 3
    return out

def turn_sim(units, ctx, plan):
    """Opening turn order of the built team (team "turn_sim": {"enemies": [{"name": "Water Golem", "spd": 119}],
    "turns": 12, "enemy_turn_fails": false}). Speeds are the final combat speeds; each unit uses its attack bar skill when
    it has one, otherwise its highest ready skill (unit "ai": [3, 1] overrides). Enemies only race for turns. Not
    modelled: Violent procs, enemy skills, attack bar reduction, later waves."""
    us = [u for u in units if u.result and u.result.get('runes')]
    # same-speed teammates move in team slot order (Zan 2026-12-22): leader first, then the move order, then the list
    to_ = [str(n).lower() for n in plan.get('_order') or []]; ld_ = str(plan.get('_leader') or '').lower()
    us.sort(key=lambda u: (u.name.lower() != ld_, to_.index(u.name.lower()) if u.name.lower() in to_ else len(to_)))
    # who joins whose attacks; with several possible partners one is pulled at random, so no cooldown drop is counted on
    join_ = {u.name: p_[0] for u in us for p_ in [[x.name for x in us if team_up_pair(u, x)]] if len(p_) == 1}
    pl = dict(tick=ctx.tick, turns=int(plan.get('turns') or TURN_SIM_TURNS), spd_cap=plan.get('spd_cap'), atb_effects=plan.get('atb_effects', True), enemies=[dict(name=str(e.get('name') or f'Enemy {i + 1}'), spd=float(e['spd'])) for i, e in enumerate(plan.get('enemies') or []) if e.get('spd')],
              units=[dict(name=u.name, spd=u.result['spd'], spd_up_effect=art_flat(u.result['arts'])[1].get(206, 0), ai=u.spec.get('ai') or (plan.get('_ai') or {}).get(u.name.lower()),
                          cd_start=(plan.get('_cd') or {}).get(u.name.lower()), skills=[atb_skill_effects(s) for s in u.skills] + [dict(atb_skill_effects(s), self_spd=0) for s in u.passives], joined_by=join_.get(u.name), start_buffs=None if plan.get('_acted') else start_buffs(u, us), extra_turns=u.spec.get('extra_turns'), first_turn_bonus=u.spec.get('first_turn_bonus'),
                          sure_crit=u.crit != 'never' and float(np.ravel(u.result['stats']['cr'])[0]) + 15 * ((ADV.get(u.m['element']) == ctx.target.get('element')) - (ADV.get(ctx.target.get('element')) == u.m['element'])) >= 100) for u in us],
              kill_turns=plan.get('_kills'), acted=sorted(plan.get('_acted') or ()), rng=plan.get('_rng'), sure=SURE_SKILL)
    if not pl['units']: return None
    seq = atb_simulate(pl)
    moves = [dict(n=m['n'], name=m['name'], side=m['side'], skill=m['skill'], skill_name=m['skill_name'], notes=m['notes'], joined=join_.get(m['name']), unhit=m['unhit'], cd_cut=m['cd_cut'], given=m['given']) for m in seq]
    fe = next((m for m in moves if m['side'] == 'E'), None)
    moved = []
    for m in moves:
        if fe and m['n'] >= fe['n']: break
        if m['name'] not in moved: moved.append(m['name'])
    return dict(moves=moves, first_enemy=fe, before_enemy=moved, late=[u.name for u in us if fe and u.name not in moved], fails=bool(plan.get('enemy_turn_fails')),
                atb_off=plan.get('atb_effects', True) is False, spd_cap=plan.get('spd_cap'))

# ---------------------------------------------------------------- report
def rdesc(r):
    x = r['raw']
    s = f"{SETS.get(x['set_id'], x['set_id'])} {ST[x['pri_eff'][0]]} {x['pri_eff'][1]}"
    if x.get('prefix_eff') and x['prefix_eff'][0]: s += f" [innate {ST[x['prefix_eff'][0]]} {x['prefix_eff'][1]}]"
    s += ' | ' + ', '.join(f"{ST[e[0]]} {e[1]}{'+' + str(e[3]) if len(e) > 3 and e[3] else ''}{' (gem)' if e[2] else ''}" for e in x['sec_eff'])
    return s

def adesc(a):
    kind = (('Element ' + ELEM.get(a['attr'], 'Intangible')) if a['type'] == 1 else ('Type ' + STYLE.get(a['style'], 'Intangible')))
    return f"{kind}, main {AMAIN[a['main']]} +{a['mainval']} | " + ', '.join(f"{ALINE.get(k, k)} {v:g}%" for k, v in a['L'].items())

def deck_teams(team):
    """The per-deck team dicts of a "decks" file: top-level keys, overridden by the deck's own."""
    shared = {k: v for k, v in team.items() if k not in ('decks', 'units')}
    out = []
    for i, d in enumerate(team.get('decks') or []):
        if not d.get('units'): continue
        dt = dict(shared); dt.update({k: v for k, v in d.items() if k != 'name'})
        out.append((d.get('name') or f'Deck {i + 1}', dt))
    return out


def hard_style_default(team, units):
    """Zan 2026-12-21/22: a picked build style's targets start as hard minimums (Must) in PvE (Temple of Chaos too),
    siege offense, arena and World Guild Battle offense. RTA, siege defense and World Guild Battle defense stay soft.
    A unit's own "style_strength" always wins."""
    c = team.get('content')
    hard = (c in PVE_CONTENT + ('arena',) or (c == 'siege' and team.get('pool', 'all') != 'siege-def')
            or (c == 'wgb' and team.get('side', 'offense') != 'defense'))
    if not hard: return
    for s_ in units:
        if s_.get('style') and 'style_strength' not in s_: s_['style_strength'] = 'must'


def optimise_decks(team, acc, data, log=print):
    """Builds every deck of team["decks"] from one pool: a rune or artifact picked by an earlier deck is out of the pool
    for the later ones, and one monster can stand in only one deck (Temple of Chaos rule, Zan 2026-12-20). Relics are
    shared in the game, so they are not reserved. Returns [(name, deck_team, units, ctx, check, notes)]."""
    team = with_standing(team)
    decks = deck_teams(team)
    if not decks: sys.exit('The team file has no deck with monsters in it')
    seen = {}
    for name, dt in decks:
        hard_style_default(dt, dt['units'])
        for u in [Unit(s, acc, data) for s in dt['units']]:
            if u.uid in seen:
                sys.exit(f'{u.name} is in both {seen[u.uid]} and {name}. A monster can be used in only one deck of a run.')
            seen[u.uid] = name
    used_r = set(team.get('exclude_runes', [])); used_a = set(team.get('exclude_artifacts', []))
    # priority units (unit "priority" above 1) of every deck pick first: a first round builds only them, deck with the
    # highest priority first, and holds their runes back from the other decks. Each deck is then built in full.
    held = {}
    prio = lambda dt: max([float(s.get('priority') or 1) for s in dt['units'] if not s.get('locked')] or [1])
    pr_r = set(used_r); pr_a = set(used_a)
    for name, dt in sorted(decks, key=lambda d: -prio(d[1])):
        names = [s['name'] for s in dt['units'] if float(s.get('priority') or 1) > 1 and not s.get('locked')]
        if not names: continue
        d1 = dict(dt); d1.update(exclude_runes=sorted(pr_r), exclude_artifacts=sorted(pr_a), _build_only=names, trade_back=False)
        d1.pop('kill_checks', None); d1.pop('debuff_plan', None)
        log(f'--- priority monsters of {name} ---')
        us = optimise(d1, acc, data, log=log)[0]
        rr = {r['id'] for u in us if u.name in names and u.result for r in u.result.get('runes') or []}
        aa = {a['id'] for u in us if u.name in names and u.result for a in u.result.get('arts') or []}
        held[name] = (rr, aa); pr_r |= rr; pr_a |= aa
    out = []
    for name, dt in decks:
        oth_r = set().union(*[v[0] for k, v in held.items() if k != name]) if held else set()
        oth_a = set().union(*[v[1] for k, v in held.items() if k != name]) if held else set()
        dt = dict(dt, weaker_skill=False); dt['exclude_runes'] = sorted(used_r | oth_r); dt['exclude_artifacts'] = sorted(used_a | oth_a)
        log(f'--- {name} ---')
        units, ctx, check, notes = optimise(dt, acc, data, log=log)
        for u in units:
            if not u.result: continue
            used_r.update(r['id'] for r in u.result.get('runes') or [])
            used_a.update(a['id'] for a in u.result.get('arts') or [])
        out.append((name, dt, units, ctx, check, notes))
    # Trade-back across decks (team "trade_back": true): each deck, last built first, is rebuilt as if the other decks'
    # runes were on the table; the decks it took from are rebuilt without them. Kept under the same rule as inside a
    # team: summed (priority-weighted) relative change above "trade_min_gain", nobody under "trade_max_loss".
    if team.get('trade_back') and len(out) > 1:
        apply_settings(team.get('settings'))
        min_gain = float(team.get('trade_min_gain', TRADE_MIN_GAIN)) / 100; max_loss = float(team.get('trade_max_loss', TRADE_MAX_LOSS)) / 100
        base_r = set(team.get('exclude_runes', [])); base_a = set(team.get('exclude_artifacts', []))
        rids = lambda us: {r['id'] for u in us if u.result for r in u.result.get('runes') or []}
        aids = lambda us: {a['id'] for u in us if u.result for a in u.result.get('arts') or []}
        quiet = lambda *a: None; ntr = 0
        for k in reversed(range(len(out))):
            name, dt = out[k][0], out[k][1]
            log(f'Trade-back: checking {name}')
            d1 = dict(dt); d1['exclude_runes'] = sorted(base_r); d1['exclude_artifacts'] = sorted(base_a); d1['trade_back'] = False; d1['search'] = 'auto' if dt.get('search') == 'deep' else dt.get('search', 'auto')   # candidates skip the in-deck pass: it is the slow part
            try: ideal = optimise(d1, acc, data, log=quiet)
            except SystemExit: continue
            old = {u.name: u.result['score'] for u in out[k][2] if u.result}
            if any(not u.result for u in ideal[0]) or len(old) != len(ideal[0]): continue
            gain = sum(u.priority * (u.result['score'] / old[u.name] - 1) for u in ideal[0] if old.get(u.name, 0) > 0)
            if gain <= min_gain: continue
            ir, ia = rids(ideal[0]), aids(ideal[0])
            victims = [j for j in range(len(out)) if j != k and (rids(out[j][2]) & ir or aids(out[j][2]) & ia)]
            new = {k: (name, d1) + tuple(ideal)}; ok = True; total = gain
            top = max(u.priority for u in ideal[0])
            for j in victims:
                cur = lambda i: new[i][2] if i in new else out[i][2]
                oth_r = set().union(*[rids(cur(i)) for i in range(len(out)) if i != j]); oth_a = set().union(*[aids(cur(i)) for i in range(len(out)) if i != j])
                dj = dict(out[j][1]); dj['exclude_runes'] = sorted(base_r | oth_r); dj['exclude_artifacts'] = sorted(base_a | oth_a); dj['trade_back'] = False; dj['search'] = 'auto' if dj.get('search') == 'deep' else dj.get('search', 'auto')
                try: rj = optimise(dj, acc, data, log=quiet)
                except SystemExit: ok = False; break
                oj = {u.name: u.result['score'] for u in out[j][2] if u.result}
                for u in rj[0]:
                    if not u.result or oj.get(u.name, 0) <= 0: ok = ok and bool(u.result) ; continue
                    ch = u.result['score'] / oj[u.name] - 1; total += u.priority * ch
                    if ch < -max_loss * top / u.priority: ok = False
                if not ok: break
                new[j] = (out[j][0], dj) + tuple(rj)
            if ok and total > min_gain:
                allr = [i for kk in range(len(out)) for i in rids((new[kk] if kk in new else out[kk])[2])]
                if len(allr) != len(set(allr)): continue       # safety: never hand one rune to two decks
                msg = f"Trade-back across decks: {name} took runes or artifacts from {', '.join(out[j][0] for j in victims) or 'the free pool'}; the changes add up to {total * 100:+.1f}%, so it was kept."
                for kk, v in new.items():
                    out[kk] = v; out[kk][5].append(msg)
                log(msg); ntr += 1
        if not ntr: out[0][5].append('Trade-back across decks: no swap between decks improved the run, so the first-pass decks stand.')
    return out


def write_report(units, ctx, check, notes, acc, data, out, team):
    os.makedirs(out, exist_ok=True)
    def owner(uid):
        if not uid: return 'storage'
        u = acc.units[uid]; m = data.get(str(u['unit_master_id']), {})
        return f"{m.get('name', u['unit_master_id'])} ({m.get('element', '')}, id {uid})"
    L = [f"# Team optimizer: {', '.join(u.name for u in units)}", '',
         f"Content: {ctx.content} (ATB {ctx.tick * 100:g}% per tick, tower/totem SPD {ctx.tower * 100:g}%). "
         f"Leader: {(ctx.lead['attr'] + ' +' + str(ctx.lead['amount']) + '%') if ctx.lead else 'none that applies'}. "
         f"Rune pool: {team.get('pool', 'all')}. Buildings: {team.get('buildings', 'max')}. "
         f"Target: DEF {ctx.target['defense']}{' under DEF break' if ctx.target['def_break'] else ''}, element {ctx.target['element'] or 'neutral'}.", '']
    if check:
        L += [f"Turn order: booster {check['SB']} combat SPD, boost {check['boost']:.1f}%{' + SPD buff' if check['spdbuff'] else ''}. "
              f"Simulated against enemies up to the booster's speed: {'holds' if check['first_bad'] is None else 'BREAKS at enemy SPD ' + str(check['first_bad'])}."
              + (f" Without the speed lead (booster {check['SB0']}): {'holds' if check['ok0'] else 'BREAKS at enemy SPD ' + str(check['first_bad0'])}." if 'ok0' in check else ''), '']
    L += ['In-game SPD is the "+" the monster screen shows (runes plus Swift set bonus), the number players quote. '
          'Combat SPD adds the base, the leader skill and tower/totem.', '']
    L += ['| Unit | Goal | In-game SPD | Combat SPD | Allowed combat SPD | HP | ATK | DEF | CR | CD | RES | ACC | Score |', '|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for u in units:
        r = u.result
        if not r: L.append(f"| {u.name} | {u.goal} | no build | | | | | | | | | | |"); continue
        s = r['stats']
        acc_s = f"{s['acc']:.0f}" + (f" (+{r['acc_art']:g} S{u.spec.get('acc_skill')} art)" if r['acc_art'] else '')
        ig = f"+{r['rune_spd'] + r['swift_b']}"
        L.append(f"| {u.label()} | {u.goal} | {ig} | {r['spd']} | {r['lo']}-{r['hi'] if r['hi'] < 10000 else 'any'} | {s['hp']:,.0f} | {s['atk']:,.0f} | {s['df']:,.0f} | {s['cr']:.0f} | {s['cd']:.0f} | {s['res']:.0f} | {acc_s} | {r['score']:,.0f} |")
    for u in units:
        if u.result and u.goal in ('damage', 'bruiser'):
            ign = [s['slot'] for s in u.result.get('skill_objs', []) if u.result['ignores_def'](s)]
            fx = [s['slot'] for s in u.result.get('skill_objs', []) if is_fixed(s['mult'])]
            if ign:
                kinds = {'full': 'fully', 'lost_hp': 'in proportion to the target\'s lost HP, read before each hit', 'chance': 'on its chance per hit',
                         'boss_spd': 'in boss battles, more the bigger its speed lead over the boss (all DEF at a lead of about 200)',
                         'def_ratio': f"when the target's DEF ({ctx.target['defense']:,.0f}) is 60% of its ATK or less: "
                                      + ('met' if ctx.target['defense'] <= GUARD_CRUSH_RATIO * float(np.ravel(u.result['stats']['atk'])[0]) else 'NOT met')
                                      + " with this build before any DEF break (DEF break counts in the damage)"}
                parts = [f"skill {s['slot']} {kinds.get(u.result['def_rule'](s)[0], '')}" for s in u.result.get('skill_objs', []) if u.result['ignores_def'](s)]
                notes.append(f"{u.name}: scored as ignoring DEF: {'; '.join(parts)} (rules in IGNORE_DEF_RULES; \"ignore_def\": false turns it off)")
            if fx: notes.append(f"{u.name}: skill {', '.join(map(str, fx))} deals fixed damage (no DEF, crit or artifact terms)")
    notes.extend(getattr(ctx, 'passive_notes', []))
    for u in units:
        if u.result and u.spec.get('sonia_proof') and ctx.content != 'rta':
            notes.append(f"{u.name}: Sonia-proof is an RTA option, so it was not used in {ctx.content}.")
        elif u.result and u.spec.get('sonia_proof'):
            sa = sonia_atk(ctx, u.spec['sonia_proof']); need = sonia_proof_def(ctx, u.spec['sonia_proof']); d_ = float(np.ravel(u.result['stats']['df'])[0])
            notes.append(f"{u.name}: Sonia-proof: combat DEF {d_:,.0f} against {need:,} needed (above 60% of an enemy Sonia at {sa:,.0f} combat ATK), "
                         f"so her Guard Crush (S2) {'cannot' if d_ >= need else 'CAN'} ignore its DEF while she has no ATK buff. An ATK buff on her or a DEF break on this unit still lets her through.")
        if u.result and u.spec.get('ignore_def_vs'):
            a_ = float(np.ravel(u.result['stats']['atk'])[0]); need = ignore_def_atk(u.spec['ignore_def_vs'])
            notes.append(f"{u.name}: ignores DEF up to {GUARD_CRUSH_RATIO * a_:,.0f} DEF with {a_:,.0f} combat ATK (asked: {need:,} ATK).")
    for u in units:
        rule = UNIT_FLOORS.get(u.m['name'])
        if rule and u.result:
            st = u.result['stats']
            have = {'DEF+': st.get('df_plus'), 'HP+': st.get('hp_plus'), 'ATK+': st.get('atk_plus')}
            notes.append(f"{u.name}: hard rule " + ', '.join(f"{k} {v:,} (build has +{float(np.ravel(have[k])[0]):,.0f})" for k, v in rule.items() if have.get(k) is not None))
    for u in units:
        if u.spec.get('artifact_damage') and u.result and not u.result.get('locked'):
            st = u.result['stats']; f_, L_ = art_flat(u.result['arts'])
            ad = sum(float(np.ravel(st[k])[0]) * L_.get(c, 0) / 100 for k, c in (('atk', 219), ('hp', 218), ('df', 220), ('spd', 221)))
            notes.append(f"{u.name}: artifact-damage unit, artifacts picked for additional damage: about {ad:,.0f} per hit, before buffs (DEF does not reduce it)"
                         + ('' if u.goal in ('tank', 'bruiser') else '; this only applies on the tank and bruiser goals, so it was ignored here')
                         + ('; its skills hit once each, so the lines do less here than on a multi-hit monster' if u.goal in ('tank', 'bruiser') and u.dmg_skills and max(s.get('hits') or 1 for s in u.dmg_skills) < 2 else ''))
    for u in units:
        if u.result and not u.result.get('locked') and u.spec.get('attack_element'):
            e_ = u.spec['attack_element']; w_ = float(u.spec.get('attack_weight', 100))
            if 'element' in (getattr(u, 'own_target', None) or {}): notes.append(f"{u.name}: built to kill {e_} was not used, because its own target or planned kill already names the enemy")
            elif u.goal == 'speed' and 'damage' not in (u.spec.get('left_artifact'), u.spec.get('right_artifact')) or u.goal == 'tank' and not (u.spec.get('artifact_damage') or u.spec.get('damage_first') or 'damage' in (u.spec.get('left_artifact'), u.spec.get('right_artifact'))):
                notes.append(f"{u.name}: built to kill {e_} does nothing here, because nothing in its build is picked for damage")
            else: notes.append(f"{u.name}: built to kill {e_}{'' if w_ == 100 else f' at {w_:g}% weight'}: its artifacts add {art_flat(u.result['arts'])[1].get(ELEM_DMG_LINE[e_], 0):g}% damage on {e_}")
    for u in units:
        if u.result and not u.result.get('locked') and u.goal in ('tank', 'bruiser'):
            if u.spec.get('damage_first'): notes.append(f"{u.name}: damage first, so this build gives up bulk where that buys damage")
            if u.spec.get('vs_element'):
                e_ = u.spec['vs_element']; L_ = art_flat(u.result['arts'])[1]
                notes.append(f"{u.name}: built to face {e_}: its artifacts take {L_.get(ELEM_DMG_LINE[e_] + 5, 0):g}% off damage from {e_} (lines for other elements were not counted)")
        if u.result and not u.result.get('locked') and not u.spec.get('use_arts'):
            for k, side in (('left_artifact', 'left (element)'), ('right_artifact', 'right (type)')):
                aim = u.spec.get(k)
                if not aim: continue
                if aim == 'accuracy' and not acc_aim_slots(u): notes.append(f"{u.name}: no skill 1 to 3 with a debuff the enemy can resist, so the right artifact was picked for the goal, not for accuracy"); continue
                more = ''
                if aim == 'accuracy':
                    L_ = art_flat(u.result['arts'])[1]; acc0 = float(np.ravel(u.result['stats']['acc'])[0])
                    more = ': ' + ', '.join(f"S{n} at {acc0 + L_.get(406 + n, 0):.0f} ACC ({L_.get(406 + n, 0):g} from the artifact)" for n in acc_aim_slots(u))
                notes.append(f"{u.name}: {side} artifact picked for {aim}{more}")
    for u in units:
        if u.style and u.result and not u.result.get('locked') and 'style' not in u.result:
            u.result['style'] = style_report(u)
            notes.append(style_note(u, u.result['style']))
    for f in sorted(FORMULA_ERRORS): notes.append(f"A skill formula could not be read and was scored as 0 damage: {f}")
    for n in notes: L.append(f'\n- {n}')
    rows, ud = [], {}
    for u in units:
        r = u.result
        if not r: continue
        sets = Counter(SETS[x['set']] for x in r['runes'])
        ud[u.name] = dict(runes=[], arts=[], relic=None, sets=', '.join(f'{k} x{v}' for k, v in sets.items()))
        L += ['', f"## {u.label()}: {', '.join(f'{k} x{v}' for k, v in sets.items())}",
              (f"Skill-ups assumed max." if u.skill_note == 'max' else f"Skill levels {u.skill_note}.") + (f" Buffs counted: {', '.join(r['buffs']) or 'none'}. Damage skills scored: {r['skills']}." if u.goal in ('damage', 'bruiser') else ''), '']
        for x in sorted(r['runes'], key=lambda x: x['slot']):
            where = acc.uses('r', x['id'])
            L.append(f"- Slot {x['slot']}: {rdesc(x)} <- {owner(x['owner'])}" + (f" (also saved in: {', '.join(where)})" if where else ''))
            rows.append([u.name, x['slot'], x['id'], rdesc(x), owner(x['owner']), '; '.join(where)])
            ud[u.name]['runes'].append((x['raw'], owner(x['owner']), ', '.join(where)))
        if r.get('relic'):
            x = r['relic']; k = x['kind']
            what = {'dmg': 'damage dealt', 'red': 'damage taken -', 'atk': 'ATK', 'def': 'DEF', 'hp': 'HP', 'shield': 'shield/recovery (scored as 10/13 of the same damage taken -, only on monsters that heal or shield)'}
            desc = (f"+{x['pct']}% {what[k[0]]} per {x['thr']:,} {k[1].upper()}" + (' (code guessed)' if k[2] == 'guess' else '')) if k else f"unknown code {x['code']} (ignored)"
            L.append(f"- Relic (+{x['level']}): main {x['main'].upper() if x['main'] else '?'} +{x['mainval']}% | {desc}; shared relic, id {x['id']}")
            rows.append([u.name, 'relic', x['id'], desc, '', ''])
            ud[u.name]['relic'] = x
        elif r and 'relic' in r:
            L.append('- Relic: none chosen')
        for a in r['arts']:
            where = acc.uses('a', a['id'])
            L.append(f"- Artifact: {adesc(a)} <- {owner(a['owner'])}" + (f" (also saved in: {', '.join(where)})" if where else ''))
            rows.append([u.name, 'artifact', a['id'], adesc(a), owner(a['owner']), '; '.join(where)])
            ud[u.name]['arts'].append(dict(desc=adesc(a), **{'from': owner(a['owner'])}, also=', '.join(where), _a=a))
    if any(u[0] == 'deck' and u[1] >= 22 for v in acc.use.values() for u in v):
        L += ['', 'Deck types 22-27 are modes not yet identified (possibly Dimensional Predator or Temple of Chaos); they are not treated as shared pools.']
    L += ['', 'Assumptions: max skill-ups; 6-star runes at +12 or more, as they are now (gems and grinds included); '
          'buildings as listed; at most one Intangible rune per build, completing one set, and only when it is the only broken set in the build; relics: main stat as % of base, threshold bonuses from start-of-battle stats (codes in RELIC_CODES).']
    open(os.path.join(out, 'team-report.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    with open(os.path.join(out, 'team-runes.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['unit', 'slot', 'id', 'item', 'current owner', 'also saved in']); w.writerows(rows)
    write_html(units, ctx, check, notes, team, ud, L, out)
    return '\n'.join(L)

def team_data(units, ctx, check, notes, team, ud, L):
    """The team report as plain data, for team-report.json and team-report.html (sw_html.py)."""
    try:
        import sw_html
        card = sw_html.rune_card
    except ImportError:
        card = None
    out = []
    for u in units:
        r = u.result
        if not r:
            out.append(dict(name=u.name, label=u.label(), goal=u.goal)); continue
        st = r['stats']
        dd = u.goal in ('damage', 'bruiser')
        x = ud.get(u.name, {})
        runes = []
        for raw, frm, also in sorted(x.get('runes', []), key=lambda t: t[0]['slot_no']):
            c = card(raw, dd) if card else dict(id=raw['rune_id'], sl=raw['slot_no'])
            c.update({'from': frm, 'also': also})
            runes.append(c)
        info = (f"Skill-ups assumed max." if u.skill_note == 'max' else f"Skill levels {u.skill_note}.") + \
               (f" Buffs counted: {', '.join(r['buffs']) or 'none'}. Damage skills scored: {r['skills']}." if dd else '')
        out.append(dict(name=u.name, label=u.label(), goal=u.goal, ig=r['rune_spd'] + r['swift_b'], spd=r['spd'], lo=r['lo'],
                        hi=r['hi'] if r['hi'] < 10000 else None, score=float(r['score']), sets=x.get('sets', ''), info=info,
                        stats={k: float(np.ravel(st[k])[0]) for k in ('hp', 'atk', 'df', 'cr', 'cd', 'res', 'acc') if k in st},
                        runes=runes, arts=[dict({k: v for k, v in ar.items() if k != '_a'}, card=sw_html.art_card_team(ar['_a'], ALINE) if card else None) for ar in x.get('arts', [])],
                        relic=(sw_html.relic_card_team(x['relic'], u.name) if card else str(x['relic'].get('id'))) if x.get('relic') else None))
    order = (check or {}).get('order') or [n for n in team.get('turn_order', []) if any(u.name.lower() == n.lower() for u in units)]
    order = [next(u.name for u in units if u.name.lower() == n.lower()) for n in order]
    turn = None
    if check:
        turn = dict(ok=bool(check['ok']), text=f"Turn order {'holds' if check['ok'] else 'BREAKS at enemy SPD ' + str(check['first_bad'])}: "
                                                 f"booster at {check['SB']} combat SPD, boost {check['boost']:.1f}%{' + SPD buff' if check['spdbuff'] else ''}, "
                                                 f"simulated against enemies up to the booster's speed.")
    ctx_line = L[2] if len(L) > 2 else ''
    return dict(kind='team', context=ctx_line, turn=turn, order=order, units=out, notes=list(notes), checks=list(team.get('checks', [])),
                assumptions=L[-1] if L and L[-1].startswith('Assumptions') else '')

def write_html(units, ctx, check, notes, team, ud, L, out):
    """team-report.json (add "checks" to it and rerun sw_html.py on it to show kill checks) and team-report.html."""
    try:
        data = team_data(units, ctx, check, notes, team, ud, L)
        with open(os.path.join(out, 'team-report.json'), 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=1, default=float)
        import sw_html
        sw_html.write_team(data, out)
    except ImportError:
        print('sw_html.py not found next to team_optimizer.py: skipped team-report.html')
    except Exception as e:  # the markdown and CSV are already written
        print(f'team-report.html could not be written ({type(e).__name__}: {e}); team-report.md is complete')

def main():
    if '--list-settings' in sys.argv:
        for s in SETTINGS: print(f"{s[0]:<20} default {s[1]:<8g} range {s[6]:g} to {s[7]:g}  [{'main' if s[2] == 1 else 'advanced'}: {s[3]}] {s[4]}. {s[5]}")
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'build-data':
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('monsters'); ap.add_argument('skills')
        ap.add_argument('-o', default='team-data.json.gz'); a = ap.parse_args()
        return build_data(a.monsters, a.skills, a.o)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, epilog=TEAM_HELP)
    ap.add_argument('export'); ap.add_argument('--team'); ap.add_argument('--out'); ap.add_argument('--data')
    ap.add_argument('--example', action='store_true'); ap.add_argument('--standing')
    a = ap.parse_args()
    if a.example:
        print(json.dumps(EXAMPLE, indent=2)); print(TEAM_HELP); return
    if not a.team: sys.exit('Give a team file with --team (see --example for the format)')
    team = json.load(open(a.team, encoding='utf-8'))
    if not team.get('units') and not team.get('decks'): sys.exit('The team file has no "units" list (see --example)')
    if a.standing:
        sc_ = json.load(open(a.standing, encoding='utf-8')); team['standing'] = dict(sc_.get('standing', sc_) if isinstance(sc_.get('standing', sc_), dict) else {}, **(team.get('standing') or {}))
    D = json.load(open(a.export, encoding='utf-8'))
    data = load_data(a.data, a.export)
    acc = Account(D)
    out = a.out or ('/mnt/user-data/outputs/team-optimizer' if os.path.isdir('/mnt/user-data/outputs') else
                    os.path.join(os.path.dirname(os.path.abspath(a.export)), 'team-optimizer-output'))
    if team.get('decks'):
        for i, (name, dt, units, ctx, check, notes) in enumerate(optimise_decks(team, acc, data)):
            print(f'\n===== {name} =====')
            print(write_report(units, ctx, check, notes, acc, data, os.path.join(out, f'deck-{i + 1}'), dt))
        print(f'\nwrote one report folder per deck under {out}')
        return
    units, ctx, check, notes = optimise(team, acc, data)
    print(write_report(units, ctx, check, notes, acc, data, out, team))
    print(f'\nwrote {out}/team-report.md and team-runes.csv')

if __name__ == '__main__':
    main()
