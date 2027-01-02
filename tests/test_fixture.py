#!/usr/bin/env python3
"""End-to-end checks on the synthetic export (tests/fixtures/synthetic-export.json, made by make_fixture.py).

    python tests/test_fixture.py

They don't pin exact numbers (the runes are random); they check that a review and a team build run start to
finish and obey the rules every result must keep: every rune gets a verdict, a build has six runes in six slots,
no rune is used twice in one team, at most one Intangible rune per build, and the HTML pages are written.
"""
import random, json, os, subprocess, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, 'tools')
sys.path.insert(0, TOOLS)
import sw_review as R
import team_optimizer as T
import numpy as np

FIX = os.path.join(ROOT, 'tests', 'fixtures', 'synthetic-export.json')
FAILS = []


def check(name, ok, detail=''):
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f': {detail}' if detail and not ok else ''))
    if not ok:
        FAILS.append(name)


D = json.load(open(FIX, encoding='utf-8'))
n_runes = len(D['runes']) + sum(len(u.get('runes', [])) for u in D['unit_list'])

# ---- rune review, through the command line as a user runs it
with tempfile.TemporaryDirectory() as out:
    r = subprocess.run([sys.executable, os.path.join(TOOLS, 'sw_review.py'), FIX, '--offline', '--out', out],
                       capture_output=True, text=True)
    check('review: exits cleanly', r.returncode == 0, r.stderr[-500:])
    files = set(os.listdir(out)) if r.returncode == 0 else set()
    for f in ('rune-review.html', 'summary.md', 'rune-verdicts.csv', 'gem-grind-targets.csv', 'artifact-verdicts.csv'):
        check(f'review: writes {f}', f in files)
    if 'rune-verdicts.csv' in files:
        import csv
        rows = list(csv.DictReader(open(os.path.join(out, 'rune-verdicts.csv'), encoding='utf-8')))
        check('review: one row per rune', len(rows) == n_runes, f'{len(rows)} rows for {n_runes} runes')
        vcol = next((k for k in rows[0] if k.lower() == 'verdict'), None) if rows else None
        check('review: every rune has a verdict', vcol is not None and all(x[vcol] for x in rows))
    if 'rune-review.html' in files:
        page = open(os.path.join(out, 'rune-review.html'), encoding='utf-8').read()
        check('review: HTML page is a full document', page.lstrip().lower().startswith('<!doctype html') and '</html>' in page)

# ---- the review object itself
rv = R.Review(json.loads(json.dumps(D)), R.load_monsters(os.path.join(TOOLS, 'monster-data.json.gz')))
rv.runes(); rv.artifacts()
check('review: saved decks count as in use', len(rv.used) > 0)

# ---- team optimizer: the example siege team (Bernard / Julie / Galleon) on the quick search
DATA = T.load_data(None, FIX)
T.beam.__defaults__ = (200, 40, 8000)
units, ctx, checks, notes = T.optimise(json.loads(json.dumps(T.EXAMPLE)), T.Account(D), DATA, log=lambda *a: None)
check('team: builds all three units', len(units) == 3, str(len(units)))
seen = set()
for u in units:
    res = u.result
    runes = res['runes']
    check(f'team: {u.name} has six runes', len(runes) == 6, str(len(runes)))
    check(f'team: {u.name} has one rune per slot', sorted(r_['slot'] for r_ in runes) == [1, 2, 3, 4, 5, 6])
    check(f'team: {u.name} wears at most one Intangible rune', sum(1 for r_ in runes if r_['set'] in (25, 'Intangible')) <= 1)
    ids = {r_['id'] for r_ in runes}
    check(f'team: {u.name} shares no rune with a teammate', not (ids & seen))
    seen |= ids
    check(f'team: {u.name} has a positive score', res['score'] > 0, str(res['score']))
bern = next(u for u in units if u.name == 'Bernard')
check('team: the speed unit is faster than base speed', bern.result['spd'] > bern.m['spd'], str(bern.result['spd']))

# deep search: never below the normal search, same rules, and it says what is left
_quick = {'DEEP_SECONDS': 12, 'DEEP_PAIRS': 2}
_dt = {'settings': _quick, 'content': 'rta', 'units': [dict(name='Galleon', goal='bruiser', floors={'CR': 40}), dict(name='Julie', goal='damage', skill=3)]}
_n = T.optimise(json.loads(json.dumps(_dt)), T.Account(D), DATA, log=lambda *a: None)
_d = T.optimise(dict(_dt, search='deep'), T.Account(D), DATA, log=lambda *a: None)
_sum = lambda res: sum(b.result['score'] / a.result['score'] for a, b in zip(_n[0], res[0]))
_ids = [r_['id'] for u in _d[0] for r_ in u.result['runes']]
check('deep search: the team is at least as good as the normal one', _sum(_d) >= 2 - 1e-6, str(_sum(_d)))
check('deep search: twelve runes, none shared', len(_ids) == 12 == len(set(_ids)))
check('deep search: keeps the floor', next(u for u in _d[0] if u.name == 'Galleon').result['stats']['cr'] >= 40)
check('deep search: the notes say what it did', getattr(_d[1], 'deep', None) and _d[1].deep['text'] in _d[3] and (not _d[1].deep['kept'] or all(i.get('text') for i in _d[1].deep['units'].values())), str(getattr(_d[1], 'deep', None)))
check('deep search: it ran without an error', 'error' not in _d[1].deep['text'], _d[1].deep['text'])
check('deep search: the normal search is unchanged without it', not getattr(_n[1], 'deep', None) and not any('Deep search' in x for x in _n[3]))

# a search that ran out of time says why, and which main stats to keep; a rerun starts from the build of an earlier run
_g = next(u for u in _n[0] if u.name == 'Galleon'); _gr = dict(_g.result); _g.result = dict(_gr, lo=_gr['spd'] - 1, hi=10_000, deep=dict(bound=None, tried=0))
_w = _g.result['deep']['wide'] = T.deep_wide(_g); _wt = T.deep_text(_g); _mains = {str(r_['slot']): T.ST[r_['main']] for r_ in _gr['runes'] if r_['slot'] in (2, 4, 6)}
check('deep search out of time: names the speed minimum and the free main stats', len(_w['why']) == 2 and _w['mains'] == _mains and 'The time ran out' in _wt and all(x in _wt for x in _w['why']), _wt)
_g.spec['slot_main'] = {k: [v] for k, v in _mains.items()}; _g.result['lo'] = 0; _w = T.deep_wide(_g)
check('deep search out of time: nothing left to fix when the main stats are fixed', _w == dict(why=[], mains=None), str(_w))
_from = dict(runes=[r_['id'] for r_ in _gr['runes']], arts=[a['id'] for a in _gr['arts']])
_s = T.optimise({'settings': _quick, 'content': 'rta', 'search': 'deep', 'units': [dict(_dt['units'][0], deep_seconds=5, deep_start=_from, slot_main=_g.spec['slot_main'])]}, T.Account(D), DATA, log=lambda *a: None)[0][0].result
check('deep search: a rerun from an earlier build with its main stats kept is never worse', _s['score'] >= _gr['score'] * (1 - 1e-9) and {str(r_['slot']): T.ST[r_['main']] for r_ in _s['runes'] if r_['slot'] in (2, 4, 6)} == _mains, f"{_s['score']} {_gr['score']}")

# what the player fixed stays fixed: artifacts, relic, a locked set of runes
_own = [a['id'] for a in _n[0][1].result['arts']]; _all = [u.result for u in T.optimise({'content': 'rta', 'exclude_artifacts': _own, 'units': [_dt['units'][1]]}, T.Account(D), DATA, log=lambda *a: None)[0]][0]
_fix = dict(_dt['units'][1], use_arts=[a['id'] for a in _all['arts']], relic='none')
_f = T.optimise({'settings': _quick, 'content': 'rta', 'search': 'deep', 'units': [_fix]}, T.Account(D), DATA, log=lambda *a: None)
check('deep search: keeps the artifacts the player chose', sorted(a['id'] for a in _f[0][0].result['arts']) == sorted(_fix['use_arts']) and sorted(_fix['use_arts']) != sorted(_own) and not _f[0][0].result.get('relic'))
# planned kills and the passes that come after: still described, and no kill less sure
_kt = dict(json.loads(json.dumps(T.EXAMPLE)), settings=_quick, kill_checks=[{'name': 'Wave 1', 'target': {'def': 800, 'max_hp': 12000}, 'attackers': [{'unit': 'Julie', 'skill': 3}]}])
_k = [T.optimise(dict(json.loads(json.dumps(_kt)), search=m), T.Account(D), DATA, log=lambda *a: None) for m in ('auto', 'deep')]
check('deep search with planned kills: no kill gets less sure', T.kill_rate(_k[1])[0] >= T.kill_rate(_k[0])[0] - 0.002, str([T.kill_rate(x) for x in _k]))
_spd = [next(u for u in x[0] if u.goal == 'speed').result['spd'] for x in _k]
check('deep search: a monster built for speed keeps its speed', _spd[1] >= _spd[0], str(_spd))
check('deep search with planned kills: the report says what it did', 'error' not in _k[1][1].deep['text'] and _k[1][1].deep['text'] in _k[1][3], str(_k[1][1].deep))

# build styles (2026-12-21): player-picked direction with soft targets
def _style(**kw):
    t = {"content": "rta", "units": [dict(name='Galleon', **kw)]}
    return T.optimise(t, T.Account(D), DATA, log=lambda *a: None)[0][0].result
