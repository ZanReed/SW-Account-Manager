#!/usr/bin/env python3
"""Regression tests for the rune builder (team_optimizer.py, sw_review.py and the HTML reports in sw_html.py).

    python tests/test_rune_builder.py                  quick tests (a few seconds, no export needed)
    python tests/test_rune_builder.py <export.json>    also runs the checks that need a SWEX export
    SW_REFERENCE_EXPORT=1 python tests/test_rune_builder.py <export.json>
                                                       also runs the pinned team regressions (about 10 minutes).
                                                       Their expected numbers belong to the maintainer's private
                                                       reference export, so they only pass on that file.

Every expected number is from a source outside the code: the damage doc's worked example, the efficiency
doc's worked examples, the speed cases checked in SWGT's Speed Tick Bracket Calculator, and Zan's skill-up rules.
"""
import gzip, itertools, json, os, sys
import numpy as np
HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools')
sys.path.insert(0, HERE)
import team_optimizer as T
import sw_review as R
PIN_JULIE, PIN_GALLEON = 35732.0, 1916.0   # re-pinned 2026-12-10: guild content bonus (+5% ATK, +20% HP/DEF) and whole-% buffs (was 35304, 1682)

DATA = json.load(gzip.open(os.path.join(HERE, 'team-data.json.gz'), 'rt', encoding='utf-8'))
FAILS = []
def check(name, got, want, tol=0):
    ok = abs(got - want) <= tol if isinstance(want, (int, float)) and not isinstance(want, bool) else got == want
    print(f"{'ok  ' if ok else 'FAIL'} {name}: got {got}, expected {want}" + (f' (+/-{tol})' if tol else ''))
    if not ok: FAILS.append(name)

def mon(name, awaken=1, element=None):
    return next(m for m in DATA.values() if m['name'] == name and m['awaken'] == awaken and (not element or m['element'] == element))

def ctx(lead=None, tower=0.0, buildings=None, **target):
    c = T.Ctx.__new__(T.Ctx)
    c.content, c.tick, c.tower, c.lead, c.margin = 'siege', 0.07, tower, lead, 5
    c.b = {**{k: 0 for k in T.MAX_BUILDINGS}, **(buildings or {})}
    c.target = dict(dict(defense=1000, element=None, def_break=False, hp=1.0, max_hp=1e12, brand=False, buffed=False), **target)
    return c

def unit(m, **spec):
    u = T.Unit.__new__(T.Unit)
    u.spec, u.m, u.name, u.goal = dict(spec), m, m['name'], spec.get('goal', 'damage')
    u.skills = [s for s in m['skills'] if not s.get('passive')]
    u.dmg_skills = [s for s in u.skills if s['mult']]
    return u

def line(sets=(), **stats):
    """One stat line: V (1 x 11 rune totals), set counts and Intangible count."""
    V = np.zeros((1, 11))
    for k, v in stats.items(): V[0, getattr(T, k)] = v
    counts = {st: np.array([sum(1 for x in sets if x == st)]) for st in T.SETS}
    return V, counts, counts[T.INTANG]

# ------------------------------------------------------------------ bombs and continuous damage (Zan 2027-01-02)
# "Bombs scale off flat attack, no critical hits, and ignore defense and elemental matchup." "Dots: 5% of max HP. Shields mitigate the
# damage. Sath doubles the damage. Groa spreads the damage."
def built_(name, awaken=1, element=None, arts=None, **st):
    u = unit(mon(name, awaken, element), goal='damage'); u.passives = [s for s in u.m['skills'] if s.get('passive')]; u.follow = None; u.copies = 1
    st = dict(dict(atk=3000., df=800., hp=25000., spd=200., cr=100., cd=150., res=15., acc=85.), **st)
    u.result = dict(runes=[1], arts=arts or [], ts={}, buffs=set(), relic=None, stats={k: np.array([float(v)]) for k, v in st.items()}); return u
def kc_(us, hits, target=None, **check):
    c = ctx(element='Fire'); c.content = check.pop('content', 'dungeon')
    tg = dict({"def": 1500, "max_hp": 100000, "element": "Water", "res": 0}, **(target or {}))
    return T.kill_checks(us, c, [dict({"name": "x", "target": tg, "attackers": [dict(zip(("unit", "skill", "enemy_turns"), h)) for h in hits]}, **check)], 20000)[0][0]
