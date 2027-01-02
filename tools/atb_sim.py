"""Turn-order simulator with attack bar effects (fills, team boosts, speed buffs, cooldowns, overfill).

Rules (Zan 2026-12-10/11; same model as team_optimizer.simulate, which matches SWGT's tick tables):
- Everyone starts at 0%. Each tick every unit gains tick% x combat SPD (x speed buff, unrounded; dungeons/arena/siege 7%,
  raids 4.5%, RTA 1.5%). When one or more bars reach 100%, the highest bar moves (overfill past 100% is kept, so an
  ally at 104% moves before a unit filled to 100%); ties go to the player's side, then higher SPD, then list order.
  The mover's bar is set to 0, then its skill's effects apply. Then the next tick: one move per tick (after every
  turn everyone gains a tick), so a unit already over 100% still waits for the tick after the current move.
- Fill skills (Teon / Light, Water Garuda / Konamiya "Resurge", Dova S2, Wind Nezuko S3, Wind Vermilion Bird Dancer S3):
  +100% attack bar to the ally with the LOWEST bar, never the user itself. Dova's S2 also speed-buffs that ally.
- Team boosts ("Increase ATB" on all allies, e.g. Bernard S3 30% x skill-ups 1.15 = 34.5%) and self boosts.
- Team speed buff (Bernard S3, 2 turns): +floor(30 x (1 + receiver's SPD UP effect)) + floor(30 x team buff effect) %,
  e.g. Miriam in the team adds 35% effect -> +40%. A buff counts down at the end of each of the receiver's turns, except
  the turn in which it was given to itself.
- Cooldowns: a skill with cooldown N (after "Cooltime Turn -1" skill-ups, max skills assumed) can be used again N own
  turns later (used on turn t, ready on turn t+N).
- Passives that speed-buff the unit itself (Agrius) apply on every one of its turns.
- Checked against the source code of SWGT's Speed Tick Bracket Calculator and of swcalc.cz's speed tuner (2026-12-11): one
  move per tick, highest bar at or above 100% moves, mover's bar to 0, its effects apply, then everyone gains the tick;
  swcalc compares "lowest bar" in whole percent and breaks ties toward the later slot; a speed buff counts down at the
  start of the receiver's turn (same timing as here).
- AI: fill/boost skills are used whenever available (Zan: Garuda always uses S2 when it can, on the lowest-bar ally);
  otherwise the highest-numbered available active skill. Override per unit with "ai": [3, 1] (slots in priority order).
- Chilling's passive: +15 speed for each buff on him (Zan 2027-01-02), before the speed buff multiplies. Counted: speed buff,
  buffs from his own and teammates' skills that always land, and "start_buffs" (Will, Shield). Not counted: stolen buffs.
- Additional Turn (e.g. Talia S2): the unit moves again right away.
- Enemies only race for turns (their skills are not modelled).

Usage:
  python atb_sim.py plan.json [--data team-data.json.gz]
plan.json:
  {"tick": 0.07, "team_buff_effect": {"spd": 0},
   "units": [{"name": "Agrius", "spd": 280, "spd_up_effect": 17}, {"name": "Teon", "spd": 305}, ...],
   "enemies": [{"name": "Boss", "spd": 163}], "turns": 12}
  Unit keys: name (as in the monster data), optional element / awaken, spd (combat SPD, with lead and tower),
  spd_up_effect (artifact Speed Increasing Effect %), ai (skill slot priority), bar (starting attack bar %, default 0),
  start_buffs (buffs up at the start and their turns, e.g. {"Immunity": 1, "Shield": 3}), skills (override: list of
  {"slot", "cd", "fill", "team_atb", "self_atb", "team_spd", "target_spd", "extra_turn"}).
"""
import argparse, gzip, json, math, os, re, sys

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

def buff_pct(base, effect_pct=0, team_pct=0):
    return math.floor(base * (1 + effect_pct / 100) + 1e-9) + math.floor(base * team_pct / 100 + 1e-9)

# buffs a skill gives to one ally: when it also fills a bar, the ally it fills gets them (Teon, Zan 2026-12-24)
ONE_ALLY_BUFF = {'Increase ATK': 'atk_up', 'Increase CRI Rate': 'cr_up', 'Increase CRIT Rate': 'cr_up'}

def skill_effects(s):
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

def find_monster(data, name, element=None, awaken=None):
    c = [m for m in data.values() if isinstance(m, dict) and m.get('name', '').lower() == name.lower()
         and (element is None or m.get('element', '').lower() == element.lower())
         and (awaken is None or m.get('awaken') == awaken)]
    if not c: sys.exit(f'{name}: not in the monster data (check name / element / awaken)')
    # prefer the version with an attack bar skill, then the highest awakening
    c.sort(key=lambda m: (any(skill_effects(s)['fill'] or skill_effects(s)['team_atb'] for s in m['skills']), m.get('awaken') or 0), reverse=True)
    return c[0]

def simulate_plan(plan, data=None, log=None):
    tick = plan.get('tick', 0.07); team_eff = (plan.get('team_buff_effect') or {}).get('spd', 0)
    U = []
    for i, u in enumerate(plan['units']):
        if u.get('skills'):
            sk = [dict(dict(slot=0, name='', cd=0, fill=0, team_atb=0, self_atb=0, team_spd=0, target_spd=0, self_spd=0,
                            extra_turn=False, passive=False), **x) for x in u['skills']]
        else:
            m = find_monster(data, u['name'], u.get('element'), u.get('awaken'))
            sk = [skill_effects(s) for s in m['skills']]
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
        if u['buff'] > 0: v *= 1 + buff_pct(30, u['eff'], team_eff) / 100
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

def report(seq):
    L = []
    for t in seq:
        L.append(f"{t['n']:>2}. {t['name']}" + (f" S{t['skill']} {t['skill_name']}" if t['skill'] else '') + (f" ({t['notes']})" if t['notes'] else ''))
    return '\n'.join(L)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('plan'); ap.add_argument('--data', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'team-data.json.gz'))
    a = ap.parse_args()
    plan = json.load(open(a.plan, encoding='utf-8'))
    data = json.load(gzip.open(a.data, 'rt', encoding='utf-8'))
    print(report(simulate_plan(plan, data)))

if __name__ == '__main__':
    main()