s_none = _style(goal='bruiser')
s_wall = _style(style='res_wall'); s_must = _style(style='res_wall', style_strength='must')
check('styles: ten styles, each with a help line and known target keys', len(T.STYLES) == 10 and all(v.get('help') and all(k in T.STYLE_KEYS for k in v['targets']) for v in T.STYLES.values()))
check('styles: every target key has an "i" note', all(k in T.STYLE_TARGET_HELP for k in T.STYLE_KEYS))
check('styles: RES wall raises resistance over no style', float(s_wall['stats']['res']) >= float(s_none['stats']['res']), f"{s_wall['stats']['res']} vs {s_none['stats']['res']}")
check('styles: the result carries the style report', s_wall.get('style', {}).get('label') == 'RES wall')
check('styles: Must makes the RES target a floor (met or no build)', all(t_['met'] for t_ in s_must['style']['targets']))

# ---- Sonia-proof: Galleon's combat DEF kept above 60% of a 2,200 ATK enemy Sonia (needs 1,321)
team_sp = json.loads(json.dumps(T.EXAMPLE)); team_sp['content'] = 'rta'   # Sonia-proof is an RTA option
for u_ in team_sp['units']:
    if u_['name'] == 'Galleon': u_['sonia_proof'] = 2200
units_sp, ctx_sp, _, _ = T.optimise(team_sp, T.Account(D), DATA, log=lambda *a: None)
gal = next(u for u in units_sp if u.name == 'Galleon')
check('team: Sonia-proof Galleon keeps combat DEF of at least 1,321', bool(gal.result) and float(gal.result['stats']['df']) >= 1321,
      str(gal.result and float(gal.result['stats']['df'])))

# ---- Boomerang Warrior + Chakram Dancer team-up filled in by itself on planned kills
def dragons(kills, sim=False):
    team = {"content": "dungeon", "target": {"def": 1300, "max_hp": 60000, "res": 30}, "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Shaina", "goal": "damage"}],
            "kill_checks": kills}
    if sim: team["turn_sim"] = {"enemies": [{"name": "E", "spd": 60}]}
    r_ = T.optimise(team, T.Account(D), DATA, log=lambda *a: None)
    return r_[1].kill_results[0], r_[3]
parts = lambda k: [(p_['unit'], p_['skill'], p_.get('team_up_of')) for p_ in k['parts']]
boss = {"boss": True}
ks, kn = dragons([{"name": "single", "attackers": [{"unit": "Sabrina", "skill": 2}]},
                  {"name": "none", "attackers": [{"unit": "Sabrina", "skill": 2, "with": []}]},
                  {"name": "aoe", "attackers": [{"unit": "Shaina", "skill": 2}]},
                  {"name": "aoe boss", "target": boss, "attackers": [{"unit": "Shaina", "skill": 2}]}])
check('team-up: the partner is filled in with its skill 1', parts(ks[0]) == [('Sabrina', 2, None), ('Shaina', 1, 'Sabrina')], str(parts(ks[0])))
check('team-up: an empty "with" means no partner', parts(ks[1]) == [('Sabrina', 2, None)], str(parts(ks[1])))
check('team-up: not after a skill that hits all enemies', parts(ks[2]) == [('Shaina', 2, None)], str(parts(ks[2])))
check('team-up: after that skill against a boss', parts(ks[3]) == [('Shaina', 2, None), ('Sabrina', 1, 'Shaina')], str(parts(ks[3])))
check('team-up: the report names what was added', any('attack together' in x_ for x_ in kn))
# joining a partner's attack takes a turn off the cooldowns (Zan 2026-12-24)
sim_ = lambda j_: [m_['skill'] for m_ in T.atb_simulate({"tick": 0.07, "turns": 4, "units": [dict(name="A", spd=200, joined_by=j_, skills=[dict(slot=1)]),
    dict(name="B", spd=150, cd_start={2: 1}, skills=[dict(slot=1), dict(slot=2, cd=3)])]}) if m_['name'] == 'B'][0]
check('team-up: joining an attack takes a turn off the cooldowns', (sim_(None), sim_('B')) == (1, 2), str((sim_(None), sim_('B'))))
# the co-op line (225) and Female Warrior both add to the artifact damage lines, on the leading attack too (measured 2026-12-24)
D_plain = D; D = json.loads(json.dumps(D))
for a_ in list(D['artifacts']) + [x_ for u_ in D['unit_list'] for x_ in u_.get('artifacts') or []]: a_['sec_effects'] = [[225, 15, 0, 0, 0]]
co, _ = dragons([{"name": "joint", "attackers": [{"unit": "Shaina", "skill": 1}]}, {"name": "alone", "attackers": [{"unit": "Shaina", "skill": 1, "with": []}]},
                 {"name": "buffed", "target": {"buffed": True}, "attackers": [{"unit": "Shaina", "skill": 1}]}])
D = D_plain
j_, a_, b_ = (k_['parts'][0]['crit'] for k_ in co)
check('co-op line: also raises the leading attack of a joint attack', 1.1 < j_ / a_ < 1.3, str(j_ / a_))
check('Female Warrior: adds to the artifact lines instead of multiplying', 1.05 < j_ / b_ < 1.19, str(j_ / b_))
# Shaina's passive breaks DEF on every hit, so her second hit gets it also when hers is the last skill listed
last = [{"name": "last hit", "attackers": [{"unit": "Sabrina", "skill": 1, "with": []}, {"unit": "Shaina", "skill": 2}]}]
late = [d_ for d_ in dragons(last, True)[0][0]['debuffs'] if d_['unit'] == 'Shaina']
check('DEF break: a per-hit passive helps its own later hits in the last skill (simulated turn order)', len(late) == 1 and not late[0]['late'], str(late))

# ---- Agrius ignores more of a boss's DEF the bigger his speed lead over it (measured on Zan's Punisher's Crypt clip, 2026-12-24)
D_ag = json.loads(json.dumps(D)); ag_u = next(u_ for u_ in D_ag['unit_list'] if len(u_['runes']) == 6); ag_u['unit_master_id'] = 34112
ag_t = lambda **k_: dict({"max_hp": 150000, "def": 2338, "element": "Light", "boss": True}, **k_)
ag_team = {"content": "dungeon", "pool": "all", "target": ag_t(), "units": [{"name": "Agrius", "goal": "damage", "skill": 2, "buffs": []}],
           "kill_checks": [{"name": str(i_), "target": ag_t(**k_), "attackers": [{"unit": "Agrius", "skill": 2}]} for i_, k_ in
                           enumerate([dict(spd=999), dict(spd=130), dict(spd=130, slow=True), dict(spd=1), dict(spd=1, boss=False)])]}
ag_h = [k_['parts'][0]['crit'] for k_ in T.optimise(ag_team, T.Account(D_ag), DATA, log=lambda *a: None)[1].kill_results[0]]
check('Agrius: no DEF ignore against a faster boss or outside boss battles', abs(ag_h[0] - ag_h[4]) < 1, str(ag_h))
check('Agrius: more damage the bigger the speed lead, and slow on the boss widens it', ag_h[0] <= ag_h[1] < ag_h[2] <= ag_h[3], str(ag_h))

# ---- Chilling gains 15 speed per buff on him: Will and a teammate's Shield set are up from the start (Zan 2027-01-02)
D_ch = json.loads(json.dumps(D)); ch_six = [u_ for u_ in D_ch['unit_list'] if len(u_['runes']) == 6]
for u_, mid_ in zip(ch_six, (20711, 34112)): u_['unit_master_id'] = mid_
def ch_run(sets, mate):
    r_ = T.optimise({"content": "arena", "pool": "all", "turn_order": ["Chilling", "Agrius"], "target": {"max_hp": 40000, "def": 1200}, "turn_sim": {"enemies": [{"name": "E", "spd": 100}], "turns": 3},
                     "units": [{"name": "Chilling", "goal": "speed", "two_sets": sets, "min_sets": {sets[0]: 1}}, {"name": "Agrius", "goal": "damage", "skill": 2, "two_sets": mate, "min_sets": {mate[0]: 1} if mate else {}}]},
                    T.Account(D_ch), DATA, log=lambda *a: None)
    c_ = next(u_ for u_ in r_[0] if u_.name == 'Chilling')
    return T.start_buffs(c_, r_[0]), r_[1]
ch_b, ch_x = ch_run(['Will'], ['Shield'])
check('Chilling: Will and a teammate\'s Shield set are up at the start', ch_b == {'Immunity': 1, 'Shield': 3}, str(ch_b))
check('Chilling: after skill 2 the turn order lists his own two buffs and the shield', 'Chilling has 3 buffs: +45 SPD' in ch_x.turn_results['moves'][0]['notes'], str(ch_x.turn_results['moves'][0]))

# ---- a Homunculus uses the skills its copy has learned, not its first ones
homu = T.learned_skills({'skills': [[10131012, 5], [10132021, 6], [10133030, 5], [10134000, 1]]}, DATA['1000113'])
check('homunculus: the learned skills replace the first ones', [s_['name'] for s_ in homu['skills']] ==
      ['Shock Ray - Amplify', 'Air Magic Bullet - Advance', 'Sharp Wind', 'Magic Power Explosion (Passive)'], str([s_['name'] for s_ in homu['skills']]))
check('homunculus: without learned skills the first ones stay', T.learned_skills({'skills': [[10131000, 1]]}, DATA['1000113'])['skills'] == DATA['1000113']['skills'])

# ---- damage effects the skill data leaves out (checked against real hits, 2026-12-24)
def swapped(mid, name, skill, kills, **unit_):
    """The first monster with six finished 6-star runes turned into another one, keeping its runes; the crit damage of each kill."""
    Dx = json.loads(json.dumps(D)); ux = next(u_ for u_ in Dx['unit_list'] if len(u_['runes']) == 6 and
                                                    all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in u_['runes'])); ux['unit_master_id'] = mid
    runes_ = [r_['rune_id'] for r_ in ux['runes']]
    team = {"content": "arena", "pool": "all", "target": {"max_hp": 40000, "def": 1200, "element": "Water"},
            "units": [dict({"name": name, "unit_id": ux['unit_id'], "goal": "damage", "skill": skill, "use_runes": runes_, "buffs": []}, **unit_)],
            "kill_checks": [{"name": str(i_), "target": dict({"max_hp": 40000, "def": 1200, "element": "Water"}, **k_),
                             "attackers": [{"unit": name, "skill": skill}]} for i_, k_ in enumerate(kills)]}
    got = T.optimise(team, T.Account(Dx), DATA, log=lambda *a: None)
    return got[0][0], [k_['parts'][0]['crit'] for k_ in got[1].kill_results[0]]