_tau = built_('Taurus')
_bd = 3000 * 4.2 * 1.3   # Time Bomb 4.2 x ATK, skill-ups +30%
def bval(u, el=None, L=None, buffs=(), **kw): return float(T.make_fn(u, ctx(element=el, defense=kw.pop('d', 1000)), L or {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(buffs), 0, 10_000).damage(dict(u.result['stats'], **kw), [u.skill(2)])[0])
check('bomb: ATK x multiplier x skill-ups', bval(_tau), _bd, 0.5)
check('bomb: DEF, element, crit change nothing', [round(x) for x in (bval(_tau, d=3000), bval(_tau, el='Fire'), bval(_tau, el='Water'), bval(_tau, cr=np.array([0.]), cd=np.array([300.])))], [round(_bd)] * 4)
check('bomb: Bomb DMG +12 and element lines (only the bomb line counts)', bval(_tau, el='Water', L={210: 12, 301: 20, 219: 4}), _bd * 1.12, 0.5)
check('bomb: an ATK buff on the planter counts', bval(_tau, buffs=['atk_up']), _bd * 1.5, 0.5)
check('bomber: CRIT Rate and CRIT DMG are worth nothing', (_tau.needs_cr([_tau.skill(2)]), _tau.uses_cd([_tau.skill(2)]), T.strongest_skill(_tau.dmg_skills)['slot']), (False, False, 2))
r_ = kc_([_tau], [("Taurus", 2)], {"max_hp": 15000})
check('bomb: does nothing before the enemy takes 2 turns', (r_['chance'], r_['expected'], r_['bombs'][0]['off']), (0.0, 0.0, False))
check('bomb: one enemy turn is not enough', kc_([_tau], [("Taurus", 2, 1)], {"max_hp": 15000})['chance'], 0.0)
check('bomb: goes off on the 2nd enemy turn, as often as it lands (85%)', kc_([_tau], [("Taurus", 2, 2)], {"max_hp": 15000})['chance'], 0.85, 0.01)
_sea = built_('Seara')
r_ = kc_([_tau, _sea], [("Taurus", 2), ("Seara", 3)], {"def": 1e9, "max_hp": 15000})
check('Seara S3 sets the bomb off at once', (abs(r_['chance'] - 0.85) < 0.01, r_['bombs'][0]['after_turns'], r_['target_turns']), (True, 0, 0))
a_, b_ = (kc_([_tau], [("Taurus", 2), ("Taurus", 1, n_)], {"shield_pct": 50})['expected'] for n_ in (0, 2))
check('bomb: a shield soaks it (up after the first hit)', round(a_) == round(b_) > 0, True)
_kob = built_('Malaka')
r_ = kc_([_kob], [("Malaka", 1, 2)]); check('Firecracker: its bomb is reported as not counted without "bomb_mult"', (r_['bombs'][0]['known'], any('not in the monster data' in x for x in T.dot_bomb_text(r_))), (False, True))
_joh = built_('John'); _joh.skills = [s for s in T.with_bomb_sizes(_joh.m['skills']) if not s.get('passive')]
r_ = kc_([_joh], [("John", 3, 2)], {"max_hp": 1e6})
check('John S3: two bombs of 4.5 x ATK (+20% skill-ups), off after 1 and 2 turns', [(round(b_['damage']), b_['after_turns']) for b_ in r_['bombs']], [(16200, 1), (16200, 2)])
check('bomb sizes: the player\'s own number wins over the built-in one', [s['bomb_mult'] for s in T.with_bomb_sizes(_joh.m['skills'], {3: 6.0}) if s.get('bomb_mult')], [6.0])
# continuous damage
_hem = built_('Hemos', 2)    # Plague: 2 effects for 2 turns on everyone
dot = lambda us, hits, tg=None, **k: kc_(us, hits, dict({"res": 0}, **(tg or {})), **k)
r_ = dot([_hem], [("Hemos", 2, 1)])
check('dots: 2 effects on one enemy turn = 10% of max HP, landing 85%', r_['dots']['expected'], 8500, 150)
check('dots: 2 turns of effects tick twice, not three times', dot([_hem], [("Hemos", 2, 3)])['dots']['expected'], 17000, 250)
check('dots: no enemy turn, no damage, and the report says so', (dot([_hem], [("Hemos", 2)])['expected'], any('takes no turn' in x for x in T.dot_bomb_text(dot([_hem], [("Hemos", 2)])))), (0.0, True))
_sath = built_('Sath', 2)
check('dots: Sath doubles them', dot([_hem, _sath], [("Hemos", 2, 1)])['dots']['expected'], 17000, 300)
check('dots: DEF, Brand and damage reduction change nothing', dot([_hem], [("Hemos", 2, 1)], {"def": 9000, "brand": True, "dmg_reduction": 50})['dots']['expected'], 8500, 150)
_groa = built_('Groa')
a_, b_ = (dot([_hem, _groa], [("Hemos", 2, 1)], {"count": 3, "boss": x, "dot_immune": False})['dots'] for x in (False, True))
check('dots: Groa adds half of each other enemy (3 in the wave: 2 x half), not in a boss battle', (abs(a_['spread'] - 8500) < 200, b_['spread']), (True, 0.0))
check('dots: never more than 10 effects', max(dot([_hem], [("Hemos", 2)] * 7 + [("Hemos", 2, 1)])['dots']['effects']) <= 10, True)
check('dots: an immune target takes none', 'dots' in dot([_hem], [("Hemos", 2, 1)], {"dot_immune": True}), False)
check('dots: a resistant target takes fewer (100 RES, 50 ACC: half land)', dot([built_('Hemos', 2, acc=50)], [("Hemos", 2, 1)], {"res": 100})['dots']['expected'], 5000, 150)
# Zan's answers, 2027-01-02: Brand raises bombs, blowing up pays every turn left, Abyss and ToA bosses are immune
r_ = [kc_([_tau], [("Taurus", 2, 2)], {"max_hp": 1e6, "brand": b_})['bombs'][0]['damage'] for b_ in (False, True)]
check('bomb: Brand raises it by 25%', r_[1] / r_[0], 1.25, 0.01)
_tat = built_('Tatu', 2)
a_, b_ = (dot(us_, [("Hemos", 2), ("Tatu", 3)], {"max_hp": 1e7, "count": 1})['dots']['burst'] for us_ in ([_hem, _tat], [_hem, _tat, _sath]))
check('dots: blowing them up pays all turns left (2 effects x 2 turns x 5%, landing 85%), twice that with Sath', (round(a_ / 1e7, 2), round(b_ / a_, 1)), (0.17, 2.0))
for ct_, tg_, want_ in (('dungeon', {"boss": True}, True), ('toa', {"boss": True}, True), ('dungeon', {}, False), ('dungeon', {"boss": True, "dot_immune": False}, False), ('pve', {"boss": True}, False)):
    r_ = dot([_hem], [("Hemos", 2, 1)], tg_, content=ct_)
    check(f'dots: {ct_} {tg_}: immune = {want_}', (bool(r_.get('dots_blocked')), 'dots' in r_), (want_, not want_))
# the target's turns are read from the simulated order, between the planned hits only
c_ = {"name": "Wave 1 Golem", "target": {}, "attackers": [{"unit": "Hemos", "skill": 2}, {"unit": "Taurus", "skill": 3}]}
T.time_enemy_turns(c_, [dict(n=i + 1, side=s, name=n, skill=k) for i, (s, n, k) in enumerate([('A', 'Hemos', 2), ('E', 'Golem', None), ('E', 'Other', None), ('A', 'Taurus', 3), ('E', 'Golem', None)])])
check('enemy turns between planned hits come from the turn order', [a.get('_enemy_turns') for a in c_['attackers']], [1, None])

# ------------------------------------------------------------------ 1. speed rounding (SWGT-checked cases)
GALLEON_LEAD = dict(attr='Attack Speed', amount=24, area='Guild', element=None)
def combat_spd(m, rune_spd, swift):
    fn = T.make_fn(unit(m, goal='speed'), ctx(lead=GALLEON_LEAD, tower=0.15), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
    return int(fn.stats(*line(sets=[3] * 4 if swift else [], SPD=rune_spd))[0]['spd'][0])
julie, bern2 = mon('Julie'), mon('Bernard', 2)
check('Julie 103 base, +109 runes, Swift, 24% lead, 15% totem (SWGT: 278)', combat_spd(julie, 109, True), 278)
check('Julie +112 runes, Swift: 103 + 112 + ceil(65.92), one round-up (not 282)', combat_spd(julie, 112, True), 281)
check('Julie +112 runes, no Swift: 103 + 112 + ceil(40.17)', combat_spd(julie, 112, False), 256)
check('2A Bernard 111 base, +205 runes, Swift (in-game +233)', combat_spd(bern2, 205, True), 388)

# ------------------------------------------------------------------ 2. turn order behind a 388 Bernard (SWGT-checked)
s3 = next(s for s in bern2['skills'] if s['slot'] == 3)
boost, spdbuff = T.boost_of(s3)
check('2A Bernard S3 boost at max skills: 30% x 1.15', boost, 34.5, 1e-9)
check('2A Bernard S3 gives a speed buff', spdbuff, True)
check('1A Bernard S3 boost (no attack bar skill-ups)', T.boost_of(next(s for s in mon('Bernard')['skills'] if s['slot'] == 3))[0], 30.0, 1e-9)
check('second follower behind a 388 Bernard needs 279 combat SPD (278 is cut in by 0.02%)', T.min_speed_at(388, 1, 0.07, boost, spdbuff), 279)
seq = T.simulate(388, [('Galleon', 286), ('Julie', 278)], 388, 0.07, boost, spdbuff, {})
check('278 Julie: an enemy as fast as Bernard moves before her', seq[:4], ['B', 'Galleon', 'E', 'Julie'])
seq = T.simulate(388, [('Galleon', 286), ('Julie', 279)], 388, 0.07, boost, spdbuff, {})
check('279 Julie: order holds', seq[:3], ['B', 'Galleon', 'Julie'])
check('first follower behind a 388 Bernard', T.min_speed_at(388, 0, 0.07, boost, spdbuff), 274)

# ------------------------------------------------------------------ 3. skill-up maths (Zan's rules)
sk = lambda m, n: next(s for s in m['skills'] if s['slot'] == n)
# Team passives and conditional DEF ignore (2026-12-10)
check('SPD buff with Miriam passive: 30 + floor(30 x 35%) = 40%', T.buff_mult(30, 0, 35), 1.40, 1e-9)
check('ATK buff, 8% artifact line + Miriam: floor(54) + floor(17.5) = 71%', T.buff_mult(50, 8, 35), 1.71, 1e-9)
check('Miriam listed as a team passive', T.TEAM_PASSIVES['Miriam']['buff_effect'], {'atk': 35, 'def': 35, 'spd': 35})
check('Liam S3 DEF ignore scales with lost HP', T.IGNORE_DEF_RULES['Unlimited Power'][0], 'lost_hp')
check('Agrius passive DEF ignore grows with the speed lead over a boss, full at 200', T.IGNORE_DEF_RULES['Spear of Penetration (Passive)'], ('boss_spd', 200))
# Sonia-proof builds (2026-12-21): Guard Crush ignores DEF when target DEF <= 60% of Sonia's ATK
check('Sonia S2 Guard Crush is a 60% DEF-ratio ignore (was scored as always)', T.IGNORE_DEF_RULES['Guard Crush'], ('def_ratio', 0.6))
check('Sonia-proof default: enemy Sonia 3,000 combat ATK -> 1,801 combat DEF', T.sonia_proof_def(ctx(), True), 1801)
_cr = ctx(); _cr.content_bonus = {}
# RTA, enemy Sonia +2,000 on screen, max towers (20% ATK + 21% Wind ATK): 867 x 1.41 + 2,000 = 3,222.47 ATK.
# Mark Nachazel's calculator (non-guild) asks for ceil(DEF / 0.6) total ATK, so 1,934 DEF needs 3,224 > 3,222.47: proof; 1,933 needs 3,222: not.
check('Sonia-proof from her screen +ATK (RTA): 1,934 DEF', T.sonia_proof_def(_cr, {'atk_plus': 2000}), 1934)
check('Sonia side: ignore DEF up to 1,800 needs 3,000 combat ATK', T.ignore_def_atk(1800), 3000)
_crt = ctx(); _crt.content = 'rta'
_sp = T.make_fn(unit(julie, goal='tank', sonia_proof=3000), _crt, {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Sonia-proof floor rejects 1,800 combat DEF', bool(_sp(*line(DEF=1800 - julie['def_']), None)[1][0]), False)
check('Sonia-proof floor accepts 1,801 combat DEF', bool(_sp(*line(DEF=1801 - julie['def_']), None)[1][0]), True)
_sps = T.make_fn(unit(julie, goal='tank', sonia_proof=3000), ctx(), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Sonia-proof is RTA only: siege ignores it (1,800 DEF accepted)', bool(_sps(*line(DEF=1800 - julie['def_']), None)[1][0]), True)
_son = mon('Sonia')
def _gc(atk_total, tdef):
    f = T.make_fn(unit(_son, goal='damage', skill=2), ctx(defense=tdef), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
    s_ = f.stats(*line(ATK=atk_total - _son['atk']))[0]
    return float(f.damage(s_, f.skills, 'noncrit')[0]) / (3.5 * atk_total * (1 + T.skill_ups(sk(_son, 2))[0]))
check('Guard Crush at 1,700 ATK vs 1,020 DEF ignores DEF (1000/1140)', _gc(1700, 1020), 1000 / 1140, 1e-6)
check('Guard Crush at 1,700 ATK vs 1,021 DEF does not', _gc(1700, 1021), 1000 / (1140 + 3.5 * 1021), 1e-6)
check('Julie S3 damage skill-ups add: 5 + 10', T.skill_ups(sk(julie, 3))[0], 0.15, 1e-9)
check('Julie S1 damage skill-ups add: 5 + 5 + 5 + 15', T.skill_ups(sk(julie, 1))[0], 0.30, 1e-9)
check('Galleon S3 effect rate skill-ups add: 75 + 10 + 15 = 100', 75 + T.skill_ups(sk(mon('Galleon'), 3))[1], 100, 1e-9)
check('heal skill-ups multiply: 50% x (1 + 0.05 + 0.10) = 57.5%', 50 * (1 + T.skill_ups(dict(ups=['Recovery +5%', 'Recovery +10%']))[2]), 57.5, 1e-9)
check('shield skill-ups multiply the same way', T.skill_ups(dict(ups=['Shield +10%', 'Shield +10%\r']))[2], 0.20, 1e-9)

# ------------------------------------------------------------------ 2b. RTA rules (Zan 2026-12-16)
def rta_fn(m, lead=None, **spec):
    c = ctx(lead=lead, tower=0.15); c.content = 'rta'
    return T.make_fn(unit(m, **spec), c, {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
_f = rta_fn(julie, lead=GALLEON_LEAD, goal='speed')
_st = _f.stats(*line(sets=[3] * 4, SPD=109))[0]
check('RTA no-lead combat SPD: Julie +109 Swift, 15% tower, no lead = 103 + 109 + ceil(41.2)', int(_st['spd0'][0]), 254)
check('RTA with-lead combat SPD unchanged (SWGT 278)', int(_st['spd'][0]), 278)
check('RTA DEF weight = 25% + 45% x 0.3 + 30% x 0', T.RTA_DEF_WEIGHT, 0.385, 1e-9)
check('RTA: non-DEF-scaling unit counts DEF at 38.5%', rta_fn(julie, goal='tank').def_w, 0.385, 1e-9)
_dscaler = next(m for m in DATA.values() if m['awaken'] == 1 and any('{DEF}' in (s_.get('mult') or '') for s_ in m['skills'] if not s_.get('passive')))
check(f"RTA: DEF-scaling unit ({_dscaler['name']}) keeps full DEF", rta_fn(_dscaler, goal='tank').def_w, 1.0)
check('RTA: unit "def_weight" overrides', rta_fn(julie, goal='tank', def_weight=0.6).def_w, 0.6)
check('siege: DEF at full weight', T.make_fn(unit(julie, goal='tank'), ctx(tower=0.15), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000).def_w, 1.0)
_ft = rta_fn(julie, goal='tank'); _V = line(HPP=30, DEFP=30)
_s2 = _ft.stats(*_V)[0]
check('RTA tank score = HP x (1140 + 3.5 x DEF x 0.385) / 1000', float(_ft(*_V, None)[0][0]), float(_s2['hp'][0] * (1140 + 3.5 * _s2['df'][0] * 0.385) / 1000), 1e-6)
_f2 = T.make_fn(unit(julie, goal='speed'), ctx(lead=GALLEON_LEAD, tower=0.15), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000, spd0_lo=255)
check('no-lead SPD floor rejects a 254 no-lead build', bool(_f2(*line(sets=[3] * 4, SPD=109), None)[1][0]), False)
check('no-lead SPD floor accepts it at +110 (no-lead 255)', bool(_f2(*line(sets=[3] * 4, SPD=110), None)[1][0]), True)

# ------------------------------------------------------------------ 3b. tanks: the element they face, additional damage, damage first (Zan 2027-01-02)
def tank_score(m, L, V=None, aim=None, main=None, **spec):
    u_ = unit(m, **{'goal': 'tank', **spec}); u_.aim = aim
    return float(T.make_fn(u_, ctx(), L, dict({'HP': 0, 'ATK': 0, 'DEF': 0}, **(main or {})), {}, set(), 0, 10_000)(*(V or line(HPP=100, DEFP=60, SPD=100)), None)[0][0])
juno, tarn = mon('Juno'), mon('Tarnisha')
gain = lambda m, a, b, **k: tank_score(m, a, **k) / tank_score(m, b, **k)
check('vs Fire: 20% less from Fire counts in full', gain(tarn, {305: 20}, {}, vs_element='Fire'), 1 / 0.8, 1e-9)
check('vs Fire: a Wind line counts for nothing', gain(tarn, {307: 20}, {}, vs_element='Fire'), 1.0, 1e-9)
dmg_ = lambda L_, **k: tank_score(mon('Julie'), L_, goal='damage', **k)
FIRE_ = {T.ELEM_DMG_LINE['Fire']: 20}
on_, off_, none_, half_ = (dmg_(FIRE_, **k) / dmg_({}, **k) for k in ({'attack_element': 'Fire'}, {'attack_element': 'Water'}, {}, {'attack_element': 'Fire', 'attack_weight': 50}))
check('built to kill Fire: damage on Fire counts, and for nothing against Water or with no element', (on_ > 1.1, off_, none_), (True, 1.0, 1.0))
check('built to kill at half weight: the line counts for half', half_ - 1, (on_ - 1) / 2, 1e-6)
check('built to kill and built to face are separate', gain(tarn, {305: 20}, {}, vs_element='Fire', attack_element='Wind'), 1 / 0.8, 1e-9)
check('no element named: one element line counts as a fifth', gain(tarn, {305: 20}, {}), 1 / 0.96, 1e-9)
twin = lambda h: dict(juno, skills=[dict(juno['skills'][0], hits=h, mult=f'{3.9 / h}*{{ATK}}')])   # the same total damage in h hits
check('additional damage is worth more on three hits than on one', gain(twin(3), {221: 40}, {}, artifact_damage=True) > gain(twin(1), {221: 40}, {}, artifact_damage=True) > 1, True)
check('an additional-damage tank is not pushed into CR runes', tank_score(juno, {221: 40}, V=line(CR=50, CD=50, ATKP=50), artifact_damage=True), tank_score(juno, {221: 40}, V=line(), artifact_damage=True), 1e-6)
check('a plain tank ignores additional damage, damage first does not', (gain(tarn, {221: 40}, {}) == 1, gain(tarn, {221: 40}, {}, damage_first=True) > 1), (True, True))
check('damage first takes damage over a little bulk, a plain tank the bulk', [tank_score(tarn, {221: 40}, **k) > tank_score(tarn, {214: 12}, **k) for k in ({}, dict(damage_first=True))], [False, True])
check('accuracy aim: a line on a debuff skill helps until the resist minimum', (gain(tarn, {408: 10}, {}, aim='accuracy', acc_skill=2) > 1, gain(tarn, {408: 10}, {}, aim='accuracy', acc_skill=2, V=line(ACC=60))), (True, 1.0))
check('accuracy aim: a line for a skill that is not the chosen one does nothing', gain(tarn, {407: 10}, {}, aim='accuracy', acc_skill=2), 1.0, 1e-9)
check('accuracy aim: with no skill chosen, every debuff skill counts', T.acc_aim_slots(unit(tarn)), [1, 2, 3])

# ------------------------------------------------------------------ 4. damage doc worked example (Abigail S3: 26,311 crit / 10,426 non-crit)
abi = dict(name='Abigail (doc example)', element='Water', archetype='Attack', awaken=1, hp=9225, atk=736, def_=626, spd=103, cr=15, cd=50,
           res=15, acc=0, leader=None, skills=[dict(slot=3, name='S3', passive=False, aoe=False, hits=1, mult='3.5*{ATK}',
                                                     ups=['Damage +10%', 'Damage +20%'], cd=5, eff=[])])
def abi_fn(**target):
    c = ctx(defense=700, def_break=True, element='Fire', brand=True, **target)
    return T.make_fn(unit(abi, goal='damage', skill=3), c, {402: 20, 300: 15, 221: 40}, {'HP': 0, 'ATK': 100, 'DEF': 0}, {19: 1}, {'atk_up'}, 0, 10_000)
fn = abi_fn()
V, counts, nint = line(sets=[8] * 4, ATKP=83, ATK=210, CD=130, CR=70, SPD=97)
st, _ = fn.stats(V, counts, nint)
check('Abigail total ATK: 736 x 2.26 + 310', float(st['atk'][0]), 1973.36, 0.01)
check('Abigail S3 crit vs Fire, DEF break, Brand (doc: 26,311)', float(fn.damage(st, fn.skills, 'crit')[0]), 26311.9, 1.0)
check('Abigail S3 non-crit (doc: 10,426)', float(fn.damage(st, fn.skills, 'noncrit')[0]), 10425.7, 1.0)
check('85% CR + 15% element advantage: expected hit = crit hit', float(fn.damage(st, fn.skills)[0]), 26311.9, 1.0)
# disadvantage: 50% glancing at 0.7 x (1 + s), crit chance CR - 15 on the rest
abi_wind = dict(abi, element='Fire'); c = ctx(defense=700, def_break=True, element='Water')
fnw = T.make_fn(unit(abi_wind, goal='damage', skill=3), c, {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
stw, _ = fnw.stats(*line(ATKP=100, CD=50, CR=50))
raw = 3.5 * 736 * 2 * (1000 / (1140 + 3.5 * 210))
check('element disadvantage: 0.5 x 0.7 x 1.3 + 0.5 x (0.5 x 2.3 + 0.5 x 1.3)', float(fnw.damage(stw, fnw.skills)[0]), raw * (0.5 * 0.7 * 1.3 + 0.5 * (0.5 * 2.3 + 0.5 * 1.3)), 0.01)
# ignore DEF and fixed damage
lush = mon('Lushen'); fl = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
stl, _ = fl.stats(*line(ATKP=100)); atk = 900 * 2
check('Lushen S3 ignores DEF: 3 hits x 0.68 ATK x 1.3 x 1000/1140 (non-crit)', float(fl.damage(stl, fl.skills, 'noncrit')[0]), 3 * 0.68 * atk * 1.3 * 1000 / 1140, 0.01)
# golem passives (Zan 2026-12-11): Water Golem -40% damage taken below 50% HP, read between hits; Dark Golem reflect 15% = 15% less taken
h1 = 0.68 * atk * 1.3 * 1000 / 1140
fg = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, max_hp=5000, low_hp_reduction=[0.5, 40]), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Water Golem barrier kicks in between hits: hit 3 lands under 50% HP (2 x h + 0.6 x h)', float(fg.damage(stl, fg.skills, 'noncrit')[0]), 2.6 * h1, 0.01)
fr = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, reflect=15), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Dark Golem reflect 15%: target takes 85%', float(fr.damage(stl, fr.skills, 'noncrit')[0]), 3 * h1 * 0.85, 0.01)
fd = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, dmg_reduction=50, max_hp=5000, low_hp_reduction=[0.5, 40]), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('damage reductions add and cap at 70%: 0.5h + 0.5h (still above 50%) ... third hit 0.3h', float(fd.damage(stl, fd.skills, 'noncrit')[0]), 0.5 * h1 * 2 + 0.3 * h1 if (1 - 0.5 * h1 / 5000 * 2) < 0.5 else 0.5 * h1 * 3, 0.01)
# Brand adds to the target's reductions (Zan 2026-12-23, Mozes): 1 + 0.25 - 0.40 = 0.85 under a 40% reduction, not 1.25 x 0.6
fbr = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, dmg_reduction=40, brand=True), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Brand + 40% reduction add together: 3 x h x 0.85', float(fbr.damage(stl, fbr.skills, 'noncrit')[0]), 3 * h1 * 0.85, 0.01)
famp = T.make_fn(unit(lush, goal='damage', skill=3, damage_amp=30), ctx(defense=1000, brand=True), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Mirinae (damage_amp 30) adds to Brand: x1.55', float(famp.damage(stl, famp.skills, 'noncrit')[0]), 3 * h1 * 1.55, 0.01)
# Dr. Matteo (damage_mult 20): x1.2 on skill damage, not on artifact additional damage; hit='ad' returns that part alone
fmt_ = T.make_fn(unit(lush, goal='damage', skill=3, damage_mult=20), ctx(defense=1000), {219: 10}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Dr. Matteo x1.2 leaves additional damage alone', float(fmt_.damage(stl, fmt_.skills, 'noncrit')[0]), 3 * (h1 * 1.2 + 0.1 * atk), 0.01)
check("hit='ad' = the additional damage part only", float(fmt_.damage(stl, fmt_.skills, 'ad')[0]), 3 * 0.1 * atk, 0.01)
# boss passives (Zan 2026-12-11): Necropolis Soul Barrier, Steel Fortress Steel Will, Spiritual Realm Spiritual Pact
fb = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, barrier_hits=2), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Soul Barrier with 2 hits left: only Lushen S3 hit 3 counts', float(fb.damage(stl, fb.skills, 'noncrit')[0]), h1, 0.01)
fs = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, steel_will_buffs=2), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('Steel Will with 2 buffs: damage x 0.6', float(fs.damage(stl, fs.skills, 'noncrit')[0]), 3 * h1 * 0.6, 0.01)
fsp = T.make_fn(unit(abi, goal='damage', skill=3), ctx(defense=700, def_break=True, element='Fire', cr_halved=True), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
st100, _ = fsp.stats(*line(ATKP=100, CD=50, CR=85))   # 15 base + 85 = 100 CR
hc, hn = float(fsp.damage(st100, fsp.skills, 'crit')[0]), float(fsp.damage(st100, fsp.skills, 'noncrit')[0])
check('Spiritual Pact: 100 CR -> 50 + 15 element = 65% crit', float(fsp.damage(st100, fsp.skills)[0]), 0.65 * hc + 0.35 * hn, 0.01)
fc = T.make_fn(unit(lush, goal='damage', skill=3), ctx(defense=1000, max_hp=10000, max_hit_pct=10), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
check('per-hit cap 10% of 10,000 HP', float(fc.damage(stl, fc.skills, 'noncrit')[0]), 3 * min(h1, 1000), 0.01)
fixed = dict(abi, skills=[dict(slot=2, name='fixed', passive=False, aoe=False, hits=1, mult='0.2*{MAX HP} (Fixed)', ups=[], cd=3, eff=[])])
ff = T.make_fn(unit(fixed, goal='damage', skill=2), ctx(defense=3000), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
stf, _ = ff.stats(*line(HPP=100, CD=200, CR=100))
check('fixed damage skips DEF and crit: 0.2 x 18,450 HP', float(ff.damage(stf, ff.skills)[0]), 0.2 * 9225 * 2, 0.01)
for m in DATA.values():
    for s_ in m['skills']:
        if s_['mult']: T.eval_mult(s_['mult'], np.array([3000.]), np.array([1000.]), np.array([30000.]), np.array([200.]))
check('distinct skill formulas that cannot be read (3 boss-only formulas and the SWARFARM typo "ATK5" on Pierrette/Clara S3)', len(T.FORMULA_ERRORS), 4)
T.FORMULA_ERRORS.clear()

# ------------------------------------------------------------------ 5. sets and Intangible
arr = lambda **k: {st: np.array([k.get(T.SETS[st], 0)]) for st in T.SETS}
four, free = T.set_flags(arr(Violent=3), np.array([1]), [3, 5, 8, 10, 11, 13])
check('3 Violent + 1 Intangible completes Violent', (bool(four[13][0]), int(free[0])), (True, 0))
two = T.two_set_counts(arr(Blade=1, Fight=1, Energy=1), np.array([1]), [4, 19, 1, 2])
check('one spare Intangible completes only one 2-set (Blade, Fight, Energy each one short)', (int(two[4][0]), int(two[19][0]), int(two[1][0])), (1, 0, 0))
two = T.two_set_counts(arr(Blade=3, Fight=1), np.array([1]), [4, 19, 1, 2])
check('3 Blade + 1 Fight + 1 Intangible = 2 Blade sets, no Fight', (int(two[4][0]), int(two[19][0])), (2, 0))

# ------------------------------------------------------------------ 6. search vs brute force (small random boxes)
def random_box(rng, per_slot=6):
    box = []; i = 0
    for slot in range(1, 7):
        for _ in range(per_slot):
            v = np.zeros(11)
            for d in rng.choice(11, 4, replace=False): v[d] = rng.integers(4, 25) * (60 if d == T.HP else 3 if d in (T.ATK, T.DEF) else 1)
            i += 1
            box.append(dict(id=i, slot=slot, set=int(rng.choice([13, 5, 8, 4, 19, 1, 3, 15, 25])), v=v, main=0, owner=0, raw={}))
    return box
worst = 1.0
for seed in range(6):
    rng = np.random.default_rng(seed)
    box = random_box(rng)
    goal = ['damage', 'bruiser', 'speed'][seed % 3]
    u = unit(abi, goal=goal, skill=3)
    f = T.make_fn(u, ctx(), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000)
    tr = T.tracked_sets(u.spec, goal)
    sc, rs = T.beam(box, f, tr, lambda r: True)
    sc, rs = T.refine(rs, box, f, tr, lambda r: True)
    combos = [list(c) for c in itertools.product(*[[r for r in box if r['slot'] == s] for s in range(1, 7)])]
    best = float(T.score_many(combos, f, tr).max())
    worst = min(worst, float(sc) / best)
check('beam + refine vs exhaustive search on 6 random boxes (worst ratio to the true best)', round(worst, 4), 1.0, 0.002)

# deep search: on small boxes it must find the very best build, and a limit it states must hold (floors, speed limits, relics,
# artifact lines, Intangible and wanted sets, Fight sets, and monsters that must win back their own reflect damage)
import time as _time
_log = dict(seen=0, proven=0, missed=[], wrong=[])
def deep_case(tag, u, c, box, rng, lo=0, hi=10_000, L={}, rel=None):
    mk = lambda r: T.make_fn(u, c, L, {'HP': 1500, 'ATK': 0, 'DEF': 100}, {}, set(), lo, hi, relic=r)
    f = mk(rel); combos = [list(c_) for c_ in itertools.product(*[[r for r in box if r['slot'] == s] for s in range(1, 7)])]
    sc = T.score_many(combos, f, [3]); best = float(sc.max())
    if best < -1e17: return
    start = combos[int(rng.choice(np.flatnonzero(sc > -1e17)))]   # from any legal build, not a good one
    got = T.ExactRunes(u, f, mk(None), box, lambda r: True).solve(start, _time.time() + 60)
    _log['seen'] += 1; _log['proven'] += got[2] == 0
    if got[0] < best * (1 - 1e-9): _log['missed'].append((tag, got[0] / best, got[2]))
    if abs(float(T.score_many([got[1]], f, [3])[0]) - got[0]) > 1e-9 * abs(best) or (got[2] is not None and best > got[0] * (1 + got[2]) * (1 + 1e-6)): _log['wrong'].append(tag)
_cases = [dict(goal='damage', skill=3), dict(goal='bruiser', skill=3), dict(goal='speed'), dict(goal='tank'), dict(goal='bruiser', skill=3, floors={'CR': 40, 'ACC': 10}),
          dict(goal='tank', min_sets={'Energy': 1}), dict(goal='bruiser', skill=3, two_sets=['Blade', 'Energy']), dict(goal='damage', skill=3, floors={'HP+': 6000})]
_relics = [None, dict(main='atk', mainval=10, kind=('dmg', 'hp', ''), thr=5000, pct=2), dict(main='hp', mainval=10, kind=('atk', 'spd', ''), thr=30, pct=3)]
for seed in range(16):
    rng = np.random.default_rng(100 + seed); box = random_box(rng, 5); u = unit(abi, **_cases[seed % 8])
    if seed % 4 == 1:   # its Fight sets also help the team
        u.fight_w = 0.1
        for r in box[::3]: r['set'] = 19
    lo, hi = (0, 10_000) if seed < 8 else (u.m['spd'] + 20, u.m['spd'] + 70)
    deep_case(seed, u, ctx(), box, rng, lo, hi, [{}, {219: 20, 221: 30}, {222: 20, 223: 20}][seed % 3], _relics[seed // 3 % 3])
check('deep search vs every combination: enough boxes had a legal build', _log['seen'] >= 10, True)
check('deep search vs every combination: proves most of them', _log['proven'] >= _log['seen'] * 0.8, True)
# a "+" speed minimum only the fastest Swift build meets: Swift adds 26 on the card and 25 in combat under this lead and tower
for seed in range(4, 15):
    rng = np.random.default_rng(3000 + seed); box = random_box(rng, 4)
    for r in box: r['set'] = int(rng.choice([3, 3, 3, 5, 4])); r['v'][T.SPD] = int(rng.integers(0, 8))
    plus = max(sum(r['v'][T.SPD] for r in c_) + 26 * (sum(r['set'] == 3 for r in c_) >= 4) for c_ in itertools.product(*[[r for r in box if r['slot'] == s] for s in range(1, 7)]))
    deep_case(f'swift {seed}', unit(abi, goal='damage', skill=3, speed={'min_plus': int(plus)}), ctx(lead=GALLEON_LEAD, tower=0.15), box, rng)
# Julie has to be back at full HP after reflect damage, so a rune with less ATK can be the better one
for seed in range(12):
    rng = np.random.default_rng(9000 + seed); box = random_box(rng, 2)
    for r in list(box):
        weak = dict(r, id=r['id'] + 1000, v=r['v'].copy()); weak['v'][[T.ATK, T.ATKP, T.CR, T.CD]] = 0; box.append(weak)
    u = unit(julie, goal='damage', skill=3)
    tg = dict(defense=300, max_hp=float(rng.integers(8000, 40000)), reflect=60, element=None, def_break=False, hp=1.0, brand=False, buffed=False)
    u.full_hp = dict(skill=3, steps=[(1, [(u.skill(3) if hasattr(u, 'skill') else None, tg, 0.60, 1)], False), (2, [], True)], heal=20.0, shield=0.0)
    deep_case(f'full hp {seed}', u, ctx(), box, rng)
check('deep search vs every combination: finds the best build', _log['missed'], [])
check('deep search vs every combination: no false limit', _log['wrong'], [])
_X = T.ExactRunes(unit(abi, goal='damage', skill=3), f := T.make_fn(unit(abi, goal='damage', skill=3), ctx(), {}, {'HP': 0, 'ATK': 0, 'DEF': 0}, {}, set(), 0, 10_000), f, [dict(r, set=98 if r['id'] == 1 else r['set']) for r in random_box(np.random.default_rng(1), 4)], lambda r: True)
check('deep search: claims nothing when the box holds a set it does not know', _X.steady, False)

# ------------------------------------------------------------------ 7. rune efficiency and rune score (efficiency doc examples)
def rune(slot, main, level, subs, innate=(0, 0), set_id=13, cls=6, extra=5):
    return dict(rune_id=1, slot_no=slot, set_id=set_id, **{'class': cls}, extra=extra, upgrade_curr=level, pri_eff=[main, 0],
                prefix_eff=list(innate), sec_eff=[list(s) for s in subs], _owner=None)
rv = R.Review({'unit_list': [], 'runes': []}, {})
x = rv.norm(rune(4, 4, 12, [(8, 18, 0, 4), (9, 11, 0, 0), (2, 13, 0, 0), (12, 8, 0, 0)]))
check('efficiency example 1 with the +4 SPD grind (doc: 93.75%)', x['eff'], 93.75, 0.005)
check('example 1 at +12: max (rolls) = current', x['effmax'], x['eff'], 1e-9)
x0 = rv.norm(rune(4, 4, 12, [(8, 18, 0, 0), (9, 11, 0, 0), (2, 13, 0, 0), (12, 8, 0, 0)]))
check('efficiency example 1 without the grind (doc: 88.99%)', x0['eff'], 88.99, 0.005)
check('example 1 Max Legend: SPD +5, HP% +10 grinds', x0['max_legend'], (2.4917 + 5 / 30 + 10 / 40) / 2.8 * 100, 0.01)
check('example 1 Max Hero: SPD +4, HP% +7 grinds', x0['max_hero'], (2.4917 + 4 / 30 + 7 / 40) / 2.8 * 100, 0.01)
x = rv.norm(rune(2, 8, 6, [(4, 7, 0, 0), (9, 10, 0, 0), (10, 5, 0, 0), (1, 300, 0, 0)], innate=(2, 6)))
check('efficiency example 2, flat HP at half weight (doc: 67.19%)', x['eff'], 67.19, 0.01)
check('example 2 max with 2 rolls left (doc: 81.47%)', x['effmax'], 81.47, 0.01)
check('rune score: (6+7)/40 + 10/30 + 5/35 + 300/1875 x 0.35, x100', x['score'], round((13 / 40 + 10 / 30 + 5 / 35 + 300 / 1875 * 0.35) * 100))
g = rv.norm(rune(6, 2, 12, [(6, 8, 1, 0), (8, 10, 0, 0), (11, 8, 0, 0), (12, 8, 0, 0)]))
check('Max Legend raises an existing gem (DEF% 8 -> 13) and grinds it (+10), plus SPD +5',
      g['max_legend'], (1 + 23 / 40 + 15 / 30 + 0.5 * 8 / 40 + 8 / 40) / 2.8 * 100, 0.01)
cdr = rv.norm(dict(rune(1, 3, 12, [(10, 14, 0, 0), (8, 6, 0, 0), (2, 8, 0, 0), (9, 6, 0, 0)]), _owner=None))
check('spare rune: CD at full weight (it could go on a damage dealer)', cdr['eff'], (1 + 14 / 35 + 6 / 30 + 8 / 40 + 6 / 30) / 2.8 * 100, 0.01)
check('weight: CD half on a non-damage set off a dealer, full on Rage, full on a dealer', (R.Review.weight(10, 13), R.Review.weight(10, 5), R.Review.weight(10, 13, True), R.Review.weight(1, 5)), (0.5, 1.0, 1.0, 0.5))
check('weight: RES half outside full RES builds, full on them', (R.Review.weight(11, 13), R.Review.weight(11, 13, res=True)), (0.5, 1.0))
check('weight: CR and CD worth nothing on teams that do not want crits', (R.Review.weight(9, 13, nocrit=True), R.Review.weight(10, 5, True, nocrit=True), R.Review.weight(8, 13, nocrit=True)), (0.0, 0.0, 1.0))
verdict = lambda r: rv.judge(rv.norm(r), {p: {s: 90 for s in range(1, 7)} for p in (.1, .25, .5, .75)}, {p: {s: 3 for s in range(1, 7)} for p in (.1, .25, .5)}, {.1: 90, .25: 95, .5: 100})[0]
_res2 = rune(2, 8, 12, [(11, 24, 0, 0), (3, 10, 0, 0), (1, 200, 0, 0), (12, 4, 0, 0)])
_s2v = lambda r: rv.judge(rv.norm(r), {p: {s: 90 for s in range(1, 7)} for p in (.1, .25, .5, .75)}, {p: {s: 3 for s in range(1, 7)} for p in (.1, .25, .5)}, {.1: 10, .25: 20, .5: 100})[0]
check('slot 2 SPD: strong RES rolls alone do not make a good spare', _s2v(_res2), 'KEEP (middling)')
check('slot 2 SPD: strong ACC rolls do', _s2v(dict(_res2, sec_eff=[[12, 24, 0, 0], [3, 10, 0, 0], [1, 200, 0, 0], [11, 4, 0, 0]])), 'GOOD SPARE')
rv.res_fit = {(13, 2, 8)}
check('slot 2 SPD: strong RES rolls count when the rune fits a full RES build', _s2v(_res2), 'GOOD SPARE')
check('slot 2 SPD: but not on another set', _s2v(dict(_res2, set_id=15)), 'KEEP (middling)')
rv.res_fit = set()

# ---- unit groups on a small made-up account: slow nuker, no-crit teams, RES builds
def _unit(uid, mid, runes, **st):
    base = dict(con=600, atk=900, spd=103, critical_rate=15, critical_damage=50, resist=15, accuracy=0, attribute=3, skills=[], artifacts=[], **{'class': 6}, unit_level=40)
    base.update(st, unit_id=uid, unit_master_id=mid, runes=runes); base['def'] = 500
    return base
_MD = R.load_monsters(os.path.join(HERE, 'monster-data.json.gz'))
_mid = lambda n: next(k for k, m in _MD.items() if m['name'] == n)
_n = [100]
def _six(sub, set_id=13, main=((1, 3), (2, 4), (3, 5), (4, 9), (5, 1), (6, 4))):
    out = []
    for sl, mn in main:
        _n[0] += 1
        out.append(dict(rune(sl, mn, 12, sub), rune_id=_n[0], set_id=set_id)); out[-1]['pri_eff'] = [mn, 63 if mn in (2, 4, 6) else 58 if mn == 9 else 42 if mn == 8 else 64 if mn == 11 else 160]
        out[-1].pop('_owner')
    return out
_sub = [(9, 6, 0, 0), (10, 7, 0, 0), (8, 4, 0, 0), (12, 5, 0, 0)]
_us = [_unit(1, _mid('Lushen'), _six(_sub, 5)), _unit(2, _mid('Haegang'), _six(_sub)), _unit(3, _mid('Nora'), _six(_sub)), _unit(4, _mid('Fire Sath'), _six(_sub)),
       _unit(5, _mid('Galleon'), _six([(11, 16, 0, 0), (2, 8, 0, 0), (8, 6, 0, 0), (6, 8, 0, 0)], 13, ((1, 3), (2, 8), (3, 5), (4, 2), (5, 1), (6, 11)))), _unit(6, _mid('Lamiella'), _six(_sub)), _unit(7, _mid('Amber'), _six([(9, 6, 0, 0), (10, 7, 0, 0), (8, 12, 0, 0), (12, 5, 0, 0)]))]
_dk = lambda *ids: dict(deck_type=1, equip=[dict(unit_id=i, rune_id_list=[], artifact_id_list=[]) for i in ids])
_ac = R.Review({'unit_list': _us, 'runes': [], 'deck_list': [_dk(1), _dk(2, 3, 4), _dk(5), _dk(6, 7), _dk(7, 1)]}, _MD); _ac.runes(); _ac.artifacts()
check('slow nuker: Lushen at 85+ crit rate, not Amber with speed on her runes', _ac.fat_units, {1})
check('teams without crits: Haegang with dotters, and Lamiella (Amber also plays elsewhere)', _ac.nocrit_units, {2, 3, 4, 6})
check('RES counts in full only on the build at 100+ RES', ({x_['id'] for x_ in _ac.R if x_['res']} == {r_['rune_id'] for r_ in _us[4]['runes']}, len(_ac.res_runes)), (True, 6))
# ---- artifact key lines (the artifact guide of 2027-01-02), with its own examples
def _art(rid, typ, main, grade, *lines, elem=0, style=0):
    return dict(rid=rid, type=typ, attribute=elem, unit_style=style, natural_rank=grade, rank=5, pri_effect=[main, 100], sec_effects=[[i_, v_, 0, 0, 0] for i_, v_ in lines], level=15)
_crit = _six(_sub, 5)
_ku = {n_: _unit(20 + i_, next(k_ for k_, m_ in _MD.items() if m_['name'].split(' ', 1)[-1 if m_['name'].startswith(m_['element'] + ' ') else 0] == n_.replace('Fire ', '') or m_['name'] == n_), _six(_sub, 5), critical_rate=85, accuracy=acc_, spd=spd_, artifacts=[_art(900 + i_, 1, 101, 4, (215, 8), elem=el_)], attribute=el_)
       for i_, (n_, acc_, spd_, el_) in enumerate((('Lushen', 0, 103, 3), ('Juno', 30, 250, 2), ('Perna', 0, 210, 2), ('Carcano', 60, 200, 2), ('Cheongpung', 60, 220, 1), ('Fire Raoq', 0, 190, 2), ('Megan', 30, 220, 1)))}
_ka = R.Review({'unit_list': list(_ku.values()), 'runes': [], 'deck_list': [dict(deck_type=1, equip=[dict(unit_id=_ku[n_]['unit_id'], rune_id_list=[], artifact_id_list=[_ku[n_]['artifacts'][0]['rid']]) for n_ in t_])
                for t_ in (('Lushen', 'Megan'), ('Juno', 'Perna', 'Carcano', 'Cheongpung', 'Fire Raoq'))]}, _MD); _ka.runes(); _ka.artifacts()
_P = {n_: _ka.PROF[u_['unit_id']] for n_, u_ in _ku.items()}
check('artifacts: additional damage is key on Juno (3 hits), not on Perna (1 hit)', [_P[n_]['W'][221] >= R.KEY_LINE for n_ in ('Juno', 'Perna')], [True, False])
_st = _ka.stats; _ka.stats = lambda u_, i_: dict(_st(u_, i_), HP=31370, ATK=1303, DEF=1281, SPD=250)   # the guide's average Juno
_jw = _ka.profile(_ku['Juno']['unit_id'], [], set(), set())['W']; _ka.stats = _st
check('artifacts: average Juno, one roll by SPD / HP / ATK / DEF is worth about 100 / 90 / 50 / 50', [round(_jw[i_] * 100) for i_ in (221, 218, 219, 220)], [100, 94, 52, 51])
check('artifacts: S3 Accuracy is key on Carcano, not on Cheongpung (needs it everywhere)', [_P[n_]['W'][409] >= R.KEY_LINE for n_ in ('Carcano', 'Cheongpung')], [True, False])
check('artifacts: ATK UP effect is key on the type side for Lushen with Megan, less on the attribute side', (_P['Lushen']['W2'][226], _P['Lushen']['W'][226] < R.KEY_LINE), (1, True))
check('artifacts: First Attack CRIT DMG is not for Lushen (S3 hits three times)', _P['Lushen']['W2'][411] < R.KEY_LINE, True)
check('artifacts: Life Drain, CRIT DMG taken and lost-HP lines are never key', max(p_['W2'][i_] for p_ in _P.values() for i_ in (200, 201, 202, 214, 215, 216, 217)) < R.KEY_LINE, True)
_gr, _or = _art(1, 1, 100, 2, (209, 8), (208, 4), (224, 4), (219, 6), elem=2), _art(2, 1, 100, 5, (300, 4), (215, 24), (217, 12), (214, 8), elem=2)
check('artifacts: a green one with a roll in co-op damage beats a Legend with no roll in its good line (Raoq)', _ka.keyrolls(_gr, _P['Fire Raoq'])[0] > _ka.keyrolls(_or, _P['Fire Raoq'])[0], True)
check('artifacts: damage on Wind counts more than damage on Water on a fire artifact', _ka.keyrolls(_art(3, 1, 100, 4, (302, 15), elem=2), _P['Perna'])[0] > _ka.keyrolls(_art(4, 1, 100, 4, (301, 15), elem=2), _P['Perna'])[0], True)
_lw = lambda m_, v_: _ka.pscore(_art(5, 1, m_, 4, (301, v_), elem=3), _P['Lushen'])
check('artifacts: on Lushen, ATK main with 10% on Water sits between HP main with 12% and 13%', _lw(100, 12) <= _lw(101, 10) <= _lw(100, 13), True)
# how many spares to keep is a setting per kind of line, element and type
def _kept(**vals):
    """Six equal fire artifacts and six wind ones with damage on an element, all spare: how many of each are not extra."""
    R.apply_settings({'UPGRADE_MIN_GAIN': 60, **vals})   # no swaps: a suggested upgrade is always kept
    r_ = R.Review({'unit_list': list(_ku.values()), 'runes': [], 'deck_list': [dict(deck_type=1, equip=[dict(unit_id=u_['unit_id'], rune_id_list=[], artifact_id_list=[u_['artifacts'][0]['rid']]) for u_ in _ku.values()])],
                   'artifacts': [_art(3000 + 100 * e_ + i_, 1, 100, 4, (l_, 12 + i_ / 10), (215, 8), elem=e_) for e_, l_ in ((2, 302), (3, 301)) for i_ in range(6)]}, _MD)
    r_.runes(); r_.artifacts(); R.apply_settings()
    return tuple(sum(1 for a_ in r_.spares if a_['attribute'] == e_ and not a_['verdict'].startswith(('SURPLUS', 'LIKELY SELL (dup'))) for e_ in (2, 3))
check('spares: 5 per element and line as standard', _kept(), (5, 5))
check('spares: the number of one kind of line', _kept(SPARE_DEALT=3), (3, 3))
check('spares: another kind of line changes nothing here', _kept(SPARE_BOMB=0), (5, 5))
check('spares: fewer for one element only', _kept(SPARE_DEALT=3, SPARE_FIRE=-2), (1, 3))
check('spares: the two old numbers still set the new ones, and a new one wins over them', (_kept(ARTS_MANY=2), _kept(SPARE_DEALT=4, ARTS_MANY=2)), ((2, 2), (4, 4)))
R.apply_settings({'SPARE_BOMB': 0, 'SPARE_ATTACK': 3, 'SPARE_SUPPORT': -4})
check('spares: 0 stays 0, a type adds to the line, and it never goes under 0', (R.spare_cap(2, 1, 210), R.spare_cap(2, 1, 408), R.spare_cap(2, 4, 408), R.spare_cap(1, 1, 300)), (0, 5, 0, 5))
R.apply_settings()
check('spares: every artifact line belongs to a setting or to "every other line"', all(k_ in R.SETTING_KEYS for k_ in list(R.SPARE_OF_LINE.values()) + list(R.SPARE_OF_SIDE.values())) and set(R.SPARE_OF_LINE) <= set(R.Review.LINES), True)
_g = {x_['slot']: x_['gem'] for x_ in _ac.R if _ac.user.get(x_['id']) == 1}
check('slow nuker: flat ATK advice on slots that can roll it, none on slots 1 and 3', ('into flat ATK' in _g[2], 'flat ATK' in _g[1], 'flat ATK' in _g[3]), (True, False, False))
check('no-crit teams: crit lines are the dead ones', all('CR' in x_['gem'] or 'CD' in x_['gem'] for x_ in _ac.R if _ac.user.get(x_['id']) == 3), True)
_L = '\n'.join(_ac.set_notes(__import__('collections').Counter()))
check('no RTA or siege defense builds: no notes about them', _L, '')
check('always sell: flat main on slot 2', verdict(rune(2, 1, 12, [(8, 20, 0, 0)])), 'SELL')
check('always sell: 5-star', verdict(rune(2, 8, 12, [(2, 20, 0, 0)], cls=5)), 'SELL')
check('always sell: Fatal with HP% main', verdict(rune(4, 2, 12, [(8, 20, 0, 0)], set_id=8)), 'SELL')
check('always sell: finished slot 1 with no SPD, CR or HP%', verdict(rune(1, 3, 12, [(4, 20, 0, 0), (12, 8, 0, 0)])), 'SELL')
check('flat main slot 4, Legend, finished, 20 speed: likely sell (needs 24)', verdict(rune(4, 1, 12, [(8, 20, 0, 0), (2, 20, 0, 0)])), 'LIKELY SELL')
check('flat main slot 6, Legend, finished, 24 speed: not a sell', verdict(rune(6, 3, 12, [(8, 20, 0, 4), (2, 20, 0, 0)]))[:4] in ('SELL', 'LIKE'), False)
check('flat main slot 4, Rare with speed: sell', verdict(rune(4, 1, 12, [(8, 26, 0, 0)], extra=3)), 'SELL')
check('flat main slot 4, Hero, +6, some speed: finish rolling', verdict(rune(4, 1, 6, [(8, 6, 0, 0)], extra=4)), 'FINISH ROLLING')
check('weak set (Focus) at 17 speed: sell; at 18: kept', (verdict(rune(1, 3, 12, [(8, 17, 0, 0), (2, 8, 0, 0)], set_id=6)), verdict(rune(1, 3, 12, [(8, 18, 0, 0), (2, 8, 0, 0)], set_id=6)) != 'SELL'), ('SELL', True))
check('reapp base kept: Legend Violent with CR innate, weak rolls', verdict(rune(1, 3, 12, [(4, 5, 0, 0), (12, 8, 0, 0)], innate=(9, 5))), 'KEEP (reapp base)')
check('SPD innate is not a reapp base', verdict(rune(3, 5, 12, [(4, 5, 0, 0), (12, 8, 0, 0)], innate=(8, 5)))[:4] != 'KEEP', True)

# ------------------------------------------------------------------ 8. game mechanics rulings
# ---- Zan's mechanics answers, 2026-12-10
check('SPD buff with no artifact: 30%', T.buff_mult(30), 1.30, 1e-12)
check('SPD buff with 5% SPD UP effect: 31.5 is cut to 31%', T.buff_mult(30, 5), 1.31, 1e-12)
check('SPD buff with 2% SPD UP effect does nothing (30.6 -> 30%)', T.buff_mult(30, 2), 1.30, 1e-12)
check('SPD buff with 10% SPD UP effect: 33%', T.buff_mult(30, 10), 1.33, 1e-12)
check('ATK buff with 13% ATK UP effect: 56.5 is cut to 56%', T.buff_mult(50, 13), 1.56, 1e-12)
check('RTA has towers: speed totem 15%', T.CONTENT['rta'][1], 15)
check('content bonus: guild content +5 ATK, +20 HP/DEF, +25 CRIT DMG; Cairos +5 each', (T.CONTENT_BONUS['siege'], T.CONTENT_BONUS['dungeon']), (dict(atk=5, hp=20, def_=20, cd=25), dict(atk=5, hp=5, def_=5)))
_anc = dict(anc=True); _reg = dict(anc=False)
check('ancient 10% ACC starting roll counts as 1 roll, not 1.25', R.roll_count(_anc, dict(stat=12, val=10, gem=0)), 1.0, 1e-9)
check('regular 8% ACC is 1 roll', R.roll_count(_reg, dict(stat=12, val=8, gem=0)), 1.0, 1e-9)
check('ancient 19 SPD (7 start + 2 x 6): 3 rolls', R.roll_count(_anc, dict(stat=8, val=19, gem=0)), 3.0, 1e-9)

# ---- attack bar simulator (atb_sim.py): fills, overfill order, cooldowns (Zan 2026-12-11)
# target-HP tokens (2026-12-11): 'Target Current HP %' = target's HP share, 'Target MAX HP' = target max_hp
check('Liam S3 formula at 50% target HP: 2.5 x 0.5 + 3.5 = 4.75 x ATK', float(T.eval_mult('{ATK}*(2.5*{Target Current HP %} + 3.5)', np.array([1000.0]), 0, 0, 0, {'Target Current HP %': 0.5})[0]), 4750.0, 1e-9)
check('Target MAX HP reads the target', float(T.eval_mult('1.3*{ATK} + 0.05*{Target MAX HP}', np.array([1000.0]), 0, 0, 0, {'Target MAX HP': 318810})[0]), 1300 + 0.05 * 318810, 1e-9)
check('Target Current HP % as an array (per-hit HP)', list(T.eval_mult('{ATK}*{Target Current HP %}', np.array([1000.0, 1000.0]), 0, 0, 0, {'Target Current HP %': np.array([0.2, 0.9])})), [200.0, 900.0], 1e-9)
# Intangible completes a set only when it is the build's only broken set (Zan 2026-12-11)
def _iu(sets):
    S = np.array([sets]); c = {st: (S == st).sum(1) for st in T.SETS if st != T.INTANG}
    return int(T.intangible_usable(c, (S == T.INTANG).sum(1))[0])
check('Intangible: 4 Fatal + 1 Blade + 1 Intangible completes Blade', _iu([8, 8, 8, 8, 4, 25]), 1)
check('Intangible: 3 Blade + 1 Guard + 1 Will + 1 Intangible completes nothing', _iu([4, 4, 4, 2, 15, 25]), 0)
check('Intangible: 3 Rage + 2 Fight + 1 Intangible completes Rage', _iu([5, 5, 5, 19, 19, 25]), 1)
check('Intangible: 1 Fight + 1 Blade + 2 Guard + 1 Will + 1 Intangible completes nothing', _iu([19, 4, 2, 2, 15, 25]), 0)
check('Intangible: 3 Rage + 2 Will + 1 Intangible completes Rage (Will is a whole set)', _iu([5, 5, 5, 15, 15, 25]), 1)
import atb_sim as A
_seq = lambda plan: [t['name'] for t in A.simulate_plan(plan, DATA)]
check('atb_sim: SWGT case, Julie 278 behind a 388 Bernard is cut in by a 388 enemy',
      _seq({"units": [{"name": "Bernard", "awaken": 2, "spd": 388, "ai": [3]}, {"name": "Galleon", "spd": 286, "ai": [1]}, {"name": "Julie", "spd": 278, "ai": [1]}], "enemies": [{"name": "E", "spd": 388}], "turns": 4}),
      ['Bernard', 'Galleon', 'E', 'Julie'])
check('atb_sim: Julie 279 holds',
      _seq({"units": [{"name": "Bernard", "awaken": 2, "spd": 388, "ai": [3]}, {"name": "Galleon", "spd": 286, "ai": [1]}, {"name": "Julie", "spd": 279, "ai": [1]}], "enemies": [{"name": "E", "spd": 388}], "turns": 4}),
      ['Bernard', 'Galleon', 'Julie', 'E'])
_F = dict(slot=2, cd=4, fill=100); _N = dict(slot=1)
_sq = A.simulate_plan({"units": [{"name": "Filler", "spd": 300, "skills": [_F, _N]}, {"name": "Nuker", "spd": 250, "skills": [_N]},
                                 {"name": "Slow", "spd": 100, "skills": [_N]}], "turns": 3})
check('atb_sim: fill goes to the lowest-bar ally, never the filler', _sq[0]['notes'].startswith('fills Slow'), True)
check('atb_sim: filled ally moves next', [t['name'] for t in _sq[:2]], ['Filler', 'Slow'])
_sq = A.simulate_plan({"units": [{"name": "Filler", "spd": 100, "bar": 200, "skills": [_F, _N]}, {"name": "Other", "spd": 100, "bar": 97, "skills": [_N]},
                                 {"name": "Low", "spd": 10, "skills": [_N]}], "turns": 3})
check('atb_sim: overfilled ally (104%) moves before a unit filled to 100%', [t['name'] for t in _sq], ['Filler', 'Other', 'Low'])
_sq = A.simulate_plan({"units": [{"name": "U", "spd": 100, "skills": [dict(slot=2, cd=3), _N]}], "turns": 5})
check('atb_sim: cooldown 3 = used on turn 1, ready again on turn 4', [t['skill'] for t in _sq], [2, 1, 1, 2, 1])
# Necropolis boss, The Time of the Dead (2026-12-23): speed capped, attack bar skill effects off
_sq = A.simulate_plan({"units": [{"name": "Filler", "spd": 300, "skills": [_F, _N]}, {"name": "Nuker", "spd": 250, "skills": [_N]},
                                 {"name": "Slow", "spd": 100, "skills": [_N]}], "turns": 3, "atb_effects": False})
check('atb_sim: with attack bar effects off, a fill does nothing', [t['name'] for t in _sq[:2]], ['Filler', 'Nuker'])
_sq = A.simulate_plan({"units": [{"name": "Fast", "spd": 300, "skills": [_N]}, {"name": "Mid", "spd": 200, "skills": [_N]}], "turns": 4, "spd_cap": 150})
check('atb_sim: a speed cap makes faster units move in turn with each other', [t['name'] for t in _sq], ['Fast', 'Mid', 'Fast', 'Mid'])

# ---- Chilling: +15 speed per buff (Zan 2027-01-02), before the speed buff multiplies (SWGT: 39 for his own two)
_CH = [T.atb_skill_effects(s_) for s_ in next(m_ for m_ in json.load(gzip.open(os.path.join(os.path.dirname(A.__file__), 'team-data.json.gz'), 'rt', encoding='utf-8')).values() if isinstance(m_, dict) and m_.get('name') == 'Chilling')['skills']]
check('Chilling: the passive is not read as a permanent speed buff', [s_['self_spd'] for s_ in _CH if s_['passive']], [0])
def _ch(foe, turns=3, **k_): return A.simulate_plan({"units": [dict({"name": "Chilling", "spd": 250, "skills": _CH}, **k_)], "enemies": [{"name": "E", "spd": foe}], "turns": turns})
check('Chilling: skill 2 gives two buffs, +30 speed', '2 buffs: +30 SPD' in _ch(100)[0]['notes'], True)
# 7% x (250 + 30) x 1.3 = 25.48 a tick after skill 2, so his next turn comes 4 ticks later
_b = _ch(100)
check('Chilling: speed after skill 2 is (250 + 30) x 1.3', round(_b[1]['bars']['Chilling'], 2), round(7 * 3.64 * 4, 2))
check('Chilling: with Will he starts 15 faster and beats a 260 enemy', [_ch(260, 1)[0]['name'], _ch(260, 1, start_buffs={"Immunity": 1})[0]['name']], ['E', 'Chilling'])
check('Chilling: Will is gone after his first turn', _ch(100, 1, start_buffs={"Immunity": 1})[0]['notes'], 'team SPD buff; Chilling has 2 buffs: +30 SPD')
check('Chilling: no change for a monster without the passive', A.simulate_plan({"units": [{"name": "X", "spd": 250, "skills": [dict(slot=1)], "start_buffs": {"Immunity": 1}}], "enemies": [{"name": "E", "spd": 260}], "turns": 1})[0]['name'], 'E')

# ---- the optimizer carries a copy of atb_sim's model: the two must stay the same
import inspect, re as _re
def _norm(src_):
    for old_, new_ in (('atb_buff_pct', 'buff_pct'), ('atb_skill_effects', 'skill_effects'), ('atb_simulate', 'simulate_plan'), ('_atb_no_data', 'find_monster')):
        src_ = src_.replace(old_, new_)
    return _re.sub(r'\s+', ' ', src_)
for a_, b_ in ((A.buff_pct, T.atb_buff_pct), (A.skill_effects, T.atb_skill_effects), (A.simulate_plan, T.atb_simulate)):
    check(f'attack bar model: {a_.__name__} is the same in atb_sim.py and team_optimizer.py', _norm(inspect.getsource(a_)) == _norm(inspect.getsource(b_)), True)

# ------------------------------------------------------------------ 9. HTML report (sw_html.py, 2026-12-14)
import sw_html as H
for nm, rr in (('example 1', rune(4, 4, 12, [(8, 18, 0, 4), (9, 11, 0, 0), (2, 13, 0, 0), (12, 8, 0, 0)])),
               ('example 2', rune(2, 8, 6, [(4, 7, 0, 0), (9, 10, 0, 0), (10, 5, 0, 0), (1, 300, 0, 0)], innate=(2, 6)))):
    xr, c = rv.norm(rr), H.rune_card(rr, dd=True)
    check(f'HTML rune card matches the review: {nm} score and efficiency', (c['sc'], round(c['e'], 1)), (xr['score'], round(xr['eff'], 1)))
pg = H.page('t <b>', {'kind': 'team', 'units': [], 'notes': ['</script><script>alert(1)</script>']})
rd = H.rules_data(R)
check('HTML "Your rules" tab reads every setting from sw_review.py', [r[0] for g_, rows in rd for r in rows if '?' in r[1] or 'None' in r[1]], [])
check('HTML "Your rules" shows the live likely-sell line', any(f"bottom {round(R.LIKELY_SELL_PCT * 100)}%" in r[1] for g_, rows in rd for r in rows), True)
check('HTML page: data cannot close its script tag, title escaped', ('</script><script>alert' in pg, 't &lt;b&gt;' in pg), (False, True))

if len(sys.argv) > 1:
    D = json.load(open(sys.argv[1], encoding='utf-8'))
    rr_ = R.Review(json.loads(json.dumps(D)), R.load_monsters(os.path.join(HERE, 'monster-data.json.gz')))
    rr_.runes(); rr_.artifacts()
    hd = H.review_data(rr_)
    check('HTML review data: every rune, in-use count matches the review', (len(hd['runes']), sum(r['v'] == 'IN USE' for r in hd['runes'])), (len(rr_.R), len(rr_.used)))
    if os.environ.get('SW_REFERENCE_EXPORT') != '1':
        print('skip team regression: its pinned numbers are for the maintainer\'s reference export (set SW_REFERENCE_EXPORT=1 to run it)')
    else:
        team = json.loads(json.dumps(T.EXAMPLE))
        units, c, chk, notes = T.optimise(team, T.Account(D), DATA, log=lambda *a: None)
        res = {u.name: u.result for u in units}
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            T.write_report(units, c, chk, notes, T.Account(D), DATA, td, team)
            tj = json.load(open(os.path.join(td, 'team-report.json'), encoding='utf-8'))
            check('HTML team report written, 6 rune cards per unit, booster first', (os.path.exists(os.path.join(td, 'team-report.html')),
                  [len(u['runes']) for u in tj['units']], tj['order'][0]), (True, [6, 6, 6], 'Bernard'))
        b, j, g = res['Bernard'], res['Julie'], res['Galleon']
        check('Bernard combat SPD', b['spd'], 388)
        check('Bernard in-game SPD (+233, Swift included)', b['rune_spd'] + b['swift_b'], 233)
        check('turn order Bernard > Galleon > Julie holds against an enemy as fast as Bernard', chk['ok'], True)
        check('Julie needs 279+ combat SPD', j['lo'], 279)
        check('Julie is at or above her floor', j['spd'] >= 279, True)
        check('Galleon is 5+ above Julie and below Bernard', j['spd'] + 5 <= g['spd'] < 388, True)
        check('Galleon ACC 85 with the S3 artifact line', g['stats']['acc'] + g['acc_art'] >= 85, True)
        check('Galleon on Violent', sum(1 for r in g['runes'] if r['set'] in (13, 25)) >= 4, True)
        check('no rune used twice', len({r['id'] for x in res.values() for r in x['runes']}), 18)
        # CR floor together with the Icaru DEF+ rule (2026-12-11: the beam found nothing above 65 CR before)
        ic = {"content": "dungeon", "leader_skill": {"attr": "Attack Power", "amount": 33, "area": "General", "element": None},
              "pool": "all", "buildings": "max", "target": {"def": 2345, "element": "Fire", "def_break": True, "max_hp": 143490},
              "units": [{"name": "Icaru", "awaken": 2, "goal": "damage", "skill": 2, "two_sets": ["Fight"], "buffs": [],
                         "floors": {"CR": 85}, "team_sets": {"Fight": 6}, "speed": {"min": 170, "max": 176}}]}
        iu, _, _, _ = T.optimise(ic, T.Account(D), DATA, log=lambda *a: None)
        ir = iu[0].result
        check('Icaru finds a build with DEF+ 2,381 and CR 85', ir is not None and ir['stats']['cr'] >= 85 and ir['stats'].get('df_plus', 0) >= 2381, True)
        check('Julie S3 expected damage (unbuffed 35k HP target, 1,000 DEF, ATK and SPD buffs)', j['score'], PIN_JULIE, PIN_JULIE * 0.01)
        check('Galleon bruiser score', g['score'], PIN_GALLEON, PIN_GALLEON * 0.02)
        # Icaru +2,381 green DEF is a hard rule; on a damage goal the search used to prune every DEF-heavy build
        LEAD = {"attr": "Attack Power", "amount": 33, "area": "General", "element": None}
        icaru = {"content": "dungeon", "leader_skill": LEAD, "pool": "all", "buildings": "max",
                 "target": {"def": 2345, "element": "Fire", "def_break": True, "hp": 1.0, "max_hp": 143490},
                 "units": [{"name": "Icaru", "goal": "damage", "skill": 2, "two_sets": ["Fight"], "floors": {"CR": 70},
                            "team_sets": {"Fight": 4}, "speed": {"min": 165, "max": 9999}}]}
        iu, _, _, _ = T.optimise(icaru, T.Account(D), DATA, log=lambda *a: None)
        ir = iu[0].result
        check('Icaru damage build found under the DEF+ 2,381 rule', bool(ir and ir.get('runes')), True)
        if ir and ir.get('runes'):
            check('Icaru build meets DEF+ 2,381', ir['stats']['df_plus'] >= 2381, True)
        # min_sets: a support on at least 3 Fight sets
        sup = {"content": "dungeon", "pool": "all", "buildings": "max",
               "units": [{"name": "Bernard", "goal": "speed", "min_sets": {"Fight": 3}, "speed": {"min": 0, "max": 9999}}]}
        su, _, _, _ = T.optimise(sup, T.Account(D), DATA, log=lambda *a: None)
        sr = su[0].result
        nf = sum(1 for r in (sr or {}).get('runes', []) if r['set'] == T.SETID['fight'])
        ni = sum(1 for r in (sr or {}).get('runes', []) if r['set'] == T.INTANG)
        check('min_sets Fight 3: six Fight runes (or five + Intangible)', nf + min(ni, 1) >= 6, True)
        # ---- crit settings, kept units, speed order (2026-12-20)
        def mon(n, e): return next(m for m in DATA.values() if isinstance(m, dict) and m.get('name') == n and m.get('element') == e)
        def cu(n, e, **spec):
            u = unit(mon(n, e), **spec); u.passives = [s for s in u.m['skills'] if s.get('passive')]; u.crit = spec.get('crit', 'auto'); return u
        mh = cu('Mihyang', 'Water')
        check('Mihyang S2 (Blade Fan) always crits', mh.always_crit(mh.skill(2)), True)
        check('Mihyang needs no CRIT Rate (built around S2)', mh.needs_cr(mh.dmg_skills), False)
        check('Mihyang with "crit": [] needs CRIT Rate again', cu('Mihyang', 'Water', crit=[]).needs_cr(mh.dmg_skills), True)
        other = next(m for m in DATA.values() if isinstance(m, dict) and m.get('name') != 'Mihyang' and any(s['name'] == 'Blade Fan' for s in m['skills']))
        ou = unit(other); ou.passives = []
        check("another Sky Dancer's Blade Fan does not always crit", ou.always_crit(next(s for s in ou.skills if s['name'] == 'Blade Fan')), False)
        ws = cu('Woosa', 'Water', skill=2)
        check('Woosa S2 is fixed damage: CRIT DMG counts for nothing', ws.uses_cd([ws.skill(2)]), False)
        check('"crit": "never" drops CRIT Rate', cu('Julie', 'Water', crit='never').needs_cr([mon('Julie', 'Water')['skills'][0]]), False)
        quiet = lambda *a: None
        lk = {"content": "siege", "units": [{"name": "Bernard", "goal": "speed", "locked": True},
                                            {"name": "Julie", "goal": "speed", "speed": {"slower_than": "Bernard"}}]}
        lu, _, _, ln = T.optimise(lk, T.Account(D), DATA, log=quiet)
        worn = {r['id'] for r in lu[0].result['runes']}
        check('locked Bernard keeps a saved build', bool(lu[0].result.get('locked')), True)
        check("Julie takes none of locked Bernard's runes", bool(worn & {r['id'] for r in lu[1].result['runes']}), False)
        check('Julie stays slower than locked Bernard', lu[1].result['spd'] < lu[0].result['spd'], True)
        rv = {"content": "siege", "units": [{"name": "Julie", "goal": "tank", "speed": {"faster_than": "Galleon"}}, {"name": "Galleon", "goal": "speed"}]}
        ru, _, _, _ = T.optimise(rv, T.Account(D), DATA, log=quiet)
        check('faster_than naming a later unit is enforced', ru[0].result['spd'] > ru[1].result['spd'], True)
        # ---- "+" limits (monster screen numbers, 2026-12-20)
        pl = {"content": "siege", "units": [{"name": "Julie", "goal": "tank", "speed": {"min_plus": 130, "max_plus": 140}, "floors": {"HP+": 12000, "CR+": 40}}]}
        pu, _, _, _ = T.optimise(pl, T.Account(D), DATA, log=quiet)
        pr = pu[0].result; ps = {k: float(np.ravel(v)[0]) for k, v in pr['stats'].items()}
        check('"+" speed limits hold (130-140)', 130 <= pr['rune_spd'] + pr['swift_b'] <= 140, True)
        check('spd_plus equals the in-game "+" speed', ps['spd_plus'], pr['rune_spd'] + pr['swift_b'])
        check('HP+ 12,000 and CR+ 40 floors hold', ps['hp_plus'] >= 12000 and ps['cr_plus'] >= 40, True)
        # ---- artifact-damage units and relics by role (2026-12-20)
        def addl_of(r):
            L_ = T.art_flat(r['arts'])[1]; s_ = r['stats']
            return sum(float(np.ravel(s_[k])[0]) * L_.get(c, 0) / 100 for k, c in (('atk', 219), ('hp', 218), ('df', 220), ('spd', 221)))
        g0 = T.optimise({"content": "rta", "units": [{"name": "Ganymede", "goal": "tank"}]}, T.Account(D), DATA, log=quiet)[0][0].result
        g1 = T.optimise({"content": "rta", "units": [{"name": "Ganymede", "goal": "tank", "artifact_damage": True}]}, T.Account(D), DATA, log=quiet)[0][0].result
        check('artifact_damage picks artifacts with more additional damage', addl_of(g1) > addl_of(g0), True)
        check('a tank never takes an ATK relic', (g0.get('relic') or {}).get('main') != 'atk', True)
        # ---- kill checks and success rate (2026-12-20)
        kt = {"content": "dungeon", "target": {"def": 1224, "element": "Water", "max_hp": 35610},
              "units": [{"name": "Julie", "goal": "damage", "skill": 3}],
              "kill_checks": [{"name": "easy", "target": {"max_hp": 1000}, "attackers": [{"unit": "Julie", "skill": 3}]},
                              {"name": "impossible", "target": {"max_hp": 5000000}, "attackers": [{"unit": "Julie", "skill": 3}]}]}
        ku, kc, _, kn = T.optimise(kt, T.Account(D), DATA, log=quiet)
        kres, ktot = kc.kill_results
        check('kill check: a 1,000 HP enemy always dies', kres[0]['chance'], 1.0)
        check('kill check: a 5,000,000 HP enemy never dies', kres[1]['chance'], 0.0)
        check('success rate is the product of the checks', ktot, 0.0)
        check('kill check typical damage sits between the non-crit and crit totals', kres[0]['parts'][0]['noncrit'] <= kres[0]['expected'] / 0.97 and kres[0]['expected'] <= kres[0]['parts'][0]['crit'] * 1.03, True)
        check('the report notes carry the success rate', any('Expected success rate' in x for x in kn), True)
        # ---- debuffs in kill checks count only as often as they land (Zan 2026-12-20)
        dtg = {"def": 2159, "element": "Water", "max_hp": 147195, "res": 50}
        dt = {"content": "dungeon", "target": dtg,
              "units": [{"name": "Galleon", "goal": "tank", "floors": {"ACC": 35}, "acc_skill": 3}, {"name": "Julie", "goal": "damage", "skill": 2}],
              "kill_checks": [{"name": "break", "target": dtg, "attackers": [{"unit": "Julie", "skill": 2}], "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break"}]},
                              {"name": "given", "target": dict(dtg, def_break=True), "attackers": [{"unit": "Julie", "skill": 2}]},
                              {"name": "none", "target": dict(dtg, def_break=False), "attackers": [{"unit": "Julie", "skill": 2}]},
                              {"name": "auto", "target": dtg, "attackers": [{"unit": "Julie", "skill": 2}]}]}
        du, dc_, _, dn_ = T.optimise(dt, T.Account(D), DATA, log=quiet)
        dres = dc_.kill_results[0]; db = dres[0]['debuffs'][0]
        check('Galleon S3 DEF break: 100% rate with skill-ups', db['rate'], 100.0)
        check('at 35+ ACC against 50 RES the resist chance is the 15% floor', db['resist'], 0.15, 1e-9)
        check('DEF break lands 85% of the time', db['chance'], 0.85, 1e-9)
        check('damage with a rolled break sits between no break and a sure break', dres[2]['expected'] < dres[0]['expected'] < dres[1]['expected'], True)
        mix = 0.85 * dres[1]['expected'] + 0.15 * dres[2]['expected']
        check('and matches 85% break + 15% no break', dres[0]['expected'], mix, mix * 0.01)
        # ---- a kill that names no DEF break source gets it from the team (Zan 2026-12-22)
        da = dres[3]['debuffs']
        check('auto DEF break: Galleon S3 is filled in (S1 has no rate in the data)', [(d_['unit'], d_['skill'], d_['auto']) for d_ in da], [('Galleon', 3, True)])
        check('auto DEF break: it lands as often as a named source', da[0]['chance'], db['chance'], 1e-9)
        check('auto DEF break: damage matches the named source', dres[3]['expected'], dres[0]['expected'], dres[0]['expected'] * 0.01)
        check('auto DEF break: the report says it was filled in', any('Kill check auto: no DEF break source was named' in x_ for x_ in dn_), True)
        check('auto DEF break: a break set on the kill is flagged as assumed', dres[1].get('def_break_assumed'), 'set on this kill')
        check('auto DEF break: no break is not flagged', dres[2].get('def_break_assumed'), None)
        check('auto DEF break: the report warns about the assumed break', any('Kill check given: DEF break is ASSUMED' in x_ for x_ in dn_), True)
        # ---- build scores: full DEF unless a break is planned (Zan 2026-12-22)
        bp0 = T.optimise(dict(dt, kill_checks=[dt['kill_checks'][3]]), T.Account(D), DATA, log=quiet)[0]
        bp1 = T.optimise(dict(dt, kill_checks=[dt['kill_checks'][0]]), T.Account(D), DATA, log=quiet)[0]
        jb0 = [u_ for u_ in bp0 if u_.name == 'Julie'][0]; jb1 = [u_ for u_ in bp1 if u_.name == 'Julie'][0]
        check('build scores: no planned break means full DEF', getattr(jb0, 'brk_p', None), None)
        check('build scores: a planned Galleon S3 counts at its landing chance (100% rate, 15% resisted at 35 ACC)', jb1.brk_p, 0.85, 1e-9)
        check('build scores: the planned break raises the score', jb1.result['score'] > 1.5 * jb0.result['score'], True)
        # units in auto pick skills at random (Zan 2026-12-22): a break skill no planned kill names is not counted
        du2, dc2_, _, dn2_ = T.optimise(dict(dt, kill_checks=[dt['kill_checks'][3]]), T.Account(D), DATA, log=quiet)
        dr2 = dc2_.kill_results[0][0]
        check('auto DEF break: an unplanned break skill is not counted', (dr2['debuffs'], dr2.get('def_break_unplanned')), ([], ['Galleon S3']))
        check('auto DEF break: the kill then uses full DEF', dr2['expected'], dres[2]['expected'], dres[2]['expected'] * 0.03)
        check('auto DEF break: the report names the skill left out', any('not counted as DEF break sources: Galleon S3' in x_ for x_ in dn2_), True)
        # ---- debuff odds move by move, with Will on the enemy (Zan 2026-12-20)
        ot = {"content": "siege", "units": [{"name": "Galleon", "goal": "tank", "floors": {"ACC": 45}, "acc_skill": 3}, {"name": "Julie", "goal": "tank"}],
              "debuff_plan": {"enemy": {"res": 40, "immunity": True}, "moves": [{"unit": "Galleon", "skill": 3}, {"unit": "Julie", "skill": 1}, {"unit": "Galleon", "skill": 3}]}}
        ou_, oc, _, on_ = T.optimise(ot, T.Account(D), DATA, log=quiet)
        om = oc.debuff_results['moves']
        check('Will on the enemy: a DEF break before any strip never lands', om[0]['effects'][0]['chance'], 0.0)
        strip = om[1]['effects'][0]
        check('Julie S1 strip: 50% rate x (1 - resist)', strip['chance'], 0.5 * (1 - om[1]['resist']), 1e-9)
        check('immunity left after the strip = 1 - strip chance', om[1]['immunity_left'], 1 - strip['chance'], 1e-9)
        check('DEF break after the strip = 85% x chance immunity is gone', om[2]['effects'][0]['chance'], 0.85 * strip['chance'], 1e-9)
        ot['debuff_plan'] = {"enemy": {"res": 100}}
        oc2 = T.optimise(ot, T.Account(D), DATA, log=quiet)[1]
        g2 = next(m_ for m_ in oc2.debuff_results['moves'] if m_['unit'] == 'Galleon')
        check('no moves listed: each unit\'s highest debuff skill is used', g2['skill'], 3)
        check('100 RES against Galleon: resist = (100 - ACC)%', g2['resist'], max(0.15, (100 - g2['acc']) / 100), 1e-9)
        # From here on the checks are rules (no rune used twice, limits kept, notes present), not pinned values, so they
        # run on the quick search: the suite took 25 minutes on the thorough one.
        _beam_full = T.beam.__defaults__; T.beam.__defaults__ = (200, 40, 8000)
        # ---- several decks from one pool (Temple of Chaos, Zan 2026-12-20)
        kt = {"content": "pve", "target": {"def": 1500, "max_hp": 500000},
              "decks": [{"name": "A", "leader": "Galleon", "target": {"def": 1500, "max_hp": 500000, "element": "Fire"}, "units": [{"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "tank"}]},
                        {"name": "B", "target": {"def": 1500, "max_hp": 500000, "element": "Wind"}, "units": [{"name": "Bernard", "goal": "speed"}]},
                        {"name": "empty", "units": []}]}
        kr_ = T.optimise_decks(kt, T.Account(D), DATA, log=quiet)
        check('decks: empty decks are skipped', [x[0] for x in kr_], ['A', 'B'])
        kids = [r_['id'] for x in kr_ for u_ in x[2] for r_ in u_.result['runes']]
        check('decks: every monster gets six runes', len(kids), 18)
        check('decks: no rune is used twice across decks', len(set(kids)), 18)
        kaid = [a_['id'] for x in kr_ for u_ in x[2] for a_ in u_.result['arts']]
        check('decks: no artifact is used twice across decks', len(set(kaid)), len(kaid))
        check('decks: each deck scores against its own boss element', [x[3].target.get('element') for x in kr_], ['Fire', 'Wind'])
        kt['decks'][1]['units'].append({"name": "Julie", "goal": "damage"})
        try: T.optimise_decks(kt, T.Account(D), DATA, log=quiet); refused = ''
        except SystemExit as e_: refused = str(e_)
        check('decks: a monster in two decks is refused', 'only one deck' in refused, True)
        # ---- trade-back pass (2026-12-20): invariants on an RTA-pool team, where runes are scarce
        xt = {"content": "rta", "pool": "rta", "units": [{"name": "Lushen", "goal": "damage"}, {"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "tank"}]}
        x0 = {u_.name: u_.result['score'] for u_ in T.optimise(dict(xt), T.Account(D), DATA, log=quiet)[0]}
        xu, _, _, xn = T.optimise(dict(xt, trade_back=True), T.Account(D), DATA, log=quiet)
        xids = [r_['id'] for u_ in xu for r_ in u_.result['runes']]
        check('trade-back: no rune is used twice', len(set(xids)), len(xids))
        xa = [a_['id'] for u_ in xu for a_ in u_.result['arts']]
        check('trade-back: no artifact is used twice', len(set(xa)), len(xa))
        check('trade-back: no unit ends more than 5% under its first-pass score', all(u_.result['score'] >= 0.95 * x0[u_.name] - 1e-6 for u_ in xu), True)
        check('trade-back: the summed relative change is not negative', sum(u_.result['score'] / x0[u_.name] - 1 for u_ in xu) >= -1e-9, True)
        check('trade-back: the notes say what happened', any(n_.startswith('Trade-back') for n_ in xn), True)
        # ---- unit "priority" (Zan 2026-12-20): a higher number picks first and counts more in trades
        pt = {"content": "dungeon", "fight_value": False,   # off: teammates' Fight sets would change the scores compared here
              "target": {"def": 1500, "max_hp": 300000, "element": "Dark"}, "units": [{"name": n_, "goal": "damage"} for n_ in ("Julie", "Sabrina", "Liam")]}
        p0 = {u_.name: u_.result['score'] for u_ in T.optimise(json.loads(json.dumps(pt)), T.Account(D), DATA, log=quiet)[0]}
        pt['units'][2]['priority'] = 3
        pu, _, _, pn = T.optimise(pt, T.Account(D), DATA, log=quiet)
        p1 = {u_.name: u_.result['score'] for u_ in pu}
        check('priority: the priority unit scores at least as well as when built last', p1['Liam'] >= p0['Liam'] - 1e-6, True)
        check('priority: units stay in the listed order in the result', [u_.name for u_ in pu], ['Julie', 'Sabrina', 'Liam'])
        check('priority: the notes give the picking order', any(n_.startswith('Priority') and 'Liam (x3), Julie' in n_ for n_ in pn), True)
        pids = [r_['id'] for u_ in pu for r_ in u_.result['runes']]
        check('priority: no rune is used twice', len(set(pids)), len(pids))
        pd = {"content": "dungeon", "fight_value": False, "target": {"def": 1500, "max_hp": 300000, "element": "Dark"}, "decks": [
            {"name": "A", "units": [{"name": "Julie", "goal": "damage"}]}, {"name": "B", "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Liam", "goal": "damage", "priority": 3}]}]}
        pk = T.optimise_decks(pd, T.Account(D), DATA, log=quiet)
        pkids = [r_['id'] for x in pk for u_ in x[2] for r_ in u_.result['runes']]
        check('priority in decks: no rune is used twice', len(set(pkids)), len(pkids))
        check('priority in decks: a later deck\'s priority unit gets the first-pick build', abs([u_ for u_ in pk[1][2] if u_.name == 'Liam'][0].result['score'] - p1['Liam']) < 1e-6 * p1['Liam'] or [u_ for u_ in pk[1][2] if u_.name == 'Liam'][0].result['score'] >= p1['Liam'], True)
        # ---- speed chain + retry (2026-12-22, player feedback: a priority unit at the top of a move order starved the units
        # behind it). The priority unit must keep room above the others' own minimums, so everyone gets a build.
        ct = {"content": "dungeon", "speed_margin": 5, "target": {"def": 1500, "max_hp": 300000, "element": "Dark"}, "turn_order": ["Julie", "Sabrina", "Liam"],
              "units": [{"name": "Julie", "goal": "damage", "priority": 3}, {"name": "Sabrina", "goal": "damage", "speed": {"min": 190}}, {"name": "Liam", "goal": "damage", "speed": {"min": 185}}]}
        cu, _, _, cn = T.optimise(json.loads(json.dumps(ct)), T.Account(D), DATA, log=quiet)
        cs = {u_.name: (u_.result or {}).get('spd') for u_ in cu}
        check('speed chain: every unit behind a priority unit still gets a build', all(v_ for v_ in cs.values()), True)
        check('speed chain: the move order holds with the gap', bool(all(cs.values()) and cs['Julie'] >= cs['Sabrina'] + 5 and cs['Sabrina'] >= cs['Liam'] + 5), True)
        # gap 0 (Zan 2026-12-22): ties are fine outside RTA (slot order), but the leader wins a tie, so 1 more speed in front of it
        cz = json.loads(json.dumps(ct)); cz['speed_margin'] = 0; cz['leader'] = 'Liam'
        zu, _, _, zn = T.optimise(cz, T.Account(D), DATA, log=quiet); zs = {u_.name: (u_.result or {}).get('spd') for u_ in zu}
        check('gap 0: everyone built, ties allowed, the unit before the leader is 1 faster', bool(all(zs.values()) and zs['Julie'] >= zs['Sabrina'] and zs['Sabrina'] >= zs['Liam'] + 1), True)
        check('gap 0: a tie gets a slot-order note', (zs['Julie'] == zs['Sabrina']) == any(n_.startswith('Same speed: put Julie') for n_ in zn), True)
        ct2 = json.loads(json.dumps(ct)); ct2['units'][1]['floors'] = {"ACC": 300}   # no build can reach it
        cu2, _, _, cn2 = T.optimise(ct2, T.Account(D), DATA, log=quiet)
        check('retry: an impossible unit stays without a build, the rest are built', [bool(u_.result) for u_ in cu2], [True, False, True])
        check('retry: the notes say the retry did not help', any(n_.startswith('Build order: building Sabrina first did not') for n_ in cn2), True)
        check('retry: the no-build note names what set the speed window', any('Sabrina: no build' in n_ and 'speed window comes from' in n_ for n_ in cn2), True)
        cids = [r_['id'] for u_ in cu2 if u_.result for r_ in u_.result['runes']]
        check('retry: no rune is used twice after a retry', len(set(cids)), len(cids))
        # ---- real turn order (2026-12-20): "turn_sim" feeds kill checks and debuff odds
        tt = {"content": "dungeon", "leader": "Galleon", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50},
              "units": [{"name": "Bernard", "goal": "speed"}, {"name": "Galleon", "goal": "bruiser"}, {"name": "Julie", "goal": "damage", "skill": 3}],
              "turn_sim": {"enemies": [{"name": "Golem", "spd": 119}]},
              "kill_checks": [{"name": "K", "target": {"def": 1224, "max_hp": 35610, "element": "Water"}, "attackers": [{"unit": "Julie", "skill": 3}], "debuffs": [{"unit": "Galleon", "skill": 3, "effect": "def_break"}]}]}
        tu, tc, _, tn = T.optimise(json.loads(json.dumps(tt)), T.Account(D), DATA, log=quiet)
        tr = tc.turn_results; kr1 = tc.kill_results[0][0]
        check('turn order: twelve moves are simulated', len(tr['moves']), 12)
        check('turn order: Bernard opens', tr['moves'][0]['name'], 'Bernard')
        gi = next(m_['n'] for m_ in tr['moves'] if m_['name'] == 'Galleon'); ji = next(m_['n'] for m_ in tr['moves'] if m_['name'] == 'Julie')
        check('turn order: a debuff used after the hit is not counted', bool(kr1['debuffs'][0].get('late')), gi > ji)
        check('turn order: the kill check says when it finishes', kr1.get('kill_move'), ji)
        check('turn order: no enemy turn before the kill at 119 speed', kr1.get('enemy_first'), None)
        tt['turn_sim'] = {"enemies": [{"name": "Golem", "spd": 900}], "enemy_turn_fails": True}
        tc2 = T.optimise(json.loads(json.dumps(tt)), T.Account(D), DATA, log=quiet)[1]
        check('turn order: a faster enemy is flagged', tc2.kill_results[0][0]['enemy_first']['name'], 'Golem')
        check('turn order: an enemy turn can count as a failed run', tc2.kill_results[1], 0.0)
        tt['turn_sim']['enemy_turn_fails'] = False
        tc3 = T.optimise(json.loads(json.dumps(tt)), T.Account(D), DATA, log=quiet)[1]
        check('turn order: or only be flagged', tc3.kill_results[0][0].get('chance_no_turns'), None)   # the chance itself can still be 0: Galleon's ATK buff now comes after Julie's hit
        del tt['turn_sim']
        tc4 = T.optimise(json.loads(json.dumps(tt)), T.Account(D), DATA, log=quiet)[1]
        check('turn order: without the key nothing is simulated', getattr(tc4, 'turn_results', None), None)
        # ---- team buffs count only when they are up in time (2026-12-20): Frodo's passive gives Increase ATK at the start of his turn
        if any(DATA.get(str(x_['unit_master_id']), {}).get('name') == 'Frodo' for x_ in D['unit_list']):
            def frodo(spd):
                ft = {"content": "dungeon", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50},
                      "units": [{"name": "Frodo", "goal": "speed" if 'min' in spd else "tank", "speed": spd}, {"name": "Julie", "goal": "damage", "skill": 3, "speed": {"min": 200, "max": 260}}],
                      "turn_sim": {"enemies": [{"name": "Golem", "spd": 119}]},
                      "kill_checks": [{"name": "K", "target": {"def": 1224, "max_hp": 35610, "element": "Water"}, "attackers": [{"unit": "Julie", "skill": 3}]}]}
                return T.optimise(ft, T.Account(D), DATA, log=quiet)
            fu, fc, _, fn_ = frodo({"min": 300}); gu, gc, _, gn = frodo({"max": 140})
            check('buff timing: a passive team ATK buff is counted', 'atk_up' in [u_ for u_ in fu if u_.name == 'Julie'][0].result['buffs'], True)
            check('buff timing: nothing is dropped when the buffer moves first', fc.kill_results[0][0]['parts'][0]['buffs_missing'], [])
            check('buff timing: the buff is dropped when the buffer moves after the hit', len(gc.kill_results[0][0]['parts'][0]['buffs_missing']), 1)
            check('buff timing: the hit is weaker without the buff', gc.kill_results[0][0]['expected'] < 0.75 * fc.kill_results[0][0]['expected'], True)
            check('buff timing: the report says so', any('NOT counted' in x_ and 'Increase ATK' in x_ for x_ in gn), True)
        # ---- several sources of one debuff, each counting from the hit after its own move (Zan 2026-12-20: Sabrina / Shaina teams)
        if all(any(DATA.get(str(x_['unit_master_id']), {}).get('name') == n_ for x_ in D['unit_list']) for n_ in ('Sabrina', 'Shaina', 'Talia')):
            def chak(debs, sim=False):
                ct = {"content": "dungeon", "target": {"def": 1500, "max_hp": 120000, "element": "Wind", "res": 50},
                      "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Shaina", "goal": "damage"}, {"name": "Talia", "goal": "damage"}],
                      "kill_checks": [{"name": "K", "attackers": [{"unit": "Sabrina", "skill": 2, "with": []}, {"unit": "Shaina", "skill": 2, "with": []}, {"unit": "Talia", "skill": 3, "with": []}, {"unit": "Sabrina", "skill": 1, "with": []}, {"unit": "Shaina", "skill": 1, "with": []}], "debuffs": debs}]}
                if sim: ct["turn_sim"] = {"enemies": [{"name": "E", "spd": 90}]}
                rr = T.optimise(ct, T.Account(D), DATA, log=quiet); return rr[1].kill_results[0][0], rr[3]
            d1 = [{"unit": "Sabrina", "skill": 2, "effect": "def_break"}]
            d3 = d1 + [{"unit": "Shaina", "skill": 2, "effect": "def_break"}, {"unit": "Sabrina", "skill": 1, "effect": "def_break"}]
            k1, _ = chak(d1); k3, n3 = chak(d3)
            check('debuff sources: five hits are all counted', len(k3['parts']), 5)
            check('debuff sources: a source that is itself a hit counts from the next hit', [d_['from_hit'] for d_ in k3['debuffs']], [2, 3, 5])
            check('debuff sources: a passive makes an attack a source (Shaina, 100% rate)', k3['debuffs'][1]['rate'], 100.0)
            check('debuff sources: more sources mean more damage', k3['expected'] > 1.2 * k1['expected'], True)
            check('debuff sources: the report gives the combined chance', any('3 sources of DEF break' in x_ for x_ in n3), True)
            k4, _ = chak([{"unit": "Shaina", "skill": 1, "effect": "def_break"}])
            check('debuff sources: a per-hit passive source on the last hit still helps its own later hits', bool(k4['debuffs'][0]['late']), False)
            ka, _ = chak([])
            check('auto DEF break: listed hits that break DEF become sources (Sabrina actives, Shaina through the passive)', sorted((d_['unit'], d_['skill']) for d_ in ka['debuffs']), [('Sabrina', 1), ('Sabrina', 2), ('Shaina', 1), ('Shaina', 2)])
            check('auto DEF break: each counts from the hit after it', sorted(d_['from_hit'] for d_ in ka['debuffs']), [2, 3, 5, 6])
            # a unit whose every skill breaks DEF counts even when no plan names its skill (Zan 2026-12-22)
            ct_ = {"content": "dungeon", "target": {"def": 1500, "max_hp": 120000, "element": "Wind", "res": 50},
                   "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Shaina", "goal": "damage"}, {"name": "Talia", "goal": "damage"}],
                   "turn_sim": {"enemies": [{"name": "E", "spd": 90}]}, "kill_checks": [{"name": "K", "attackers": [{"unit": "Talia", "skill": 3}]}]}
            kx = T.optimise(ct_, T.Account(D), DATA, log=quiet)[1].kill_results[0][0]
            check('auto DEF break: units whose every skill breaks DEF count without a planned skill', sorted((d_['unit'], d_['any_skill']) for d_ in kx['debuffs']), [('Sabrina', True), ('Shaina', True)])
            # ---- team-up partners in a planned kill (2026-12-20)
            def tup(at_):
                ct = {"content": "dungeon", "target": {"def": 1500, "max_hp": 60000, "element": "Wind", "res": 50, "def_break": False},
                      "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Shaina", "goal": "damage"}, {"name": "Talia", "goal": "damage"}],
                      "kill_checks": [{"name": "K", "attackers": at_}]}
                rr = T.optimise(ct, T.Account(D), DATA, log=quiet); return rr[1].kill_results[0][0], rr[3]
            t0, _ = tup([{"unit": "Sabrina", "skill": 1, "with": []}]); t1, _ = tup([{"unit": "Sabrina", "skill": 1, "with": [{"unit": "Shaina", "skill": 1}]}])
            t2, n2 = tup([{"unit": "Sabrina", "skill": 1, "with": [{"unit": "Shaina", "skill": 1}, {"unit": "Talia", "skill": 1}], "pulls": 1}])
            check('team-up: the partner adds its hit', t1['expected'] > t0['expected'] and len(t1['parts']) == 2 and t1['parts'][1]['team_up_of'] == 'Sabrina', True)
            check('team-up: one of two partners is pulled half the time each', all(abs(p_['pull_chance'] - 0.5) < 0.03 for p_ in t2['parts'][1:]), True)
            check('team-up: random pulls are judged on the weakest pull', t2['worst']['expected'] <= t2['expected'] and len(t2['worst']['pulled']) == 1 and t2['chance'] == t2['worst']['chance'], True)
            check('team-up: the report says the chance is the worst case', any('WORST case' in x_ for x_ in n2), True)
            k5, _ = chak(d3, True)
            check('debuff sources: with a turn order each source has its own first hit', all(d_['late'] or d_['from_hit'] >= 1 for d_ in k5['debuffs']) and k5.get('error') is None, True)
        # ---- standing calls and measured hits (2026-12-20)
        sc = {"content": "siege", "units": [{"name": "Galleon", "goal": "bruiser"}, {"name": "Julie", "goal": "damage", "skill": 3, "floors": {"CR": 60}}],
              "standing": {"Galleon": {"floors": {"ACC": 60}}, "galleon|siege": {"floors": {"RES": 40}}, "Galleon|rta": {"floors": {"RES": 99}}, "Julie": {"floors": {"CR": 95, "ACC": 20}}}}
        su, _, _, sn = T.optimise(json.loads(json.dumps(sc)), T.Account(D), DATA, log=quiet)
        gf = [u_ for u_ in su if u_.name == 'Galleon'][0].spec['floors']; jf = [u_ for u_ in su if u_.name == 'Julie'][0].spec['floors']
        check('standing calls: the general call and the call for this content are merged', (gf.get('ACC'), gf.get('RES')), (60, 40))
        check('standing calls: the team file wins over the call', (jf.get('CR'), jf.get('ACC')), (60, 20))
        check('standing calls: the report names who got one', any(x_.startswith('Standing calls applied to: Galleon, Julie') for x_ in sn), True)
        j0 = [u_ for u_ in su if u_.name == 'Julie'][0].result['score']
        sc['units'][1]['damage_scale'] = {"3": 1.1}
        su2 = T.optimise(json.loads(json.dumps(sc)), T.Account(D), DATA, log=quiet)[0]
        check('measured hits: damage_scale scales the skill', abs([u_ for u_ in su2 if u_.name == 'Julie'][0].result['score'] / j0 - 1.1) < 0.02, True)
        # ---- Fend Off: the Giants boss counterattacks after the 7th hit (2026-12-20)
        ff = {"content": "dungeon", "target": {"def": 1500, "max_hp": 400000, "element": "Water"},
              "units": [{"name": "Julie", "goal": "damage", "skill": 3}],
              "kill_checks": [{"name": "Boss", "target": {"counter_after_hits": 7}, "attackers": [{"unit": "Julie", "skill": 3}, {"unit": "Julie", "skill": 1}]}]}
        fr = T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet); fk = fr[1].kill_results[0][0]
        check('fend off: every hit of a multi-hit skill is counted', fk['hits'], 8)
        check('fend off: a target still alive at the 7th hit is flagged', fk['counter_chance'] > 0.99 and any('Fend Off' in x_ for x_ in fr[3]), True)
        ff['kill_checks'][0]['target']['max_hp'] = 1000
        check('fend off: no flag when the target dies first', T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['counter_chance'], 0.0)
        # ---- Necropolis Fallen Immortal and Steel Will's shield (2026-12-23)
        ff['kill_checks'][0]['target'] = {"max_hp": 1000, "revive_pct": 50, "max_hp_cut": 30}
        fk = T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[1].kill_results[0][0]
        check('revive: a small boss still dies through its second bar', (fk['chance'], fk['revived'] > 0.99), (1.0, True))
        rk = {}
        for k_, ex_ in (('plain', {}), ('revive', {"revive_pct": 50, "max_hp_cut": 30}), ('shield', {"shield_pct": 10})):
            ff['kill_checks'][0]['target'] = dict({"max_hp": 400000, "def": 1500}, **ex_)
            rk[k_] = T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['chance']
        check('revive and shield never make a kill easier', rk['revive'] <= rk['plain'] and rk['shield'] <= rk['plain'], True)
        # ---- damage taken by element (rift beast Twisted Body) and Sacreon's element switch (2026-12-23)
        je_ = [u_ for u_ in T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[0] if u_.name == 'Julie'][0].m['element']
        ex_ = {}
        for k_, tx_ in (('plain', {}), ('twisted', {"element_taken": {je_: 50}})):
            ff['kill_checks'][0]['target'] = dict({"max_hp": 400000, "def": 1500, "element": None}, **tx_)
            ex_[k_] = T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['expected']
        check('twisted body: +50% damage taken from that element', round(ex_['twisted'] / ex_['plain'], 2), 1.5)
        ff['kill_checks'][0]['target'] = {"max_hp": 400000, "def": 1500, "counter_top": True, "weak_taken_less": 20}
        sk_ = T.optimise(json.loads(json.dumps(ff)), T.Account(D), DATA, log=quiet)[1].kill_results[0][0]
        check('sacreon: the Guardian turns to the element that beats the main attacker', T.ADV.get(sk_.get('counter_element')), je_)
        # ---- Steel Will comes back after every attack unless buff block is on the boss (Zan 2026-12-23)
        sw_ = {"content": "dungeon", "target": {"def": 1500, "max_hp": 400000}, "units": [{"name": "Julie", "goal": "damage", "skill": 3}, {"name": "Megan", "goal": "speed"}],
               "kill_checks": [{"name": "Boss", "target": {"max_hp": 400000, "def": 1500}, "attackers": [{"unit": "Megan", "skill": 2}, {"unit": "Julie", "skill": 3}, {"unit": "Julie", "skill": 1}]}]}
        se_ = {}
        for k_, tx_, db_ in (('plain', {}, None), ('steel', {"steel_will_buffs": 2, "shield_pct": 10}, None),
                             ('block', {"steel_will_buffs": 2, "shield_pct": 10}, [{"unit": "Megan", "skill": 2, "effect": "buff_block"}])):
            t_ = json.loads(json.dumps(sw_)); t_['kill_checks'][0]['target'].update(tx_)
            if db_: t_['kill_checks'][0]['debuffs'] = db_
            se_[k_] = T.optimise(t_, T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['expected']
        check('steel will: without buff block the shield soaks nearly everything', se_['steel'] < 0.2 * se_['plain'], True)
        check('steel will: a buff block from the first attack lets damage through', se_['block'] > 0.6 * se_['plain'], True)
        # ---- upgrade hunt: held grinds ranked by what they gain (2026-12-20)
        hg = T.held_grinds(D)
        check('upgrade hunt: the export\'s grindstones are read', len(hg) > 0 and all(g_ in ('hero', 'legend') for g_ in hg.values()), True)
        uh = {"content": "dungeon", "leader": "Galleon", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50}, "upgrade_hunt": True,
              "units": [{"name": "Bernard", "goal": "speed"}, {"name": "Galleon", "goal": "bruiser"}, {"name": "Julie", "goal": "damage", "skill": 3}],
              "kill_checks": [{"name": "Golem", "target": {"def": 1224, "max_hp": 62000, "element": "Water"}, "attackers": [{"unit": "Julie", "skill": 3}]}]}
        ur = T.optimise(json.loads(json.dumps(uh)), T.Account(D), DATA, log=quiet); up = ur[1].upgrades
        check('upgrade hunt: every listed grind beats the grind on the rune and helps', all(c_['grind_to'] > c_['grind_now'] and (c_['score_gain'] > 0 or c_['rate_gain'] > 0) for c_ in up['items']), True)
        check('upgrade hunt: the builds themselves are left as they were', ur[1].kill_results[1] is not None and all('_u' not in c_ for c_ in up['items']), True)
        check('upgrade hunt: the report has a line for it', any(x_.startswith('Upgrade hunt:') for x_ in ur[3]), True)
        # ---- gems in the upgrade hunt (ranges from Zan 2026-12-20)
        check('gems: ranges are the ones Zan sent', (T.GEM_RANGE['reg']['legend'][8], T.GEM_RANGE['reg']['magic'][1], T.GEM_RANGE['anc']['legend'][2], T.GEM_RANGE['anc']['hero'][10], T.GEM_RANGE['anc']['common'][9], T.GEM_RANGE['reg']['hero'][12]),
              ((7, 10), (130, 220), (9, 15), (5, 10), (1, 4), (6, 9)))
        hgm = T.held_gems(D)
        check('gems: the export\'s gems are read, ancient ones apart', len(hgm) > 0 and {k_[0] for k_ in hgm} <= {'reg', 'anc'} and all(g_ in T.GEM_GRADES for g_ in hgm.values()), True)
        gh = {"content": "dungeon", "leader": "Galleon", "quick": True, "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50}, "upgrade_hunt": True,
              "units": [{"name": n_, "goal": "damage"} for n_ in ("Julie", "Sabrina", "Talia", "Shaina", "Liam", "Raoq")]}
        gr = T.optimise(json.loads(json.dumps(gh)), T.Account(D), DATA, log=quiet); gi = [c_ for c_ in gr[1].upgrades['items'] if c_['kind'] == 'gem']
        rraw = {r_['id']: r_['raw'] for u_ in gr[0] for r_ in u_.result['runes']}
        def gem_ok(c_):
            raw = rraw[c_['rune_id']]; secs = raw['sec_eff']; old = secs[c_['line']]; new_ = [k_ for k_, v_ in T.ST.items() if v_ == c_['stat']][0]
            gemmed = [i_ for i_, s_ in enumerate(secs) if s_[2]]
            return ((not gemmed or gemmed[0] == c_['line']) and new_ != raw['pri_eff'][0] and not (raw.get('prefix_eff') and raw['prefix_eff'][0] == new_)
                    and all(s_[0] != new_ for i_, s_ in enumerate(secs) if i_ != c_['line']) and not (old[0] == 8 and new_ != 8)
                    and not (raw['slot_no'] == 1 and new_ in (5, 6)) and not (raw['slot_no'] == 3 and new_ in (3, 4)) and c_['score_gain'] > 0
                    and (c_['then_grind'] == 0 if c_['same_stat'] else True))
        check('gems: the hunt lists gems on a six-monster team', len(gi) > 0, True)
        check('gems: every listed gem follows the gem rules', all(gem_ok(c_) for c_ in gi), True)
        check('gems: one gem per rune', len({c_['rune_id'] for c_ in gi}) == len(gi), True)
        check('gems: "grinds" leaves gems out', all(c_['kind'] == 'grind' for c_ in T.optimise(dict(json.loads(json.dumps(uh)), upgrade_hunt='grinds', quick=True), T.Account(D), DATA, log=quiet)[1].upgrades['items']), True)
        # ---- threshold on a hit (Zan 2026-12-20: a first AoE must leave the wave under 30% for a second AoE to finish)
        def thr_(lu, hp=60000):
            a_ = {"unit": "Julie", "skill": 3}
            if lu is not None: a_["leave_under"] = lu
            tt = {"content": "dungeon", "leader": "Galleon", "quick": True, "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50},
                  "units": [{"name": "Julie", "goal": "damage", "skill": 3}, {"name": "Shaina", "goal": "damage"}],
                  "kill_checks": [{"name": "k", "target": {"def": 1224, "max_hp": hp, "element": "Water", "res": 50}, "attackers": [a_, {"unit": "Shaina", "skill": 1}, {"unit": "Julie", "skill": 1}, {"unit": "Shaina", "skill": 1}]}]}
            rr = T.optimise(tt, T.Account(D), DATA, log=quiet); return rr[1].kill_results[0][0], rr[3]
        t0_, _ = thr_(None); t100_, _ = thr_(100); tz_, tn_ = thr_(0); tm_, _ = thr_(100 * (1 - t0_['parts'][0]['crit'] / 60000))   # the middle crit roll: about half the runs reach it
        check('threshold: none set leaves the row as before', 'chance_damage_only' not in t0_ and 'leave_under' not in t0_['parts'][0], True)
        check('threshold: 100% of HP never fails a run', abs(t100_['chance'] - t0_['chance']) < 1e-9 and t100_['parts'][0]['leave_chance'], 1.0)
        check('threshold: 0% means the first hit must kill alone', tz_['chance'] <= tz_['parts'][0]['leave_chance'] + 1e-9 and tz_['chance'] <= tz_['chance_damage_only'], True)
        check('threshold: at the typical damage it passes about half the time and can only lower the chance', 0.2 < tm_['parts'][0]['leave_chance'] < 0.8 and tm_['chance'] <= tm_['chance_damage_only'] + 1e-9, True)
        check('threshold: the report explains it', any('must be at or under' in x_ for x_ in tn_), True)
        # ---- raid goal and debuff-scaling damage (Zan 2026-12-20: a raid team is judged on taking the boss to 50%)
        def raid_(**kw):
            tt = {"content": "raid", "quick": True, "target": {"def": 2670, "max_hp": 863400, "res": 30},
                  "units": [{"name": "Kro", "goal": "damage", "skill": 3}, {"name": "Julie", "goal": "damage", "skill": 3}],
                  "kill_checks": [dict({"name": "boss", "target": {"def": 2670, "max_hp": 863400, "res": 30}, "attackers": [{"unit": "Kro", "skill": 3}, {"unit": "Julie", "skill": 3}]}, **kw)]}
            rr = T.optimise(tt, T.Account(D), DATA, log=quiet); return rr[1].kill_results[0][0], rr[3]
        r0_, _ = raid_(); r50_, rn_ = raid_(need_pct=50); r1_, _ = raid_(need_pct=1); rf_, rfn_ = raid_(effects_on_target=4)
        check('raid goal: none set means a kill of the whole HP', (r0_['need'], 'need_pct' in r0_), (863400.0, False))
        check('raid goal: 50% halves what the hits must deal and leaves their damage alone', (r50_['need'], abs(r50_['expected'] - r0_['expected']) < 1e-6, abs(r50_['share'] - r0_['expected'] / 863400) < 1e-9), (431700.0, True, True))
        check('raid goal: a goal the hits clear is met', r1_['chance'] > 0.99 and r0_['chance'] == 0.0, True)
        check('raid goal: the report says it is not a kill', any('not a kill' in x_ for x_ in rn_), True)
        # ---- damage boosters (Zan 2026-12-20: Support Drone, Mirinae, Dr. Matteo, Deborah, Euldong)
        def bo_(extra=(), boss=False, allies=(), **kw):
            tg = {"def": 1224, "max_hp": 900000, "res": 0}
            if boss: tg["boss"] = True
            tt = {"content": "dungeon", "quick": True, "allies": list(allies), "target": tg,
                  "units": [dict({"name": "Julie", "goal": "damage", "skill": 3, "locked": True}, **kw)] + [{"name": n_, "goal": "tank"} for n_ in extra],
                  "kill_checks": [{"name": "k", "target": tg, "attackers": [{"unit": "Julie", "skill": 3}],
                                   "debuffs": ([{"unit": "Galleon", "skill": 3, "effect": "def_break"}] if "Galleon" in extra else [])}]}
            p_ = T.optimise(tt, T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['parts'][0]; return p_['crit'], p_['noncrit']
        b0_ = bo_(); b30_ = bo_(damage_boost=30); be_ = bo_(allies=['Euldong']); bk_ = bo_(extra=['Galleon']); bd_ = bo_(extra=['Galleon', 'Deborah']); bdb_ = bo_(extra=['Galleon', 'Deborah'], boss=True); bkb_ = bo_(extra=['Galleon'], boss=True)
        # ---- other options and pinned builds (Zan 2026-12-21: several loadouts to sift through, and feedback reruns)
        def al_(alts_, units_=None):
            tt = {"content": "rta", "quick": True, "alternatives": alts_, "units": units_ or [{"name": "Galleon", "goal": "bruiser"}, {"name": "Julie", "goal": "damage"}]}
            return T.optimise(tt, T.Account(D), DATA, log=quiet)[0]
        a0_ = al_(False); a1_ = al_(True); ids_ = lambda r_: sorted(x_['id'] for x_ in r_['runes'])
        check('other options: asking for them does not change the chosen builds', [ids_(u_.result) for u_ in a0_] == [ids_(u_.result) for u_ in a1_], True)
        check('other options: off by default', all(not u_.result['alts'] for u_ in a0_), True)
        g_ = a1_[0].result
        check('other options: up to nine, each a different build that scores no higher than the chosen one', 1 <= len(g_['alts']) <= 9 and all(ids_(x_) != ids_(g_) and x_['score'] <= g_['score'] + 1e-6 and len({r_['slot'] for r_ in x_['runes']}) == 6 for x_ in g_['alts']), True)
        used_ = set(ids_(a1_[1].result)) if a1_[1].result else set()
        pin_ = al_(False, [{"name": "Galleon", "goal": "bruiser", "use_runes": ids_(g_['alts'][0])}, {"name": "Julie", "goal": "damage"}])
        check('pinned build: the monster gets exactly the runes it was given, and nobody else takes them', ids_(pin_[0].result) == ids_(g_['alts'][0]) and not (set(ids_(pin_[0].result)) & set(ids_(pin_[1].result))), True)
        # ---- Baleygr S3 hit growth (fitted to the BJR5 guide table: +10% of the first hit per later hit)
        def bj_(g_):
            T.HIT_GROWTH[('Baleygr', 3)] = g_; tg = {"def": 2670, "max_hp": 863400, "res": 30, "boss": True}
            tt = {"content": "raid", "quick": True, "target": tg, "units": [{"name": "Baleygr", "goal": "damage", "skill": 3, "locked": True}],
                  "kill_checks": [{"name": "b", "target": tg, "attackers": [{"unit": "Baleygr", "skill": 3}]}]}
            return T.optimise(tt, T.Account(D), DATA, log=quiet)[1].kill_results[0][0]['parts'][0]['crit']
        bj0_ = bj_(0.0); bj1_ = bj_(0.10)
        check('Baleygr: five hits growing 10% each average 1.2 times the first hit (artifact added damage does not grow)', 1.15 < bj1_ / bj0_ <= 1.2 + 1e-9, True)
        check('Baleygr: the guide table is reproduced (ATK 2750, CD 250 gives a fifth hit of 36,128)', round((2750 + 790 * 1.82) * 1.5 * 4.0 * 1.4 * (1 + (250 + 25 + 30) / 100) * 1000 / (1140 + 3.5 * 2670 * 0.3)), 36128)
        check('boosters: damage_boost 30 is exactly 30% more damage', (round(b30_[0] / b0_[0], 4), round(b30_[1] / b0_[1], 4)), (1.3, 1.3))
        check('boosters: Euldong raises critical hits only', be_[0] > b0_[0] * 1.1 and abs(be_[1] - b0_[1]) < 1e-6, True)
        check('boosters: Deborah makes a DEF break stronger, and less so on a boss', bd_[0] > bdb_[0] > bk_[0] and abs(bkb_[0] - bk_[0]) < 1e-6, True)
        kp0_ = [p_ for p_ in r0_['parts'] if p_['unit'] == 'Kro'][0]; kp4_ = [p_ for p_ in rf_['parts'] if p_['unit'] == 'Kro'][0]; jp4_ = [p_ for p_ in rf_['parts'] if p_['unit'] == 'Julie'][0]
        check('debuff-scaling damage: Kro S3 gains 50% per harmful effect, others are untouched', (round(kp4_['effects_bonus'], 6), jp4_['effects_bonus'], abs(kp4_['expected'] / kp0_['expected'] - 3.0) < 0.05), (3.0, 1.0, True))
        check('debuff-scaling damage: the report names it', any('harmful effects on the target' in x_ for x_ in rfn_), True)
        # ---- new monsters added 2026-12-20 (Starship Commando 5*, Starship Operator 4*)
        check('new monsters: both families are in the data', sorted(DATA[k_]['name'] for k_ in ('36811', '36812', '36813', '36814', '36815', '36911', '36912', '36913', '36914', '36915')),
              sorted(['Hadar', 'Aldebaran', 'Deneb', 'Sirius', 'Thuban', 'Europa', 'Io', 'Arielle', 'Hyperion', 'Charon']))
        check('new monsters: Sirius deals fixed damage from MAX HP', all(T.is_fixed(s_['mult']) if hasattr(T, 'is_fixed') else '(Fixed)' in s_['mult'] for s_ in DATA['36814']['skills'] if s_['slot'] in (2, 3)), True)
        # ---- whole run, wave by wave: bars reset, cooldowns carried, the planned skill must be ready (2026-12-20)
        wv = {"content": "dungeon", "leader": "Galleon", "target": {"def": 1224, "max_hp": 35610, "element": "Water", "res": 50},
              "units": [{"name": "Bernard", "goal": "speed"}, {"name": "Galleon", "goal": "bruiser"}, {"name": "Julie", "goal": "damage", "skill": 3}],
              "turn_sim": {"waves": [{"name": "Wave 1", "enemies": [{"name": "Golem", "spd": 119}]}, {"name": "Wave 2", "enemies": [{"name": "Golem", "spd": 169}]}, {"name": "Wave 3", "enemies": [{"name": "Golem", "spd": 119}]}]},
              "kill_checks": [{"name": "W1", "wave": 1, "target": {"max_hp": 1000}, "attackers": [{"unit": "Julie", "skill": 3}]},
                              {"name": "W2", "wave": 2, "target": {"max_hp": 1000}, "attackers": [{"unit": "Julie", "skill": 3}]},
                              {"name": "W3", "wave": 3, "target": {"max_hp": 1000}, "attackers": [{"unit": "Julie", "skill": 3}]}]}
        wr = T.optimise(json.loads(json.dumps(wv)), T.Account(D), DATA, log=quiet); wk = wr[1].kill_results[0]; ww = wr[1].wave_results
        check('waves: three waves are simulated', sorted(ww), [1, 2, 3])
        check('waves: wave 1 ends at its planned kill', ww[1]['ends_at'], wk[0]['kill_move'])
        check('waves: Julie S3 is still on cooldown when wave 2 starts', ww[2]['cd_start'].get('julie', {}).get(3, 0) > 0, True)
        check('waves: a planned skill on cooldown fails that kill', (wk[0]['chance'] > 0.99, wk[1]['chance'], 'not S3' in (wk[1].get('skill_note') or '')), (True, 0.0, True))
        check('waves: the skill is ready again on wave 3 (Zan: S3 ready on waves 1 and 3)', (wk[2].get('skill_note'), wk[2]['chance'] > 0.99), (None, True))
        check('waves: the simulator starts a skill on cooldown when told to', A.simulate_plan({'units': [{'name': 'X', 'spd': 100, 'cd_start': {2: 1}, 'skills': [{'slot': 1}, {'slot': 2, 'cd': 3}]}], 'turns': 2})[0]['skill'], 1)
        # ---- speed ladder and tiers, trade-back across decks (2026-12-20)
        lt = {"content": "rta", "pool": "rta", "speed_tiers": [{"name": "A", "min_plus": 200}, {"name": "B", "min_plus": 150, "max_plus": 199}, {"name": "C", "min_plus": 90, "max_plus": 149}],
              "units": [{"name": "Bernard", "goal": "speed", "tier": "A"}, {"name": "Galleon", "goal": "tank", "tier": "C"}, {"name": "Lushen", "goal": "damage", "tier": "B"}]}
        lu, lc, _, ln = T.optimise(json.loads(json.dumps(lt)), T.Account(D), DATA, log=quiet)
        lad = lc.speed_ladder; lr = {r_['name']: r_ for r_ in lad['rows']}
        check('speed tiers: each unit lands in the tier it was given', [lr[n_]['tier'] for n_ in ('Bernard', 'Galleon', 'Lushen')], ['A', 'C', 'B'])
        check('speed ladder: rows are sorted by towers-only speed', [r_['speeds'][0] for r_ in lad['rows']], sorted([r_['speeds'][0] for r_ in lad['rows']], reverse=True))
        check('speed ladder: towers-only speed equals the no-lead combat speed', [lr[u_.name]['speeds'][0] for u_ in lu], [u_.result['spd0'] for u_ in lu])
        check('speed ladder: the first case is no speed lead', lad['cases'][0]['label'].startswith('No speed lead'), True)
        check('speed ladder: the report has the ladder note', any(n_.startswith('Speed ladder') for n_ in ln), True)
        try: T.optimise({"content": "rta", "speed_tiers": [{"name": "A", "min_plus": 200}], "units": [{"name": "Bernard", "goal": "speed", "tier": "Z"}]}, T.Account(D), DATA, log=quiet); bad_ = ''
        except SystemExit as e_: bad_ = str(e_)
        check('speed tiers: an unknown tier is refused', 'not in speed_tiers' in bad_, True)
        dd = {"content": "dungeon", "target": {"def": 1500, "max_hp": 300000, "element": "Dark"}, "trade_back": True, "decks": [
            {"name": "A", "units": [{"name": "Julie", "goal": "damage"}]}, {"name": "B", "units": [{"name": "Sabrina", "goal": "damage"}, {"name": "Liam", "goal": "damage"}]}]}
        dq = T.optimise_decks(dd, T.Account(D), DATA, log=quiet)
        dids = [r_['id'] for x in dq for u_ in x[2] for r_ in u_.result['runes']]
        check('trade-back across decks: no rune is used twice', len(set(dids)), len(dids))
        check('trade-back across decks: the notes say what happened', any(n_.startswith('Trade-back across decks') for x in dq for n_ in x[5]), True)
        # ---- optimizer settings (2026-12-20)
        check('settings: defaults leave nothing changed', T.apply_settings(None), {})
        check('settings: a change is reported', T.apply_settings({'BRUISER_CR_FLOOR': 85}), {'BRUISER_CR_FLOOR': 85})
        T.apply_settings(None)
        check('settings: defaults come back', (T.BRUISER_CR_FLOOR, T.RTA_DEF_WEIGHT, T.KILL_SAMPLES), (70, 0.385, 20000))
        for bad_set in ({'NOPE': 1}, {'BRUISER_CR_FLOOR': 500}):
            try: T.apply_settings(bad_set); msg_ = ''
            except SystemExit as e_: msg_ = str(e_)
            check(f'settings: {list(bad_set)[0]} is refused', bool(msg_), True)
        sb = {"content": "siege", "units": [{"name": "Galleon", "goal": "bruiser"}]}
        cr70 = float(np.ravel(T.optimise(json.loads(json.dumps(sb)), T.Account(D), DATA, log=quiet)[0][0].result['stats']['cr'])[0])
        su, _, _, sn = T.optimise(dict(json.loads(json.dumps(sb)), settings={'BRUISER_CR_FLOOR': 90}), T.Account(D), DATA, log=quiet)
        cr90 = float(np.ravel(su[0].result['stats']['cr'])[0])
        check('settings: the bruiser crit floor is met at its default', cr70 >= 70, True)
        check('settings: a raised bruiser crit floor is met', cr90 >= 90, True)
        check('settings: the report lists the changed setting', any(n_.startswith('Settings changed') for n_ in sn), True)
        T.optimise(json.loads(json.dumps(sb)), T.Account(D), DATA, log=quiet)
        check('settings: the next run without settings is back on the defaults', T.CHANGED, {})
        # ---- aura sets from the final builds, boss and immunity damage rules (2026-12-21)
        fa = {"content": "dungeon", "units": [{"name": "Julie", "goal": "damage"}, {"name": "Galleon", "goal": "speed", "min_sets": {"Fight": 2}}, {"name": "Liam", "goal": "damage"}]}
        fu, _, _, fnotes = T.optimise(json.loads(json.dumps(fa)), T.Account(D), DATA, log=quiet)
        prs_ = {u_.name: sum(1 for r_ in u_.result['runes'] if r_['set'] == 19) // 2 for u_ in fu}
        check('final aura: the first monster built gets the Fight sets of the monsters built after it', fu[0].result['ts'][19], sum(prs_.values()) - prs_['Julie'])
        check('final aura: every monster sees everyone else\'s Fight sets', [u_.result['ts'][19] for u_ in fu], [sum(prs_.values()) - prs_[u_.name] for u_ in fu])
        check('final aura: the notes say so', any(n_.startswith('Aura sets are counted from the final builds') for n_ in fnotes), True)
        fu0 = T.optimise(dict(json.loads(json.dumps(fa)), final_aura=False), T.Account(D), DATA, log=quiet)[0]
        check('final aura: switched off, the first monster sees no later sets', fu0[0].result['ts'].get(19, 0), 0)
        check('final aura: it raises the first monster\'s score', fu[0].result['score'] > fu0[0].result['score'], True)
        check('boss rules: the tables name the passives and skills', (T.SELF_BOSS_PASSIVE['Himmel the Hero (Passive)'], T.IMMUNE_BONUS['Touch of Mercy'], 'Reckless Assault' in T.BOSS_MULT), (100, 50, True))
        _acc = T.Account(D); _ownn = {DATA[str(x_['unit_master_id'])]['name'] for x_ in D['unit_list'] if str(x_['unit_master_id']) in DATA}
        for nm_, sk_, want_ in (('Himmel', 1, 2.0), ('Kiel', 1, 2.0), ('Pholus', 1, 1.5), ('Brandia', 3, 1.5), ('Lyn', 3, None)):
            if nm_ not in _ownn: continue
            b0 = {"content": "dungeon", "target": {"def": 1500, "max_hp": 300000}, "units": [{"name": nm_, "goal": "damage", "skill": sk_}]}
            r0 = T.optimise(json.loads(json.dumps(b0)), T.Account(D), DATA, log=quiet)[0][0].result
            b1 = json.loads(json.dumps(b0)); b1['target']['boss'] = True; b1['units'][0]['use_runes'] = [r_['id'] for r_ in r0['runes']]; b1['units'][0]['use_arts'] = [a_['id'] for a_ in r0['arts']]
            r1 = T.optimise(b1, T.Account(D), DATA, log=quiet)[0][0].result
            if want_: check(f'boss rules: {nm_} S{sk_} deals x{want_} to a boss (artifact added damage does not grow)', want_ - 0.02 < r1['score'] / r0['score'] <= want_ + 1e-9, True)
            else: check(f'boss rules: {nm_} S{sk_} deals more to a boss', r1['score'] > r0['score'] * 1.05, True)
            b2 = json.loads(json.dumps(b1)); b2['target'].pop('boss'); b2['target']['immune_inability'] = True
            if nm_ in ('Brandia', 'Lyn'): check(f'boss rules: {nm_} gets the bonus on a stun or sleep immune target too', round(T.optimise(b2, T.Account(D), DATA, log=quiet)[0][0].result['score'] / r1['score'], 3), 1.0)
        # ---- always-on stat bonuses from passives (2026-12-21)
        check('passive stats: the table reads Shaina, Guillaume and second-awakening Spurt', (T.passive_stats({'skills': [{'name': 'Precision (Passive)', 'passive': True}]})['acc'], T.passive_stats({'skills': [{'name': 'Elaborate Plan (Passive)', 'passive': True}]})['cd'], T.passive_stats({'skills': [{'name': 'Spurt (Passive)', 'passive': True, 'c2u': 1565}]})['spd'], T.passive_stats({'skills': [{'name': 'Spurt (Passive)', 'passive': True, 'c2u': 1515}]})['spd']), (25, 100, 25, 15))
        check('passive stats: a skill that is not a passive gives nothing', T.passive_stats({'skills': [{'name': 'Precision (Passive)', 'passive': False}]})['acc'], 0)
        if 'Shaina' in _ownn:
            ps0 = {"content": "dungeon", "units": [{"name": "Shaina", "goal": "damage"}]}
            pr0 = T.optimise(json.loads(json.dumps(ps0)), T.Account(D), DATA, log=quiet)[0][0].result
            ps1 = json.loads(json.dumps(ps0)); ps1['passive_stats'] = False; ps1['units'][0]['use_runes'] = [r_['id'] for r_ in pr0['runes']]; ps1['units'][0]['use_arts'] = [a_['id'] for a_ in pr0['arts']]
            pr1 = T.optimise(ps1, T.Account(D), DATA, log=quiet)[0][0].result
            check('passive stats: Shaina has 25 more Accuracy with her passive counted', round(pr0['stats']['acc'] - pr1['stats']['acc']), 25)
            check('passive stats: her speed and "+" speed are unchanged', (pr0['spd'], pr0['rune_spd'] + pr0['swift_b']), (pr1['spd'], pr1['rune_spd'] + pr1['swift_b']))
            if 'Sabrina' in _ownn:
                tw = T.optimise({"content": "dungeon", "units": [{"name": "Shaina", "goal": "damage"}, {"name": "Sabrina", "goal": "damage"}]}, T.Account(D), DATA, log=quiet)[0]
                tw0 = T.optimise({"content": "dungeon", "passive_stats": False, "units": [{"name": "Shaina", "goal": "damage", "use_runes": [r_['id'] for r_ in tw[0].result['runes']]}, {"name": "Sabrina", "goal": "damage", "use_runes": [r_['id'] for r_ in tw[1].result['runes']]}]}, T.Account(D), DATA, log=quiet)[0]
                check('passive stats: Shaina gives a Boomerang Warrior teammate 25 Accuracy', round(tw[1].result['stats']['acc'] - tw0[1].result['stats']['acc']), 25)
                # ---- Female Warrior (2026-12-23): Sabrina and a Chakram Dancer teammate deal +20% on unbuffed enemies
                fwl = [{"name": "Shaina", "goal": "damage", "use_runes": [r_['id'] for r_ in tw[0].result['runes']], "use_arts": [a_['id'] for a_ in tw[0].result['arts']]}, {"name": "Sabrina", "goal": "damage", "use_runes": [r_['id'] for r_ in tw[1].result['runes']], "use_arts": [a_['id'] for a_ in tw[1].result['arts']]}]
                fw1 = T.optimise({"content": "dungeon", "units": json.loads(json.dumps(fwl))}, T.Account(D), DATA, log=quiet)
                fw0 = T.optimise({"content": "dungeon", "team_passives": False, "units": json.loads(json.dumps(fwl))}, T.Account(D), DATA, log=quiet)
                fwb = T.optimise({"content": "dungeon", "target": {"buffed": True}, "units": json.loads(json.dumps(fwl))}, T.Account(D), DATA, log=quiet)
                check('Female Warrior: Sabrina and Shaina score up to x1.2 on an unbuffed enemy (it adds to artifact damage lines)', [1.08 < a_.result['score'] / b_.result['score'] < 1.205 for a_, b_ in zip(fw1[0], fw0[0])], [True, True])
                check('Female Warrior: not on a buffed enemy', [round(a_.result['score'] / b_.result['score'], 2) for a_, b_ in zip(fwb[0], fw0[0])], [1.0, 1.0])
                check('Female Warrior: the notes say so', any(n_.startswith('Female Warrior counted') for n_ in fw1[1].passive_notes), True)
        if 'Liam' in _ownn:
            # ---- measured Liam S3 (2026-12-24): 1.5 x ATK per hit, DEF ignored fully from 60% lost HP
            lb = {"content": "dungeon", "target": {"def": 2776, "max_hp": 318810, "boss": True, "hp": 0.46, "def_break": True}, "units": [{"name": "Liam", "goal": "damage", "skill": 3}]}
            lr = T.optimise(json.loads(json.dumps(lb)), T.Account(D), DATA, log=quiet)
            lb2 = json.loads(json.dumps(lb)); lb2['measured_hits'] = False; lb2['units'][0]['use_runes'] = [r_['id'] for r_ in lr[0][0].result['runes']]; lb2['units'][0]['use_arts'] = [a_['id'] for a_ in lr[0][0].result['arts']]
            lb3 = json.loads(json.dumps(lb2)); lb3.pop('measured_hits')
            r_on, r_off = T.optimise(lb3, T.Account(D), DATA, log=quiet), T.optimise(lb2, T.Account(D), DATA, log=quiet)
            check('measured Liam S3: scored well under the raw formula on a DEF-broken boss at 46% HP', 0.25 < r_on[0][0].result['score'] / r_off[0][0].result['score'] < 0.75, True)
            check('measured Liam S3: the notes say so', (any('measured Dragons boss hits' in n_ for n_ in r_on[1].passive_notes), any('measured Dragons boss hits' in n_ for n_ in r_off[1].passive_notes)), (True, False))
        T.beam.__defaults__ = _beam_full
else:
    print('(team regression skipped: pass the export path to run it)')

print(f"\n{'ALL PASSED' if not FAILS else str(len(FAILS)) + ' FAILED: ' + '; '.join(FAILS)}")
sys.exit(1 if FAILS else 0)