saved_ = T.SKILL_CRIT.pop(2915); plain_ = swapped(14415, 'Grogen', 3, [{}])[1][0]; T.SKILL_CRIT[2915] = saved_
gu_, gr_ = swapped(14415, 'Grogen', 3, [{}])
check('Grogen S3: his +150% CRIT DMG counts', 1.2 < gr_[0] / plain_ < 1.75, str(gr_[0] / plain_))
check('Grogen S1: no bonus from skill 3', T.SKILL_CRIT.get(gu_.skill(1)['c2u']) is None)
el_ = [swapped(19214, 'Elsharion', 1, [{}], own_buffs=n_)[1][0] for n_ in (0, 2, 4)]
# artifact additional damage does not grow with ATK here, so the totals rise by less than the ATK does
check('Elsharion: +30% ATK per buff, added up', abs((el_[2] - el_[0]) / (el_[1] - el_[0]) - 2) < 0.02 and 1.6 < el_[2] / el_[0] < 2.21, str(el_))
ab_ = swapped(19214, 'Elsharion', 1, [{}], buffs=['atk_up'])[1][0]
check('Elsharion: buffs in her plan count without typing them, and add to the ATK buff', 1.45 < ab_ / el_[0] < 1.81, str(ab_ / el_[0]))
dbf_ = swapped(next(int(k_) for k_, m_ in DATA.items() if m_['name'] == 'Argen'), 'Argen', 3, [{"brand": False}, {"brand": True}, {"brand": True, "slow": True}])[1]
check('Argen S3: +25% per debuff on the enemy', dbf_[0] < dbf_[1] < dbf_[2] and 1.1 < dbf_[2] / dbf_[1] < 1.26, str(dbf_))
dbn_ = swapped(next(int(k_) for k_, m_ in DATA.items() if m_['name'] == 'Argen'), 'Argen', 3, [{"brand": False}], enemy_debuffs=4)[1][0]
check('Argen S3: a typed debuff count is used', 1.5 < dbn_ / dbf_[0] < 2.01, str(dbn_ / dbf_[0]))

# ---- guild content adds the Flag of Rage (+25% CRIT DMG) on top of the towers
cds_ = {}
for c_ in ('arena', 'siege', 'wgb', 'dungeon'):
    t_ = {"content": c_, "pool": "all", "units": []}
    cds_[c_] = T.Ctx(t_, [], DATA).b['cd']
check('guild flag: +25% CRIT DMG in siege and guild war only', cds_ == {'arena': 25, 'siege': 50, 'wgb': 50, 'dungeon': 25}, str(cds_))

# ---- two tight limits at once: the search looks again, steered toward the limits, before it says "no build" (2026-12-24)
T.beam.__defaults__ = (30, 10, 1500)   # a search this small loses every state that can reach both limits
two_ = T.optimise({"content": "dungeon", "pool": "all", "units": [{"name": "Julie", "goal": "damage", "skill": 3, "floors": {"CR": 100},
                                                                   "speed": {"min_plus": 130}}]}, T.Account(D), DATA, log=lambda *a: None)[0][0].result
T.beam.__defaults__ = (200, 40, 8000)
check('search: a build that meets a CRIT Rate and a speed minimum is found', bool(two_) and float(two_['stats']['cr']) >= 100 and two_['rune_spd'] + two_['swift_b'] >= 130,
      str(two_ and (float(two_['stats']['cr']), two_['rune_spd'])))

# ---- each monster is scored against the enemy it is planned to kill, not always the boss (2026-12-24)
pt_team = {"content": "dungeon", "pool": "all", "target": {"def": 2500, "max_hp": 300000, "element": "Fire", "boss": True, "def_break": True},
           "units": [{"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "damage"}],
           "kill_checks": [{"name": "wave", "target": {"def": 1400, "max_hp": 30000, "element": "Water"}, "attackers": [{"unit": "Julie", "skill": 3}]},
                           {"name": "boss", "target": {"def": 2500, "max_hp": 300000, "element": "Fire", "boss": True}, "attackers": [{"unit": "Julie", "skill": 1}, {"unit": "Galleon", "skill": 2}]}]}
pt_ = lambda **k_: T.optimise(dict(json.loads(json.dumps(pt_team)), **k_), T.Account(D), DATA, log=lambda *a: None)
pu_, _, _, pn_ = pt_()
check('own target: the wave opener is scored on the wave enemy with full DEF, the other one on the boss',
      (pu_[0].own_target['max_hp'], pu_[0].own_target['def_break'], pu_[1].own_target['max_hp']) == (30000, False, 300000), str([u_.own_target for u_ in pu_]))
check('own target: the notes say who is scored against what', any('Julie S3 vs wave' in x_ for x_ in pn_))
check('own target: "plan_targets": false scores everyone against the team target', all(not getattr(u_, 'own_target', None) for u_ in pt_(plan_targets=False)[0]))

# ---- Fight sets finished by an Intangible rune count for the whole team too (rule 2.13, 2026-12-24)
def fight_seen(sets_):
    """How many Fight sets a teammate gets from a monster wearing runes of these sets."""
    Dx = json.loads(json.dumps(D)); full = [u_ for u_ in Dx['unit_list'] if len(u_['runes']) == 6 and
                                                      all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in u_['runes'])][:2]
    full[0]['unit_master_id'], full[1]['unit_master_id'] = 19214, 14415
    for i_, r_ in enumerate(sorted(full[0]['runes'], key=lambda r_: r_['slot_no'])): r_['set_id'] = sets_[i_]
    for r_ in full[1]['runes']: r_['set_id'] = 4
    team = {"content": "dungeon", "pool": "all", "units": [{"name": n_, "unit_id": u_['unit_id'], "goal": "damage", "use_runes": [r_['rune_id'] for r_ in u_['runes']]}
                                                           for n_, u_ in zip(('Elsharion', 'Grogen'), full)]}
    return T.optimise(team, T.Account(Dx), DATA, log=lambda *a: None)[0][1].result['ts'][19]
check('team Fight sets: five Fight and one Intangible are three sets', fight_seen([19] * 5 + [25]) == 3)
check('team Fight sets: an Intangible with two other broken sets adds nothing', fight_seen([19, 19, 19, 4, 2, 25]) == 1)

# ---- 2026-12-24, gaps found by rebuilding real dungeon teams ----
def one_(unit, **team):
    t_ = dict({"content": "dungeon", "pool": "all"}, **team); us_ = [unit] if isinstance(unit, dict) else unit
    return T.optimise(json.loads(json.dumps(dict(t_, units=us_))), T.Account(D), DATA, log=lambda *a: None)
jul_ = {"name": "Julie", "goal": "damage", "skill": 3, "floors": {"CR": 90, "CD": 900}, "speed": {"min_plus": 40}}
check('logged minimums: out of reach as hard limits, no build', one_(jul_)[0][0].result is None)
su_, _, _, sn_ = one_(dict(jul_, soft_floors=["CR", "CD", "SPD+"]))
sr_ = su_[0].result
check('soft minimums: the closest build is used instead', bool(sr_) and 'CD' in sr_['relaxed'] and sr_['rune_spd'] + sr_['swift_b'] >= 40)
check('soft minimums: the shortfall is reported', bool(sr_) and any(x_['key'] == 'CD' for x_ in sr_['short']) and any('SHORT OF THE LOGGED BUILD' in n_ for n_ in sn_))
er_ = one_(dict(jul_, floors={"CR": 60}, soft_floors=["CR", "SPD+"]))[0][0].result
check('soft minimums: stay hard when a build meets them', bool(er_) and not er_['relaxed'] and float(er_['stats']['cr']) >= 60)

tr_ = one_(dict(jul_, floors={"ACC": 300}, target_floors=["ACC"]))[0][0].result
check('target floors: a target never blocks the build', bool(tr_) and tr_['short'][0]['key'] == 'ACC')

wl_ = one_({"name": "Julie", "goal": "damage", "skill": 3, "min_sets": {"Will": 1}})[0][0].result
wn_ = [r_['set'] for r_ in wl_['runes']] if wl_ else []
check('min_sets: a Will set can be required', wn_.count(15) >= 2 or (wn_.count(15) == 1 and 25 in wn_), str(wn_))

fs_ = lambda **k_: sum(r_['set'] == 19 for r_ in one_([{"name": "Galleon", "goal": "tank"}, {"name": "Julie", "goal": "damage"}], settings={"FIGHT_SUPPORT_VALUE": 1.0}, **k_)[0][0].result['runes'])
check('Fight value: a support takes Fight sets for its damage dealers', fs_() >= 2 and fs_() > fs_(fight_value=False), str((fs_(), fs_(fight_value=False))))

pa_ = one_([{"name": "Galleon", "goal": "tank"}, {"name": "Julie", "goal": "damage"}], settings={"FIGHT_SUPPORT_VALUE": 1.0})[0]
pr_ = one_([{"name": u_.name, "goal": u_.goal, "use_runes": [r_['id'] for r_ in u_.result['runes']], "use_arts": [a_['id'] for a_ in u_.result['arts']]} for u_ in pa_], fight_value=False)[0]
check('Fight value: the score shown is plain damage or bulk, without the bonus', all(abs(x_.result['score'] / y_.result['score'] - 1) < 1e-6 for x_, y_ in zip(pa_, pr_)), str([(x_.result['score'], y_.result['score']) for x_, y_ in zip(pa_, pr_)]))

bk_ = {"name": "boss", "target": {"def": 1000, "max_hp": 400000, "element": None, "boss": True, "barrier_hits": 7}}
bu_ = [{"name": "Julie", "goal": "damage", "skill": 3}]
br_ = lambda n_, bar_=7: one_(bu_, kill_checks=[dict(bk_, target=dict(bk_["target"], barrier_hits=bar_), attackers=[{"unit": "Julie", "skill": 3}] * n_)])[1].kill_results[0][0]
hits_ = br_(1)['hits']
check('Soul Barrier: one barrier for the whole team', br_(1)['expected'] < br_(1, 0)['expected'] and abs((br_(3)['expected'] / br_(3, 0)['expected']) - (3 * hits_ - 7) / (3 * hits_)) < 0.06,
      str((hits_, br_(3)['expected'] / br_(3, 0)['expected'])))
check('Soul Barrier: it does not zero the build score', one_(bu_, target=bk_['target'])[0][0].result['score'] > 1000)

# bombs and continuous damage in a whole build (2027-01-02): Taurus plants, Hemos leaves continuous damage, the enemy moves in between
mid_ = lambda n_, a_: next(k_ for k_, m_ in DATA.items() if m_['name'] == n_ and m_['awaken'] == a_)
bt_ = [{"name": "Taurus", "unit_master_id": mid_('Taurus', 1), "goal": "damage"}, {"name": "Hemos", "awaken": 2, "unit_master_id": mid_('Hemos', 2), "goal": "bruiser"}]
bo_ = one_(bt_, kill_checks=[{"name": "golem", "target": {"def": 1200, "max_hp": 60000, "element": "Water", "res": 15}, "attackers": [{"unit": "Hemos", "skill": 2}, {"unit": "Taurus", "skill": 2, "enemy_turns": 2}]}])
bk1_ = bo_[1].kill_results[0][0]; tau_ = bo_[0][0].result
check('bombs and continuous damage reach the kill check and the report', bk1_.get('error') is None and bk1_['bombs'][0]['off'] and bk1_['dots']['ticks'] == 2 and any('bomb of Taurus S2 deals' in n_ for n_ in bo_[3]), str(bk1_))
bw_ = lambda f_: one_(bt_, kill_checks=[{"name": "golem", "target": {"def": 1200, "max_hp": 5000, "element": "Water", "res": 15}, "attackers": [{"unit": "Taurus", "skill": 2, "enemy_turns": 2}]}], turn_sim={"enemies": [{"name": "golem", "spd": 50}], "enemy_turn_fails": f_})[1].kill_results[0][0]
bw1_, bw2_ = bw_(False), bw_(True)
check('a plan that waits for its bomb says so, and fails where an enemy turn loses the run', 'waits for 2 enemy turns' in bw1_['turn_note'] and abs(bw1_['chance'] - 0.85) < 0.02 and bw2_['chance'] == 0, str((bw1_['turn_note'], bw1_['chance'], bw2_['chance'])))
check('a bomber is scored on its bomb', abs(tau_['score'] / (bk1_['bombs'][0]['damage']) - 1) < 1e-6, str((tau_['score'], bk1_['bombs'][0]['damage'])))

ak_ = [{"name": "Wave 1 golem", "wave": 1, "target": {"def": 800, "max_hp": 9000, "element": None, "boss": False}}, {"name": "Wave 2 boss", "wave": 2, "target": {"def": 1500, "max_hp": 110000, "element": None, "boss": True}}]
ts_ = {"enemies": [{"name": "golem", "spd": 90}], "waves": [{"name": "Wave 1", "enemies": [{"name": "golem", "spd": 90}]}, {"name": "Wave 2", "enemies": [{"name": "boss", "spd": 100}]}]}
au_, ac_, _, an_ = one_([{"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "bruiser"}], kill_checks=ak_, turn_sim=ts_)
kr_ = ac_.kill_results[0]
check('blank attackers: Julie opens the wave with skill 3', (kr_[0]['parts'][0]['unit'], kr_[0]['parts'][0]['skill']) == ('Julie', 3), str(kr_[0]['parts'][0]['unit']))
check('blank attackers: the boss takes several rounds of hits until it dies', kr_[1]['chance'] >= 0.98 and len(kr_[1]['parts']) >= 3 and kr_[1].get('auto_attackers'), str((kr_[1]['chance'], len(kr_[1]['parts']))))

# Julie S3 needs full HP (6 hits, sure AI); reflect damage on one wave has to be won back before the next (Zan 2026-12-24)
w_ = lambda hp, sh, loss=8386.: float(T.full_hp_walk(np.array([hp]), [(loss, True), (0., False), (loss, True)], sh, 20)[0])
check('full HP: enough HP heals the reflect back over two waves', w_(21324., 0) == 0)
check('full HP: less HP falls short without a Shield set', w_(18244., 0) > 0.01)
check('full HP: the same HP is fine with a Shield set', w_(18244., 1483) == 0)
check('full HP: only one cleared wave heals half as much', float(T.full_hp_walk(np.array([21324.]), [(8386., True), (0., True)], 0, 20)[0]) > 0.1)
gol_ = lambda n_, w: {"name": f"Wave {w} golem", "wave": w, "target": {"def": 800, "max_hp": 24000, "element": None, "boss": False, "reflect": 15, "count": n_}, "attackers": [{"unit": "Julie", "skill": 3}]}
def fh_(n_, heal=20, **unit):
    u_, c_, _, n2_ = one_([dict({"name": "Julie", "goal": "damage", "skill": 3}, **unit)], kill_checks=[gol_(n_, 1), gol_(n_, 2)], wave_heal=heal)
    return u_[0].result, c_.kill_results, n2_
r1_, k1_, _ = fh_(1, 100)
keep_ = dict(use_runes=[r_['id'] for r_ in r1_['runes']], use_arts=[a_['id'] for a_ in r1_['arts'] if a_])
r0_, k0_, n0_ = fh_(1, 0, **keep_)
check('full HP: no healing means the second wave fails', k0_[0][1]['chance'] == 0 and k0_[0][1]['full_hp']['missing'] > 0 and k0_[1] == 0, str(k0_[0][1].get('full_hp')))
check('full HP: the report says why and how to fix it', any('reflect damage' in x_ and 'Shield set' in x_ for x_ in n0_))
check('full HP: full healing passes', k1_[0][1]['full_hp']['missing'] == 0)
r2_, k2_, _ = fh_(1, 0)
check('full HP: the search finds a build that stays at full HP', k2_[0][1]['full_hp']['missing'] == 0, str(k2_[0][1]['full_hp']))
check('full HP: enemies without a reflect passive change nothing', getattr(one_([{"name": "Julie", "goal": "damage", "skill": 3}], kill_checks=[dict(gol_(1, w), target=dict(gol_(1, w)['target'], reflect=0)) for w in (1, 2)])[0][0], 'full_hp', None) is None)
kf_ = one_([{"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "bruiser"}], kill_checks=[dict(ak_[0], target=dict(ak_[0]['target'], max_hp=110000))], turn_sim=dict(ts_, waves=ts_['waves'][:1]))
check('blank attackers: single-target hits fill in when the AoE is not enough, and the report says so',
      kf_[1].kill_results[0][0].get('one_enemy') and not kr_[0].get('one_enemy') and any('single-target hits, all on this one enemy' in n_ for n_ in kf_[3]), str([(p_['unit'], p_['skill']) for p_ in kf_[1].kill_results[0][0]['parts']]))
kd_ = one_([{"name": "Julie", "goal": "damage", "speed": {"min_plus": 40}}, {"name": "Galleon", "goal": "bruiser", "speed": {"max_plus": 30}}], kill_checks=[dict(ak_[0], target=dict(ak_[0]['target'], def_break=None, max_hp=28000))], turn_sim=dict(ts_, waves=ts_['waves'][:1]))[1].kill_results[0][0]
check('blank attackers: a DEF break that lands after the opener is not taken as up, so more hits are added', kd_['chance'] >= 0.98 and len(kd_['parts']) >= 2, str((kd_['chance'], [(p_['unit'], p_['skill']) for p_ in kd_['parts']])))
check('sure openers: Julie S3 is not called random', not any('relies on Julie using S3' in n_ for n_ in an_))

sk_ = lambda **k_: one_([{"name": "Julie", "goal": "damage", "skill": 3}], kill_checks=[{"name": "wave", "target": {"def": 900, "max_hp": 12000, "element": None}, "attackers": [{"unit": "Julie", "skill": 3}]}], **k_)[1].kill_results[0][0]['chance']
check('safe kills: the kill is at least as sure as with average damage', sk_() >= sk_(safe_kills=False) - 0.002, str((sk_(), sk_(safe_kills=False))))

# ---- extra turns and full attack bars (Kyle and every other skill that gives one)
import atb_sim as A
check('extra turns: the skill tables are the same in atb_sim.py', all(getattr(A, k_) == getattr(T, k_) for k_ in ('EXTRA_TURN', 'FULL_BAR', 'ALLY_TURN', 'KILL_CD', 'CHARGED')))
SK_ = {s_['c2u']: s_ for m_ in DATA.values() for s_ in m_['skills']}
check('extra turns: every listed skill id is in the data', all(i_ in SK_ for t_ in (T.EXTRA_TURN, T.FULL_BAR) for i_ in t_))
ef_ = lambda *ids: [T.atb_skill_effects(SK_[i_]) for i_ in ids]
bas_ = dict(slot=1); run_ = lambda sk, n=4, foes=(), **k_: T.atb_simulate(dict({"tick": 0.07, "turns": n, "units": [dict(dict(name="A", spd=200, skills=sk), **k_.pop('unit', {})), dict(name="B", spd=190, skills=[bas_])], "enemies": list(foes)}, **k_))
nm_ = lambda sq: ' '.join(f"{m_['name']}{m_['skill'] or ''}" for m_ in sq)
kyle_ = [i_ for i_, s_ in SK_.items() if i_ in (14726, 14721, 14716)]
check('extra turns: Kyle moves twice, once per turn, and does not use skill 2 twice in a row', nm_(run_(ef_(*kyle_), 5)) == 'A2 A1 B1 A2 A1', nm_(run_(ef_(*kyle_), 5)))
check('extra turns: Kyle\'s first turn of the battle has no +100%, his second has', [m_['unhit'] for m_ in run_(ef_(*kyle_), 2)] == [False, True])
fo_ = run_(ef_(*kyle_), 6, [dict(name="E", spd=195)])
check('extra turns: an enemy turn in between takes the +100% off', [m_['unhit'] for m_ in fo_ if m_['name'] == 'A'][:3] == [False, True, False], str([(m_['name'], m_['unhit']) for m_ in fo_]))
check('extra turns: a 20% chance does not count', nm_(run_(ef_(8802), 2)) == 'A1 B1')
check('extra turns: unless the player asks for it, then once per turn', nm_(run_(ef_(8802), 3, unit=dict(extra_turns='always'))) == 'A1 A1 B1')
check('extra turns: "if the enemy dies" counts on a planned kill only', (nm_(run_(ef_(6202), 2)), nm_(run_(ef_(6202), 3, kill_turns={'a': [1]}))) == ('A1 B1', 'A1 A1 B1'))
check('extra turns: a critical hit condition needs a sure crit', (nm_(run_([bas_] + ef_(3314), 2)), nm_(run_([bas_] + ef_(3314), 3, unit=dict(sure_crit=True)))) == ('A3 B1', 'A3 A1 B1'))
check('extra turns: Luna refills her attack bar at full HP', [m_['notes'] for m_ in run_([bas_] + ef_(5515), 1)] == ['self +100% ATB'])
lu_ = [m_ for m_ in run_([bas_] + ef_(5515), 6, [dict(name="E", spd=210)]) if m_['skill'] == 3]
check('extra turns: but not once an enemy has moved', lu_[0]['notes'] == '', str(lu_))
check('extra turns: a Samurai does not use an uncharged skill 4', nm_(run_([bas_] + ef_(8017), 2)) == 'A1 B1')
def twice_(plan, n_hp=60000, **unit):
    Dx = json.loads(json.dumps(D)); fr_ = next(u_ for u_ in Dx['unit_list'] if len(u_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in u_['runes']))
    fr_['unit_master_id'] = 24811
    t_ = {"content": "dungeon", "pool": "all", "units": [dict({"name": "Kyle", "unit_id": fr_['unit_id'], "goal": "damage", "use_runes": [r_['rune_id'] for r_ in fr_['runes']]}, **unit)],
          "kill_checks": [{"name": "boss", "target": {"def": 900, "max_hp": n_hp, "element": None, "boss": True, "def_break": False}, "attackers": plan}]}
    return T.optimise(t_, T.Account(Dx), DATA, log=lambda *a: None)[1].kill_results[0][0]
k2_ = twice_([{"unit": "Kyle", "skill": 2}]); ks_ = {x_['skills']: x_ for x_ in k2_['mixes']}
check('moves twice: one planned hit gets its second one', len(k2_['parts']) == 2)
check('moves twice: every mix of skills is tried, skill 2 only once', sorted(ks_) == ['Kyle S1 then S1', 'Kyle S1 then S2', 'Kyle S2 then S1'], str(sorted(ks_)))
check('moves twice: the second hit does double damage', abs(k2_['parts'][1]['expected'] / k2_['parts'][0]['expected'] - 2) < 0.1, str([p_['expected'] for p_ in k2_['parts']]))
mid_ = (ks_['Kyle S1 then S1']['expected'] + ks_['Kyle S1 then S2']['expected']) / 2; km_ = twice_([{"unit": "Kyle", "skill": 2}], mid_)
check('moves twice: the weakest mix is the one that counts', km_['chance'] == min(x_['chance'] for x_ in km_['mixes']) < max(x_['chance'] for x_ in km_['mixes']), str(km_['mixes']))
check('moves twice: a plan that lists both hits gets no third', len(twice_([{"unit": "Kyle", "skill": 2}, {"unit": "Kyle", "skill": 1}])['parts']) == 2)

# a move order that the finished builds break (kept or tested runes) is said out loud
def order_note_(names):
    t_ = {"content": "dungeon", "pool": "all", "turn_order": names, "units": [{"name": u_.name, "goal": u_.goal, "use_runes": [r_['id'] for r_ in u_.result['runes']]} for u_ in pa_]}
    return [x_ for x_ in T.optimise(t_, T.Account(D), DATA, log=lambda *a: None)[3] if x_.startswith('MOVE ORDER BROKEN')]
by_spd_ = [u_.name for u_ in sorted(pa_, key=lambda u_: -u_.result['spd'])]
check('move order: builds in the planned order get no warning', not order_note_(by_spd_), str(order_note_(by_spd_)))
check('move order: builds that break it are flagged with the real order', len(order_note_(by_spd_[::-1])) == 1, str(by_spd_))

# skills that call allies (Icaru's and Raoq's Team Up): the allies' hits belong in the kill, and co-op damage counts for the caller
def called_(**atk):
    Dx = json.loads(json.dumps(D)); base_ = next(u_ for u_ in Dx['unit_list'] if len(u_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in u_['runes']))
    four_ = []
    for i_, m_ in enumerate((11032, 13911, 24811, 14415)):   # Raoq and three allies, each in a copy of the same runes
        c_ = json.loads(json.dumps(base_)); c_['unit_id'] += 10**6 * (i_ + 1); c_['unit_master_id'] = m_; c_['artifacts'] = []
        for r_ in c_['runes']: r_['rune_id'] += 10**9 * (i_ + 1); r_['occupied_id'] = c_['unit_id']
        four_.append(c_)
    Dx['unit_list'] += four_; names_ = [DATA[str(c_['unit_master_id'])]['name'] for c_ in four_]
    t_ = {"content": "dungeon", "pool": "all", "units": [{"name": n_, "awaken": DATA[str(c_['unit_master_id'])]['awaken'], "unit_id": c_['unit_id'], "goal": "damage", "use_runes": [r_['rune_id'] for r_ in c_['runes']]} for n_, c_ in zip(names_, four_)],
          "kill_checks": [{"name": "boss", "target": {"def": 900, "max_hp": 900000, "element": None, "boss": True, "def_break": False}, "attackers": [dict({"unit": names_[0], "skill": 2}, **atk)]}]}
    us_, cx_, _, _ = T.optimise(t_, T.Account(Dx), DATA, log=lambda *a: None)
    return us_[0], cx_, cx_.kill_results[0][0]
rq_, cx2_, rr_ = called_()
check('team-up: allies called by the skill are added, as many as it calls, judged on the weakest', T.team_up_pulls(rq_, rq_.skill(2)) == 2 and len(rr_['worst']['pulled']) == 2 and len(rr_['parts']) == 4, str(rr_))
check('team-up: an empty list means nobody joins the skill', len(called_(**{'with': []})[2]['parts']) == 1)
co_ = lambda L_, sl_: float(np.ravel(T.make_fn(rq_, cx2_, L_, T.art_flat([])[0], rq_.result.get('ts') or {}, set(), 0, 10_000).damage(rq_.result['stats'], [rq_.skill(sl_)]))[0])
check('team-up: co-op artifact damage counts on the skill that calls allies, not on skill 1', co_({225: 15}, 2) > co_({}, 2) * 1.05 and co_({225: 15}, 1) == co_({}, 1), str([co_(L_, x_) for L_ in ({}, {225: 15}) for x_ in (1, 2)]))
ic_ = lambda df_: T.team_up_pulls(type('U', (), {'result': {'stats': {'df': np.array([df_])}}})(), {'c2u': 2056})
check('team-up: Icaru calls three allies only from 3,301 DEF', (ic_(3301), ic_(3200)) == (3, 1))

# ---- each artifact can be picked for its own purpose (left = element, right = type)
def sides_(**k):
    u_, _, _, notes_ = T.optimise({"content": "siege", "units": [dict({"name": "Galleon", "goal": "tank"}, **k)]}, T.Account(D), DATA, log=lambda *a: None)
    r_ = u_[0].result; return {a_['type']: a_ for a_ in r_['arts']}, r_
acc_sum_ = lambda a_: sum(a_['L'].get(k_, 0) for k_ in (407, 408, 409))
ac_, ra_ = sides_(right_artifact='accuracy'); lb_, _ = sides_(left_artifact='bulk', right_artifact='accuracy', vs_element='Fire')
best_ = max((a_ for a_ in T.Account(D).arts if a_['type'] == 2 and a_['style'] in (ac_[2]['style'], 98)), key=acc_sum_)
check('right artifact for accuracy: takes an accuracy line when the box has one', acc_sum_(ac_[2]) > 0 or acc_sum_(best_) == 0, str(ac_[2]['L']))
check('right artifact for accuracy: both artifacts are there, one of each type', set(ac_) == {1, 2} and set(lb_) == {1, 2})
for bad_ in ({'left_artifact': 'accuracy'}, {'right_artifact': 'speed'}, {'vs_element': 'Earth'}, {'attack_element': 'Earth'}, {'attack_weight': 120}):
    try: sides_(**bad_); ok_ = False
    except SystemExit: ok_ = True
    check(f'artifact choice: {bad_} is refused', ok_)

# a wave that waits for teammates it does not need before its finisher moves (an order copied from a team whose opener one-shots it)
class LU_:
    def __init__(s_, n_, spd_, sk_): s_.name = n_; s_.result = {'spd': spd_}; s_.spec = {}; s_._k = sk_
    def skill(s_, sl_): return s_._k
plain_ = {'slot': 1, 'name': 'Hit', 'mult': '1.0*{ATK}', 'eff': []}; push_ = {'slot': 1, 'name': 'Push', 'mult': '', 'eff': [['Increase ATB', 100, 30, True, False]]}
def late_(chance_=1.0, sk_=plain_, auto_=True, still_=1.0, spd3_=170):
    us_ = [LU_('Opener', 180, plain_), LU_('Third', 175, sk_), LU_('Finisher', spd3_, plain_)]
    mv_ = [dict(n=i_ + 1, name=u_.name, side='A', skill=1) for i_, u_ in enumerate(us_)]
    keep_ = T.kill_checks, T.time_debuffs, T.time_buffs
    T.kill_checks = lambda *a_: ([{'chance': still_}], still_); T.time_debuffs = T.time_buffs = lambda *a_: None
    try: return T.late_finisher(us_, None, {'_auto_atk': auto_, 'attackers': [{'unit': 'Opener', 'skill': 1, '_n': 1}, {'unit': 'Finisher', 'skill': 1, '_n': 3}]}, {'chance': chance_}, mv_)
    finally: T.kill_checks, T.time_debuffs, T.time_buffs = keep_
check('late finisher: named, with who it waits for', late_() == dict(unit='Finisher', skill=1, move=3, after='Opener', idle=['Third'], could=2), str(late_()))
check('late finisher: silent when the one between is needed, speeds the team up, or the kill is not sure', [late_(still_=0.5), late_(sk_=push_), late_(chance_=0.9), late_(auto_=False), late_(spd3_=178)] == [None] * 5)

# a skill left one skill-up short, a buff that goes to the one ally whose bar is filled, and a kill that starts after another one
# (Zan 2026-12-24, Steel Fortress: Teon's late S2 fills Agrius after he has killed the side crystal, then he hits the untouched boss)
def crystal_first_(after_=True, lv_={"2": 2}, kills_=None):
    base_ = json.loads(json.dumps(next(c_ for c_ in D['unit_list'] if len(c_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in c_['runes'])))); Dx = json.loads(json.dumps(D)); four_ = []
    for i_, m_ in enumerate((14513, 10914, 11533, 34112)):   # Teshar, Teon, Bernard, Agrius
        c_ = json.loads(json.dumps(base_)); c_['unit_id'] += 10**6 * (i_ + 1); c_['unit_master_id'] = m_; c_['artifacts'] = []
        for r_ in c_['runes']: r_['rune_id'] += 10**9 * (i_ + 1); r_['occupied_id'] = c_['unit_id']
        four_.append(c_)
    Dx['unit_list'] += four_; names_ = [DATA[str(c_['unit_master_id'])]['name'] for c_ in four_]
    foe_ = {"def": 1500, "max_hp": 1, "element": "Wind", "boss": True, "def_break": False}
    t_ = {"content": "dungeon", "pool": "all", "units": [{"name": n_, "awaken": DATA[str(c_['unit_master_id'])]['awaken'], "unit_id": c_['unit_id'], "goal": "damage", "use_runes": [r_['rune_id'] for r_ in c_['runes']]} for n_, c_ in zip(names_, four_)],
          "turn_sim": {"enemies": [{"name": "Boss", "spd": 20}]},
          "kill_checks": [{"name": "crystal", "target": foe_, "attackers": [{"unit": names_[3], "skill": 2}]}, {"name": "boss", "target": foe_, "attackers": [{"unit": names_[3], "skill": 1}], "after_previous": after_}]}
    if lv_: t_["units"][1]["skill_levels"] = lv_
    if kills_: t_["kill_checks"] = [{"name": n_, "wave": 1, "target": {**foe_, "max_hp": 1e9, **tg_}, "attackers": [{"unit": names_[0], "skill": s_} for s_ in q_]} for n_, q_, tg_ in kills_]
    us_, cx_, _, _ = T.optimise(t_, T.Account(Dx), DATA, log=lambda *a: None)
    return us_, cx_.kill_results[0]
us_, kr_ = crystal_first_(); _, k0_ = crystal_first_(after_=False)
check('skill levels: one skill can be left short of max', (us_[1].skill_note, T.atb_skill_effects(us_[1].skill(2))['cd'], T.atb_skill_effects(us_[1].skill(3))['cd']) == ('max except S2 2/3', 3, 5), us_[1].skill_note)
check('kills in order: a kill set after another one uses the later moves only', kr_[1]['kill_move'] > kr_[0]['kill_move'] and k0_[1]['kill_move'] == k0_[0]['kill_move'], str([(r_['name'], r_['kill_move']) for r_ in kr_ + k0_]))
sk_ = lambda sl_, **k_: dict(dict(slot=sl_, name='', attack=True), **k_)
def given_(lv_):   # a filler whose S2 also gives an ATK buff
    return [m_['given'] for m_ in T.atb_simulate({'units': [{'name': 'Filler', 'spd': 300, 'skills': [sk_(1), sk_(2, cd=lv_, fill=100, gives={'atk_up': 1})]}, {'name': 'Near', 'spd': 200, 'skills': [sk_(1)]}, {'name': 'Far', 'spd': 120, 'skills': [sk_(1)]}], 'enemies': [], 'turns': 2})]
check('one-ally buff: goes to the ally whose bar is filled', given_(3)[0] == {'to': 'Far', 'buffs': {'atk_up': 1}} and T.atb_skill_effects(us_[1].skill(2))['gives'] == {'atk_up': 1}, str(given_(3)))
class BU_:
    def __init__(s_, n_): s_.name = n_; s_.result = {'buffs': set()}; s_.spec = {}; s_.skills = []; s_.passives = []
def buffed_(own_):   # is the ATK buff counted on Far's hit after own_ more of its turns?
    mv_ = [dict(n=1, name='Filler', side='A', skill=2, given=dict(to='Far', buffs={'atk_up': 1}))] + [dict(n=2 + i_, name='Far', side='A', skill=1) for i_ in range(own_ + 1)]
    c_ = {'attackers': [{'unit': 'Far', 'skill': 1, '_n': 2 + own_}, {'unit': 'Near', 'skill': 1, '_n': 9}]}; mv_.append(dict(n=9, name='Near', side='A', skill=1))
    T.time_buffs([BU_('Filler'), BU_('Near'), BU_('Far')], [c_], lambda _: mv_); return [a_.get('_add') for a_ in c_['attackers']]
check('one-ally buff: counts on that ally only, and only while it lasts', (buffed_(0), buffed_(1)) == ([['atk_up'], None], [None, None]), str((buffed_(0), buffed_(1))))
# the same buff also comes from a teammate who buffs everyone but has not moved yet: the ally who already has it keeps it
two_ = [BU_('Filler'), BU_('Near'), BU_('Far'), BU_('Team')]; two_[1].result = {'buffs': {'atk_up'}}; two_[2].result = {'buffs': {'atk_up'}}
two_[3].skills = [dict(slot=3, eff=[['Increase ATK', 100, 3, True, False]])]
c_ = {'attackers': [{'unit': 'Far', 'skill': 1, '_n': 2}, {'unit': 'Near', 'skill': 1, '_n': 3}]}
T.time_buffs(two_, [c_], lambda _: [dict(n=1, name='Filler', side='A', skill=2, given=dict(to='Far', buffs={'atk_up': 1})), dict(n=2, name='Far', side='A', skill=1), dict(n=3, name='Near', side='A', skill=1), dict(n=4, name='Team', side='A', skill=3)])
check('one-ally buff: not lost when a team buffer moves later', [a_.get('_drop') for a_ in c_['attackers']] == [None, ['atk_up']], str(c_['attackers']))

# Teshar's Tempest: an attack on all enemies right after his own one (swcalc.cz: 3.7 x ATK after skills 1 and 2)
tu_, tp_ = crystal_first_(kills_=[('aimed at', [2], {}), ('S1', [1], {}), ('not aimed at', [3], {}), ('three turns', [1, 1, 1], {}), ('four turns', [1, 1, 1, 1], {})])
sk3_ = [[q_['skill'] for q_ in r_['parts']] for r_ in tp_]
check('Tempest: follows both attacks, alone on an enemy he does not aim at, again after its cooldown', sk3_ == [[2, 3], [1, 3], [3], [1, 3, 1, 1], [1, 3, 1, 1, 1, 3]], str(sk3_))
# the artifacts' additional damage (218: HP, 219: ATK, 220: DEF, 221: SPD) is the same on both hits, so it comes off first
g_ = tu_[0].result; ad_ = sum(ar_['L'].get(l_, 0) / 100 * g_['stats'][st_] for ar_ in g_['arts'] for l_, st_ in ((218, 'hp'), (219, 'atk'), (220, 'df'), (221, 'spd')))
x_ = tp_[1]['parts']; r_ = (x_[1]['noncrit'] - ad_) / (x_[0]['noncrit'] - ad_)
check('Tempest: 3.7 x ATK +30% against S1 4.2 x ATK +30%', abs(r_ - 3.7 / 4.2) < 0.01, f'{r_:.3f}')
wv_ = crystal_first_(kills_=[('not aimed at', [3], {"max_hp": 1})])[1][0]
check('Tempest: planning it alone is not read as the wrong skill', wv_['chance'] == 1.0 and not wv_.get('skill_note'), str((wv_['chance'], wv_.get('skill_note'))))

# a kill that works with one skill and not the other (Zan 2026-12-24, Agrius on the Steel Fortress boss): the skill's own Brand
# counts on the hits after the one that lands it, and the runes are picked again for the skill that fails
def agrius_(checks_, **k_):
    base_ = json.loads(json.dumps(next(c_ for c_ in D['unit_list'] if len(c_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in c_['runes'])))); Dx = json.loads(json.dumps(D))
    base_['unit_id'] += 5 * 10**6; base_['unit_master_id'] = 34112; base_['artifacts'] = []; ids_ = []
    for r_ in base_['runes']: r_['rune_id'] += 5 * 10**9; r_['occupied_id'] = base_['unit_id']; ids_.append(r_['rune_id'])
    Dx['unit_list'].append(base_); u_ = {"name": DATA['34112']['name'], "awaken": DATA['34112']['awaken'], "unit_id": base_['unit_id'], "goal": "damage", "skill": k_.pop('main', 1), **k_.pop('unit', {})}
    if k_.pop('fixed', True): u_['use_runes'] = ids_
    return T.optimise({"content": "dungeon", "pool": "all", "units": [u_], "kill_checks": checks_, **k_}, T.Account(Dx), DATA, log=lambda *a: None)
def boss_(sk_, hp_, **k_): return {"name": f"boss S{sk_}", "target": {"def": 500, "max_hp": hp_, "element": "Wind", "boss": True, "spd": 100, "res": 0, "def_break": False, **k_}, "attackers": [{"unit": DATA['34112']['name'], "skill": sk_}]}
kb_ = agrius_([boss_(2, 1e7), boss_(2, 1e7, res=100), boss_(2, 1e7, brand=True), boss_(1, 1e7)])[1].kill_results[0]
check('own Brand: filled in for a skill that rolls it on every hit, not on a hit that has none or when the plan sets it', [[(d_['effect'], d_['own']) for d_ in r_['debuffs']] for r_ in kb_] == [[('brand', True)], [('brand', True)], [], []], str([r_['debuffs'] for r_ in kb_]))
p_ = kb_[0]['debuffs'][0]; one_ = p_['rate'] / 100 * (1 - p_['resist']) * (1 - p_['glance_chance'])
check('own Brand: rolls on each of the 3 hits', abs(p_['chance'] - (1 - (1 - one_) ** 3)) < 0.02, f"{p_['chance']:.3f} vs {1 - (1 - one_) ** 3:.3f}")
check('own Brand: helps only the hits after it, so less than a Brand already on the target', kb_[1]['expected'] < kb_[0]['expected'] < kb_[2]['expected'], str([round(r_['expected']) for r_ in kb_[:3]]))
f1_, f2_ = [r_['low'] for r_ in agrius_([boss_(1, 1e7), boss_(2, 1e7)], fixed=False, main=2)[1].kill_results[0]]
got_ = agrius_([boss_(2, 0.97 * f2_)], fixed=False, main=2); off_ = agrius_([boss_(2, 0.97 * f2_)], fixed=False, main=2, weaker_skill=False)
w_ = getattr(got_[1], 'weaker_skill', None) or [{}]
check('weaker skill: the team is built again for the skill that fails', f1_ < 0.97 * f2_ and w_[0].get('alt') == 1 and any('Built for the weaker skill' in n_ for n_ in got_[3]), str((round(f1_), round(f2_), w_)))
check('weaker skill: the planned kill still works, and the other skill is never worse for it', got_[1].kill_results[0][0]['chance'] >= 0.99 and (w_[0].get('after') is None or not w_[0]['kept'] or w_[0]['chance'] >= w_[0]['chance_before'] - 0.005), str(w_))
check('weaker skill: can be turned off', getattr(off_[1], 'weaker_skill', None) is None)
spd_ = agrius_([boss_(1, 1e7)])[0][0].result['spd']   # full DEF ignore needs a lead of 200 over the boss
lead_ = [r_.get('def_ignored') for r_ in agrius_([boss_(1, 1e7, spd=spd_ - x_) for x_ in (200, 190)])[1].kill_results[0]]
check('DEF ignored by speed: warns when just short, silent when the lead is enough', lead_[0] is None and (lead_[1] or [{}])[0].get('more') == 10, str((spd_, lead_)))

# a damage boost has to count inside the hit loop: a golem under half HP takes 40% less, and a boosted hit gets it there sooner.
# So with the golem barrier a +50% boost adds clearly less than 50%, and without it exactly 50%.
def boosted_(hp_, b_, **t_): return agrius_([{"name": "golem", "target": {"def": 500, "max_hp": hp_, "element": "Wind", "spd": 100, "res": 100, "def_break": False, **t_}, "attackers": [{"unit": DATA['34112']['name'], "skill": 2}]}], unit={"damage_boost": b_})[1].kill_results[0][0]['expected']
ghp_ = boosted_(1e7, 0) * 1.4   # unboosted, half HP falls between the 2nd and the 3rd hit; boosted, the 2nd hit already crosses it
plain_, gol_ = [boosted_(ghp_, 50, **t_) / boosted_(ghp_, 0, **t_) for t_ in ({}, {"low_hp_reduction": [0.5, 40]})]
check('damage boost: +50% is +50% on a plain target, and less on a golem that its hits bring under half HP', abs(plain_ - 1.5) < 0.02 and gol_ < 1.45, f'{plain_:.3f} {gol_:.3f}')
check('passives with no published size are named in the report', all(any(s_.get('c2u') == i_ and s_.get('passive') for m_ in DATA.values() for s_ in m_['skills']) for i_ in T.NOT_COUNTED))

check('Spiritual Realm: the "Pure" guards, crystals and towers have no element, like in the other dungeons', all(e_['el'] is None for d_ in json.load(open(os.path.join(TOOLS, 'team-builder', 'pve.json'), encoding='utf-8'))['cairos'].values() for es_ in d_.values() for e_ in es_ if e_['n'].startswith('Pure ')))
# Spiritual Pact (CRIT Rate halved) belongs to the boss wave only: the saved enemies must not halve it earlier
pve_ = json.load(open(os.path.join(TOOLS, 'team-builder', 'pve.json'), encoding='utf-8'))['cairos']['Spiritual Realm']
half_ = {st_: {bool((e_.get('p') or {}).get('cr_halved')) == (e_['w'] == max(x_['w'] for x_ in es_)) for e_ in es_} for st_, es_ in pve_.items()}
check('Spiritual Realm: crit rate is halved on the boss wave and only there', half_ and all(v_ == {True} for v_ in half_.values()), str(half_))

# spare speed, usual gear and the wider search (Zan 2026-12-26). Hitter does the damage, Tank only has to stand there.
def pair_(need_, wrap_=None, usual_=None, **k_):
    """Two monsters in copies of finished gear; usual_ = the rune ids the tank's saved decks use."""
    full_ = [c_ for c_ in D['unit_list'] if len(c_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in c_['runes'])][:2]
    Dx = json.loads(json.dumps(D)); us_ = []
    for i_, (b_, m_) in enumerate(zip(full_, ('34112', '13911'))):
        c_ = json.loads(json.dumps(b_)); c_['unit_id'] += (7 + i_) * 10**6; c_['unit_master_id'] = int(m_); c_['artifacts'] = []
        for r_ in c_['runes']: r_['rune_id'] += (7 + i_) * 10**9; r_['occupied_id'] = c_['unit_id']
        Dx['unit_list'].append(c_); us_.append({"name": DATA[m_]['name'], "awaken": DATA[m_]['awaken'], "unit_id": c_['unit_id'], **({"goal": "damage", "skill": 1} if not i_ else {"goal": "tank"})})
    if k_.pop('fixed', False):
        for u_, c_ in zip(us_, Dx['unit_list'][-2:]): u_['use_runes'] = [r_['rune_id'] for r_ in c_['runes']]
    us_[1].update(k_.pop('tank', {}))
    log_ = []
    t_ = {"content": "dungeon", "pool": "all", "units": us_, "kill_checks": [{"name": "boss", "wave": 1, "target": {"def": 500, "max_hp": need_, "element": None, "boss": True, "spd": 60, "res": 0, "def_break": False}, "attackers": [{"unit": us_[0]['name'], "skill": 1}]}],
          "turn_sim": {"waves": [{"name": "Wave 1", "enemies": [{"name": "boss", "spd": 60}]}]}, **k_}
    return T.optimise(t_, T.Account(Dx), DATA, log=lambda *a_: log_.append(' '.join(map(str, a_)))) + (log_, [r_['rune_id'] for r_ in Dx['unit_list'][-1]['runes']])
gear_ = lambda res_: {r_['id'] for r_ in res_[0][1].result['runes']}
easy_ = pair_(1000); eas_ = {r_['unit']: r_ for r_ in easy_[1].speed_slack}
check('spare speed: every monster gets a number, also in the report', len(eas_) == 2 and all(r_['more'] or r_['now'] for r_ in eas_.values()) and any(n_.startswith('Spare speed') for n_ in easy_[3]), str(eas_))
fx_ = pair_(1e9, fixed=True, weaker_skill=False); fast_, slow_ = fx_[0]; fast_.result['spd'], slow_.result['spd'] = 154, 150   # a gap known by hand
sl_ = {r_['unit']: r_ for r_ in T.speed_slack(fx_[0], fx_[1], [({'name': 'Wave 1', 'enemies': [{'name': 'boss', 'spd': 60}]}, 2)])}
check('spare speed: counts up to the point where the next monster goes first', sl_[fast_.name]['spare'] in (3, 4) and sl_[fast_.name]['now'] == slow_.name and sl_[slow_.name]['more'], str(sl_))
check('spare speed: not claimed when the wave does not end', T.speed_slack(fx_[0], fx_[1], [({'name': 'Wave 1', 'enemies': []}, None)]) == [])
kept_ = pair_(1000); own_ = set(kept_[-1]); offg_ = pair_(1000, usual_gear=False); unit_off_ = pair_(1000, tank={'usual_gear': False})
check('usual gear: a tank keeps what it wears when the kill does not need a swap', gear_(kept_) == own_ and getattr(kept_[1], 'usual_gear', None) and any('Usual gear kept' in n_ for n_ in kept_[3]), str(getattr(kept_[1], 'usual_gear', None)))
check('usual gear: can be turned off for the team or for one monster', gear_(offg_) != own_ and gear_(unit_off_) != own_ and not getattr(offg_[1], 'usual_gear', None) and not getattr(unit_off_[1], 'usual_gear', None))
min_ = max(int(kept_[0][1].result['stats']['hp'][0] if hasattr(kept_[0][1].result['stats']['hp'], '__len__') else kept_[0][1].result['stats']['hp']) + 1, 1)
flo_ = pair_(1000, tank={'floors': {'hp': min_}})
check('usual gear: not used when it breaks a minimum', flo_[0][1].result is not None and gear_(flo_) != own_, str(min_))
hit_, mis_ = pair_(1000), pair_(1e9, weaker_skill=False); nor_ = pair_(1e9, weaker_skill=False, search='normal')
wide_ = lambda res_: [l_ for l_ in res_[4] if l_.startswith('Searching wider')]
check('search: wider only for the monsters of a kill that misses', not wide_(hit_) and len(wide_(mis_)) == 1 and mis_[1].widened['units'] == [mis_[0][0].name] and getattr(hit_[1], 'widened', None) is None, str((wide_(hit_), wide_(mis_))))
check('search: "normal" does one search', not wide_(nor_) and getattr(nor_[1], 'widened', None) is None)
check('search: the wider result is never worse', mis_[1].kill_results[0][0]['low'] >= 0.98 * nor_[1].kill_results[0][0]['low'], str([round(x_[1].kill_results[0][0]['low']) for x_ in (mis_, nor_)]))

# DEF break that misses (Zan 2026-12-26: additional damage on Liam decided the Necropolis runs where it missed or came last).
# Agrius hits after Galleon's break. Two artifacts: "crit" does a little more once the DEF is broken, "add" more when it is not.
def missed_(gain_, need_, crit_, **k_):
    base_ = [c_ for c_ in D['unit_list'] if len(c_['runes']) == 6 and all(r_['class'] == 6 and r_['upgrade_curr'] >= 12 for r_ in c_['runes'])][:2]
    Dx = json.loads(json.dumps(D)); us_ = []
    art_ = next(a_ for a_ in D['artifacts'] + [a_ for c_ in D['unit_list'] for a_ in c_['artifacts']] if a_['type'] == 1)
    for c_ in Dx['unit_list']: c_['artifacts'] = []
    Dx['artifacts'] = []
    for i_, (b_, m_) in enumerate(zip(base_, ('34112', '19411'))):
        c_ = json.loads(json.dumps(b_)); c_['unit_id'] += (7 + i_) * 10**6; c_['unit_master_id'] = int(m_); c_['artifacts'] = []
        for r_ in c_['runes']: r_['rune_id'] += (7 + i_) * 10**9; r_['occupied_id'] = c_['unit_id']
        Dx['unit_list'].append(c_); us_.append({"name": DATA[m_]['name'], "awaken": DATA[m_]['awaken'], "unit_id": c_['unit_id'], "use_runes": [r_['rune_id'] for r_ in c_['runes']], "relic": "none", **({"goal": "damage", "skill": 1} if not i_ else {"goal": "tank"})})
    del us_[0]["use_runes"]; Dx['unit_list'] = Dx['unit_list'][-2:]; Dx['runes'] = []
    for i_, (ty_, ln_) in enumerate(((1, [[400, 1, 0, 0, 0]]), (2, [[404, 1, 0, 0, 0]]), (1, [[222, crit_, 0, 0, 0]]), (1, [[219, gain_, 0, 0, 0]]), (1, [[400, 1, 0, 0, 0]]), (2, [[404, 1, 0, 0, 0]]))):
        Dx['artifacts'].append(dict(art_, rid=9000 + i_, occupied_id=0, type=ty_, slot=ty_, attribute=98 if ty_ == 1 else 0, unit_style=98 if ty_ == 2 else 0, pri_effect=[102 if ty_ == 1 else 100, 100, 15, 0, 0], sec_effects=ln_))
    t_ = {"content": "dungeon", "pool": "all", "units": us_, "usual_gear": False, "weaker_skill": False, "search": "normal",
          "kill_checks": [{"name": "boss", "target": {"def": 1500, "max_hp": need_, "element": None, "boss": True, "spd": 10, "res": 0}, "attackers": [{"unit": us_[0]['name'], "skill": 1}], "debuffs": [{"unit": us_[1]['name'], "skill": 3, "effect": "def_break"}]}], **k_}
    return T.optimise(t_, T.Account(Dx), DATA, log=lambda *a: None)
worn_ = lambda r_: r_[0][0].result['arts'][0]['id']
mi_, mo_, ml_ = missed_(26, 6500, 45), missed_(26, 6500, 45, break_miss=False), missed_(26, 6500, 140)
check('DEF break misses: takes the artifact that does more in those runs when the odds stay the same', (worn_(mi_), worn_(mo_)) == (9003, 9002) and abs(mi_[1].kill_results[0][0]['chance'] - mo_[1].kill_results[0][0]['chance']) < 0.002 and any(n_.startswith('Artifacts picked for the runs') for n_ in mi_[3]), str((worn_(mi_), worn_(mo_), getattr(mi_[1], 'break_miss', None))))
check('DEF break misses: not when a normal run would lose more than those runs gain', worn_(ml_) == 9002 and getattr(ml_[1], 'break_miss', None) is None)
check('DEF break misses: nothing to do when the kill works without the break', getattr(missed_(26, 1000, 45)[1], 'break_miss', None) is None)
bm_ = T.break_misses([{"name": "x", "attackers": [{"unit": "A", "skill": 1}, {"unit": "B", "skill": 1}], "debuffs": [{"unit": "C", "skill": 3, "effect": "def_break"}, {"unit": "C", "skill": 3, "effect": "brand"}]}, {"name": "y", "attackers": [{"unit": "A", "skill": 1}]}])
check('DEF break misses: judged without the break, and with it on the last hit only', [len(x_) for x_ in bm_] == [1, 1] and [d_['effect'] for d_ in bm_[0][0]['debuffs']] == ['brand'] and bm_[0][0]['target']['def_break'] is False and bm_[1][0]['debuffs'][0]['_hits'] == [1], str(bm_))

# Julie only gets a build when she goes first, and ends slower than the speed rules allow once her teammates are held still: the
# wider search has to be able to build her again at that speed
log_ = []
first_ = T.optimise({"content": "dungeon", "leader": "Bernard", "turn_order": ["Bernard", "Galleon", "Julie"], "usual_gear": False,
                     "units": [{"name": "Bernard", "awaken": 2, "goal": "speed"}, {"name": "Galleon", "goal": "bruiser", "floors": {"ACC": 35, "CR": 0}, "acc_skill": 3}, {"name": "Julie", "goal": "damage", "skill": 3}],
                     "turn_sim": {"enemies": [{"name": "Water Golem", "spd": 119}], "turns": 6},
                     "kill_checks": [{"name": "Wave 1 golem", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50, "low_hp_reduction": [0.5, 40]}, "attackers": [{"unit": "Julie", "skill": 3}], "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break"}]}]},
                    T.Account(D), DATA, log=lambda *a_: log_.append(' '.join(map(str, a_))))
after_ = log_[next((i_ for i_, l_ in enumerate(log_) if l_.startswith('Searching wider')), len(log_)):]
check('search: the wider search can build a monster that only worked when it went first', any('first' in l_ and 'trying again' in l_ for l_ in log_[:len(log_) - len(after_)]) and any(l_.startswith('Julie: damage') for l_ in after_) and not any('no build fits' in l_ for l_ in after_), str(log_))
check('search: its report still says why that monster was built first', any(n_.startswith('Build order: Julie') for n_ in first_[3]), str(first_[3])[:300])

# boss kills that name nobody are also played with random skill picks (Zan 2026-12-28: a boss must die when Liam uses S1 or S2 too)
rng_ = lambda sk_, n_=30, **k_: {m_['skill'] for m_ in T.atb_simulate({"tick": 0.07, "turns": n_, "rng": random.Random(1), "sure": {"Opener": 3}, "units": [dict(dict(name="A", spd=200, skills=sk_), **k_)], "enemies": []})}
s1_, s2_ = dict(slot=1), dict(slot=2)
check('random skills: any ready attack can be picked', rng_([s1_, s2_]) == {1, 2}, str(rng_([s1_, s2_])))
check('random skills: a planned "ai" skill, a sure wave opener and a skill without damage are not random',
      (rng_([s1_, s2_], ai=[2]), rng_([s1_, dict(slot=3)], name='Opener'), rng_([s1_, dict(slot=2, attack=False)])) == ({2}, {3}, {2}))
check('random skills: without rng the highest ready skill is used', {m_['skill'] for m_ in T.atb_simulate({"tick": 0.07, "turns": 9, "units": [dict(name="A", spd=200, skills=[s1_, s2_])], "enemies": []})} == {2})
def random_(hp_, **k_):
    return T.optimise({"content": "dungeon", "leader": "Bernard", "usual_gear": False, "turn_sim": {"enemies": [{"name": "Boss", "spd": 60}], "turns": 12},
        "units": [{"name": "Bernard", "awaken": 2, "goal": "speed"}, {"name": "Sabrina", "goal": "damage", "skill": 2}],
        "kill_checks": [{"name": "Wave 1 Boss", "wave": 1, "target": {"def": 800, "max_hp": hp_, "element": None, "boss": True}}], **k_}, T.Account(D), DATA, log=lambda *a: None)
rk_ = lambda r_: r_[1].kill_results[0][0]
easy_, off_ = random_(3000), random_(3000, random_skills=False)
check('random skills: a boss any skill kills is reported as sure, with no warning', rk_(easy_).get('random_skills', {}).get('chance') == 1 and 'text' not in rk_(easy_)['random_skills'], str(rk_(easy_))[:400])
check('random skills: "random_skills": false turns it off', 'random_skills' not in rk_(off_))
hard_ = rk_(random_(14000)); hr_ = hard_.get('random_skills') or {}
check('random skills: a boss that needs the strong skill is flagged with the pick that costs the most, and the planned chance stays', hard_['chance'] > 0.99 and hr_.get('on_time', 1) < 0.8 and hr_['chance'] > 0.99
      and (hr_['worst']['unit'], hr_['worst']['skill']) == ('Sabrina', 1) and 'Sabrina S1' in hr_['text'], str(hard_)[:600])

print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + '; '.join(FAILS)}")
sys.exit(1 if FAILS else 0)
