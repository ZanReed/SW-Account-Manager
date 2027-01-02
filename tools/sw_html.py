#!/usr/bin/env python3
"""Offline HTML reports for the rune review kit: one self-contained file you open in any browser.

sw_review.py calls write_review() and team_optimizer.py calls write_team(); you rarely run this file yourself.
The pages need no internet and load nothing from outside: data, styles and script are all inside the .html.

    rune-review.html   Overview (account standard, verdicts, gaps), Runes (sortable, filterable table and
                       rune cards), Monsters (a page per built monster: builds, stats, artifacts, gem and grind
                       gains), Gems & grinds, Artifacts.
    team-report.html   Turn order, each unit's build (rune cards, artifacts, relic, stats), checks and notes.

Rerun the team page from its JSON (for example after adding kill checks to it):
    python sw_html.py team-report.json [--out team-report.html]

Kill checks: add a "checks" list to team-report.json, one entry per planned kill or requirement:
    {"move": "Turn 1", "unit": "Attacker", "target": "Wave 1 left", "need": 20154, "have": 21012,
     "pass": true, "note": "low roll x0.97 still kills"}
"need" and "have" are numbers (HP and damage, or a stat and its floor); "pass" defaults to have >= need.

Standard library only.
"""
import json, os, sys

SETS = {1: 'Energy', 2: 'Guard', 3: 'Swift', 4: 'Blade', 5: 'Rage', 6: 'Focus', 7: 'Endure', 8: 'Fatal', 10: 'Despair',
        11: 'Vampire', 13: 'Violent', 14: 'Nemesis', 15: 'Will', 16: 'Shield', 17: 'Revenge', 18: 'Destroy', 19: 'Fight',
        20: 'Determination', 21: 'Enhance', 22: 'Accuracy', 23: 'Tolerance', 24: 'Seal', 25: 'Intangible', 99: 'Immemorial'}
ST = {0: '', 1: 'HP', 2: 'HP%', 3: 'ATK', 4: 'ATK%', 5: 'DEF', 6: 'DEF%', 8: 'SPD', 9: 'CR', 10: 'CD', 11: 'RES', 12: 'ACC'}
SUBMAX = {1: 1875, 2: 40, 3: 100, 4: 40, 5: 100, 6: 40, 8: 30, 9: 30, 10: 35, 11: 40, 12: 40}
SCORE_DIV = {2: 40, 4: 40, 6: 40, 12: 40, 11: 40, 8: 30, 9: 30, 10: 35}
DAMAGE_SET_IDS = {5, 4, 8, 3, 11}
ELEM = {1: 'Water', 2: 'Fire', 3: 'Wind', 4: 'Light', 5: 'Dark', 98: 'Intangible'}


def _r1(v):
    return round(float(v), 1)


def rune_card(raw, dd=False, tank=False):
    """Card data for one rune from its SWEX record (works for both scripts). dd: CD counts in full. tank: worn by an
    HP/DEF-scaling unit, so CD counts at half weight whatever the set."""
    r = raw
    anc = r['class'] > 10
    stars = r['class'] - 10 if anc else r['class']
    inn = r['prefix_eff'] if r.get('prefix_eff') and r['prefix_eff'][0] else None
    subs = [[ST.get(s[0], '?'), s[1], (s[3] if len(s) > 3 and s[3] else 0), 1 if s[2] else 0] for s in r['sec_eff']]
    spd = sum(s[1] + (s[3] if len(s) > 3 and s[3] else 0) for s in r['sec_eff'] if s[0] == 8) + (inn[1] if inn and inn[0] == 8 else 0)
    lines = [(s[0], s[1] + (s[3] if len(s) > 3 and s[3] else 0)) for s in r['sec_eff']] + ([(inn[0], inn[1])] if inn else [])
    sc = 0.0
    for st, v in lines:
        if st in SCORE_DIV: sc += v / SCORE_DIV[st]
        elif st == 1: sc += v / 1875 * 0.35
        elif st in (3, 5): sc += v / 100 * 0.35
    ratio = (39 / 42 if (r['pri_eff'][0] == 8 and stars == 5) else 1.0 if stars == 6 else 0.9)
    for st, v in lines:
        w = 0.5 if (st in (1, 3, 5) or (st == 10 and (tank or (r['set_id'] not in DAMAGE_SET_IDS and not dd)))) else 1.0
        ratio += w * v / SUBMAX.get(st, 1e9)
    orig = r['extra'] - 10 if r.get('extra', 0) > 10 else r.get('extra', 0)
    return dict(id=r['rune_id'], set=SETS.get(r['set_id'], str(r['set_id'])), sl=r['slot_no'], main=ST.get(r['pri_eff'][0], '?'),
                mv=r['pri_eff'][1], st=stars, anc=1 if anc else 0, lvl=r['upgrade_curr'], rk=orig,
                q=orig, inn=[ST.get(inn[0], '?'), inn[1]] if inn else None, subs=subs, spd=spd, sc=round(sc * 100),
                e=_r1(ratio / 2.8 * 100))


# ---------------------------------------------------------------- rune review
def review_data(R):
    """Everything the rune review page shows, from a finished sw_review.Review."""
    _S = sys.modules.get(type(R).__module__) or sys.modules.get('sw_review')
    from collections import Counter
    D = R.D
    wi = D.get('wizard_info', {}) or {}
    runes = []
    for x in R.R:
        c = rune_card(x['raw'], x.get('dd'), x.get('tank'))
        c.update(v=x['verdict'], why=x['why'], w=R.where(x), uid=x['owner'], user=R.user.get(x['id']), lk=1 if x['locked'] else 0,
                 e=_r1(x['eff']), em=_r1(x['effmax']), eh=_r1(x['max_hero']), el=_r1(x['max_legend']), ew=_r1(x['with_held']),
                 gs=x['grind_steps'], gem=x['gem'], warn=x['spd_warn'], sc=x['score'])
        runes.append(c)
    by_id = {x['id']: x for x in R.R}
    # monsters: every unit with a saved build or any rune on it
    mons = []
    for uid, u in R.units.items():
        blds = R.builds.get(uid, [])
        if not blds and not u['runes']:
            continue
        m = R.MON.get(u['unit_master_id']) or {}
        builds = []
        srcs = getattr(R, 'build_src', {}).get(uid, [])
        seen = {}
        for k, b in enumerate(blds):   # the same six runes saved in several decks show as one build
            key = frozenset(b)
            src = srcs[k] if k < len(srcs) else 'saved build'
            if key in seen:
                seen[key]['srcs'].append(src); continue
            s = R.stats(uid, b)
            seen[key] = dict(srcs=[src], runes=sorted(b, key=lambda i: R.RAW[i]['slot_no']),
                             stats={k2: (round(v) if k2 in ('HP', 'ATK', 'DEF', 'SPD') else v) for k2, v in s.items() if not k2.startswith('r')})
            builds.append(seen[key])
        for x in builds:
            c = Counter(x.pop('srcs'))
            x['src'] = ', '.join(f'{k} ×{n}' if n > 1 else k for k, n in c.items())
        own = [r['rune_id'] for r in sorted(u['runes'], key=lambda r: r['slot_no'])]
        if not builds:
            s = R.stats(uid, own)
            builds.append(dict(src='equipped now (not saved in any deck or RTA build)', runes=own,
                               stats={k2: (round(v) if k2 in ('HP', 'ATK', 'DEF', 'SPD') else v) for k2, v in s.items() if not k2.startswith('r')}, unsaved=1))
        used_ids = {i for b in blds for i in b}
        gain = sum(by_id[i]['max_legend'] - by_id[i]['eff'] for i in used_ids if i in by_id)
        held = sum(max(0, by_id[i]['with_held'] - by_id[i]['eff']) for i in used_ids if i in by_id)
        arts = sorted({a for a, us in R.art_build_units.items() if uid in us and a in R.ARTS} | {x['rid'] for x in u['artifacts']})
        prof = R.PROF.get(uid)
        pref = None
        if prof:
            W = {i: max(prof['W'][i], prof['W2'][i]) for i in prof['W']}
            keys = [i for i in W if not 300 <= i < 310]
            srt = sorted(keys, key=lambda i: -W[i])
            pref = dict(want=[R.lname(i) for i in srt if W[i] >= 0.65], fine=[R.lname(i) for i in srt if 0.3 <= W[i] < 0.65],
                        avoid=[R.lname(i) for i in keys if W[i] <= 0.15 and i not in (203, 207, 211, 212, 213, 216, 217)],
                        speed=prof['speed'], prim=prof['prim'])
        skills = [[k, v['name'], ', '.join(t for t, f in (('damage', v['dmg']), ('heals', v['heal']), ('debuffs', v['deb']),
                                                         ('bomb', v['bomb']), ('passive', v['passive'])) if f) or 'no damage']
                  for k, v in sorted((m.get('skills') or {}).items())]
        mons.append(dict(uid=uid, name=R.mname(uid), el=ELEM.get(u.get('attribute'), ''), arch=m.get('archetype') or '',
                         cls=u.get('class'), lvl=u.get('unit_level'), fav=1 if uid in R.fav else 0, dd=1 if uid in R.dd_units and uid not in getattr(R, 'tank_units', set()) else 0, tank=1 if uid in getattr(R, 'tank_units', set()) else 0,
                         base=dict(HP=u['con'] * 15, ATK=u['atk'], DEF=u['def'], SPD=u['spd'], CR=u['critical_rate'], CD=u['critical_damage'],
                                   RES=u['resist'], ACC=u['accuracy']),
                         builds=builds, own=own, nrunes=len(u['runes']), inuse=1 if blds else 0, gain=_r1(gain), held=_r1(held),
                         arts=arts, pref=pref, skills=skills))
    GR = {5: 'Legend', 4: 'Hero', 3: 'Rare', 2: 'Magic', 1: 'Normal'}
    MAIN = {100: 'HP', 101: 'ATK', 102: 'DEF'}
    arts = []
    for a in R.ARTS.values():
        used = a['rid'] in R.art_used
        bf = a.get('bestfit')
        arts.append(dict(id=a['rid'], v='IN USE' if used else a.get('verdict', ''), why=a.get('why', '') if not used else 'saved with a full build',
                         w=R.art_where(a), uid=a.get('owner'), kind='Attribute' if a['type'] == 1 else 'Type',
                         eo=(R.ATTR.get(a['attribute']) if a['type'] == 1 else R.STYLE.get(a['unit_style'])) or '',
                         main=MAIN.get(a['pri_effect'][0], ''), mv=a['pri_effect'][1], q=GR.get(a.get('natural_rank'), ''), rk=a.get('rank', 0),
                         lvl=a.get('level', 0), lines=[[R.lname(s[0]), s[1], '' if s[0] in (200, 201, 202) else '%'] for s in a['sec_effects']], qn=a.get('natural_rank', 1), sc=a['zscore'], eff=_r1(a['zeff']),
                         key=round(a.get('key', 0), 1), fit=round(a.get('fit', 0)), bf=bf[0] if bf else '', lk=1 if a.get('locked') else 0))
    ups = [dict(uid=uid, cur=cr, spare=sr, gain=round(g), now=round(cs)) for g, uid, cr, sr, cs in R.UP]
    relics = relic_data(D, R.units, {uid: R.mname(uid) for uid in R.units})
    for m in mons:
        m['relics'] = [x['id'] for x in relics if m['uid'] in x['on']]
    # overview figures (same numbers as summary.md)
    from collections import Counter
    base = R.base
    good = [x for x in R.R if x['verdict'] == 'GOOD SPARE']
    inuse_set, good_set = Counter(x['set'] for x in base), Counter(x['set'] for x in good)
    farm = getattr(sys.modules.get(type(R).__module__), 'FARM_TO_NEED', {'Fight': 150})
    gaps = [dict(set=st, inuse=n, good=good_set[st], per10=_r1(10 * good_set[st] / n), farm=1 if st in farm else 0) for st, n in inuse_set.most_common()]
    extra = [dict(set=st, good=n) for st, n in good_set.items() if st not in inuse_set]
    mains = [dict(sl=sl, main=mn, inuse=n, good=sum(1 for x in good if x['slot'] == sl and x['main'] == mn))
             for (sl, mn), n in sorted(Counter((x['slot'], x['main']) for x in base if x['slot'] in (2, 4, 6)).items())]
    farm_notes = []
    for st, cap in farm.items():
        total = sum(1 for x in R.R if x['set'] == st)
        if total:
            farm_notes.append(f"{st}: {total} owned, {inuse_set[st]} in use. {st} is farmed to exact need, so few spares is normal, not a gap"
                              + (f"; this account is over the ~{cap} excessive maximum, so {st} runes not in use are surplus." if total > cap else '.'))
    P = R.P
    keys = sorted(P)
    std = [dict(sl=s, p10=_r1(P[keys[0]][s]), p25=_r1(P[keys[1]][s]), p50=_r1(P[keys[2]][s]), p75=_r1(P[keys[3]][s]) if len(keys) > 3 else None,
                n=sum(1 for x in base if x['slot'] == s)) for s in range(1, 7)]
    s2 = sorted(R.S2P)
    notes = list(getattr(R, 'data_note', []))
    if R.fallback:
        notes.append('This export has almost no saved decks or RTA builds, so every fully runed monster was counted as in use instead. '
                     'Save your real teams in decks and export again for a sharper review.')
    if R.partial:
        notes.append(f'{R.partial} saved builds were left out because they do not reach 6 runes (a monster with fewer than 6 runes is never really used).')
    ov = dict(wizard=wi.get('wizard_name', ''), level=wi.get('wizard_level', ''), nmon=len(R.units),
              n6=sum(1 for u in R.units.values() if u.get('class') == 6 and u.get('unit_level') == 40),
              nrunes=len(R.R), narts=len(R.ARTS), used=len(R.used), nbuilds=sum(len(v) for v in R.builds.values()), nbuilt=len(R.builds),
              art_used=len(R.art_used), art_stale=len(R.art_stale), std=std,
              s2=[_r1(R.S2P[k]) for k in s2], gaps=gaps, extra=extra, mains=mains, farm=farm_notes, notes=notes,
              lab=[_S.pct_name(_S.LIKELY_SELL_PCT), _S.pct_name(_S.REVIEW_PCT), _S.pct_name(_S.GOOD_SPARE_PCT)] if hasattr(_S, 'pct_name') else ['bottom 10%', 'bottom 25%', 'median'],
              lsm=getattr(_S, 'LIKELY_SELL_MAX_SPEED', 12), changed=[[_S.setting_name(k), k] for k, v in getattr(_S, 'SETTING_KEYS', {}).items() if k in getattr(_S, 'CHANGED', {})],
              cand=sum(1 for x in base if x['eff'] < getattr(_S, 'GEMGRIND_TARGET', 100) and max(x['max_hero'], x['max_legend']) >= getattr(_S, 'GEMGRIND_TARGET', 100)),
              heldgain=sum(1 for x in base if x['with_held'] - x['eff'] >= 3), spdwarn=sum(1 for x in base if x['spd_warn']),
              ndd=len(R.dd_units - getattr(R, 'tank_units', set())), amed=[R.AS['Attribute'][0.5] if 0.5 in R.AS['Attribute'] else None, R.AS['Type'].get(0.5)],
              spares=[list(x) for x in getattr(R, 'spare_counts', [])],
              nups=len(R.UP), nupm=len({u[1] for u in R.UP}))
    return dict(kind='review', ov=ov, runes=runes, mons=mons, arts=arts, ups=ups, relics=relics)


RELIC_FAMILY = {1: 'Conquest', 2: 'Resolute', 3: 'Valiant', 4: 'Timeless', 5: 'Primal', 6: 'Restore'}
RELIC_CODES = {1: ('damage dealt', 'ATK'), 2: ('damage dealt', 'DEF'), 3: ('damage dealt', 'HP'), 4: ('damage taken -', 'ATK'),
               5: ('damage taken -', 'DEF'), 6: ('damage taken -', 'HP'), 7: ('ATK', 'SPD'), 8: ('ATK', 'DEF'), 9: ('ATK', 'HP'),
               10: ('DEF', 'ATK'), 11: ('DEF', 'SPD'), 12: ('DEF', 'HP'), 13: ('HP', 'ATK'), 14: ('HP', 'SPD'), 15: ('HP', 'DEF'),
               16: ('shield/recovery', 'HP')}   # same codes as team_optimizer.RELIC_CODES


def relic_data(D, units, names=None):
    """Every relic once (relics are shared: one relic can sit on many monsters), with the monsters holding it."""
    out, seen = {}, {}
    for r, uid in [(r, None) for r in (D.get('relics') or [])] + [(r, u['unit_id']) for u in units.values() for r in (u.get('relics') or [])]:
        x = seen.get(r['rid'])
        if not x:
            c, thr, pct = (list(r.get('sec_effect') or []) + [0, 0, 0])[:3]
            what = RELIC_CODES.get(c)
            x = seen[r['rid']] = dict(id=r['rid'], lvl=r.get('upgrade_curr', 0), main={100: 'HP', 101: 'ATK', 102: 'DEF'}.get(r['pri_effect'][0], '?'),
                                      mv=r['pri_effect'][1], fam=RELIC_FAMILY.get((c - 1) // 3 + 1, 'Relic') if c else 'Relic', code=c,
                                      eff=(f"-{pct}% damage taken per {thr:,} {what[1]}" if what[0] == 'damage taken -' else f"+{pct}% {what[0]} per {thr:,} {what[1]}") if what else f"effect code {c} (not yet known)",
                                      lk=1 if r.get('locked') else 0, on=[])
        if uid and uid not in x['on']:
            x['on'].append(uid)
            x.setdefault('names', {})[str(uid)] = names.get(uid, '?') if names else '?'
    return sorted(seen.values(), key=lambda x: (-len(x['on']), -x['lvl']))


def rules_data(S=None):
    """The review's current settings, read from sw_review.py (module S), with what each does and how to ask for a change."""
    S = S or sys.modules.get('sw_review')
    g = lambda k, d=None: getattr(S, k, d) if S else d
    pct = lambda v: f"{round(v * 100)}%" if v is not None else '?'
    sets = lambda v: ', '.join(sorted(v)) if v else '?'
    return [
        ['How runes are sorted', [
            ['Good spare line', f"at or above your in-use median ({pct(g('GOOD_SPARE_PCT'))} line) for its slot, or {g('GOOD_SPEED')}+ speed",
             'A spare at least as good as the middle of the runes you actually use counts as a good spare.',
             '"Only call a rune a good spare if it beats my top 25% for its slot." or "Count 15 speed as a good spare."'],
            ['Likely sell line', f"finished, under your bottom {pct(g('LIKELY_SELL_PCT'))} for its slot, and under {g('LIKELY_SELL_MAX_SPEED')} speed",
             'Finished runes worse than nearly everything you use, without the speed to save them.',
             '"Make likely sell the bottom 20%." or "Never suggest selling anything with 8+ speed."'],
            ['Review line', f"under your bottom {pct(g('REVIEW_PCT'))} for its slot with almost no speed", 'Worth a look, not a clear sell.', '"Drop the review group; just give me sell or keep."'],
            ['Your standard comes from your runes in use', 'runes saved in decks, arena and siege defense, RTA builds and favorited World Arena units',
             'Every verdict is relative to your own account, not a universal standard. A rune that is a sell here could be a keeper on a newer account.',
             '"Also count my Giants and Dragons teams as in use." or "Ignore my old arena defense."'],
            ['Monsters with fewer than 6 runes', 'never really used, so their runes are judged as spares', 'Half-runed storage monsters do not set your standard.', '"Treat my Hall of Heroes units as in use even when they have 4 runes."'],
            ['Locked runes', 'a soft keep: flagged "(locked: check)" rather than sold', 'Locks can be out of date, so they are flagged, not trusted blindly.', '"Ignore locks completely." or "Never list a locked rune."'],
        ]],
        ['Always sell', [
            ['Flat main stats', f"slot 2 always; finished slot 4/6 under {g('FLAT_MAIN_MIN_SPEED')} speed", 'Flat HP/ATK/DEF main stats are almost never worth a slot.', '"Keep flat slot 4/6 runes with 20+ speed."'],
            ['Weak sets', f"{sets(g('DEAD'))} under {g('WEAK_SET_MIN_SPEED')} speed", 'Late-game accounts often keep nothing under 24 speed on these sets.', '"Raise the weak-set line to 24 speed."'],
            ['Slot 1/3/5 with no SPD, CR or HP%', 'sold when finished (Rage/Blade/Fatal are judged on damage rolls instead)', 'Odd slots with nothing useful in them.', '"Keep slot 1/3/5 runes with 2+ ACC rolls too."'],
            ['5 star and lower runes', 'always sold', '', '"Keep 5 star Legend runes with 20+ speed for now."'],
        ]],
        ['How efficiency is counted', [
            ['Flat HP, ATK and DEF lines', 'half weight', 'From the efficiency guide: flat stats are worth less than % stats.', '"Count flat ATK at full weight on my Fatal runes."'],
            ['CRIT DMG lines', f"half weight, except on damage sets ({sets(g('DMGSETS', set()) | g('DUALSETS', set()))}) and on main damage dealers; always half on HP/DEF-scaling units (built as bruisers)", 'CD needs CR and scales off other stats, so it is worth less outside damage dealers.', '"Count CD in full on everything." or "Treat my Lushen as a damage dealer."'],
            ['Grindable stats', 'SPD, HP%, ATK%, DEF% are the most valuable lines because they can be ground up', '', '"Value ACC less on my nukers."'],
            ['RES lines', f"weight {g('RES_WEIGHT')}, in full on builds with {g('RES_TARGET')}+ RES and on spares that fit one", 'Resistance pays off at the cap. Short of it, most debuffs still land.', '"Count RES in full on everything."'],
            ['Teams that don\'t want crits', 'CR and CD lines count as zero', 'Haegang with damage over time monsters, and Lamiella with Amber. A monster that also plays in another team keeps its crit value.', ''],
            ['Slot 2 SPD runes', f"{g('SLOT2_NONGRIND_ROLLS')}+ rolls into CR or ACC make a good spare", 'Strong RES rolls count only when the rune fits one of your full RES builds.', '"Ask for 3 rolls."'],
            ['Slow nukers (Lushen)', f"flat ATK is a good gem on ATK damage dealers with {g('FAT_NUKER_CR')}+ crit rate and at most {g('FAT_NUKER_MAX_SPEED')} speed from runes", 'They want crit rate, crit damage and ATK. Speed, HP and DEF do nothing for them.', '"Treat 90 crit rate as the line."'],
            ['Rune score', 'a quick sort key for sell candidates: % stats /40, SPD and CR /30, CD /35, flat stats at 0.35 weight', 'The same idea as the in-game sort, so lists are easy to match in the game.', '"Use plain efficiency instead of rune score to rank sells."'],
        ]],
        ['Sets', [
            ['Reappraisal bases kept', f"Legend {sets(g('REAPP_SETS'))} runes with an {' or '.join(sorted(g('REAPP_INNATES') or []))} innate", 'Weak rolls do not matter on a reapp base; the innate is kept. A SPD innate is never a reapp target.', '"Stop keeping RES innate reapp bases."'],
            ['Sets farmed to exact need', ', '.join(f"{k} (about {v} total is an excessive maximum)" for k, v in (g('FARM_TO_NEED') or {}).items()), 'Having no spares of these is normal, not a gap.', '"I farm Fight to 100 runes; flag anything over that."'],
            ['Second set in PvP', 'Violent plus a complete Will, Nemesis, Destroy, Revenge or Shield', 'On siege bruisers and defenders a complete second set is worth losing some stats. In PvE stats come first.', ''],
            ['Will in RTA', 'core units want Will first', 'Not needed on your fastest Swift monster or on monsters that go second. Supports and strippers can use Nemesis or Revenge.', ''],
            ['Intangible', 'a premium set: weighed against every set, at most one per build', '', ''],
        ]],
        ['Artifacts', [
            ['Built slow', f"under {g('SLOW_UNIT')} SPD a monster is built slow, so speed lines are worth nothing to it", '', '"Treat 170 SPD as slow."'],
            ['Upgrade swaps', f"suggested when a spare fits a monster {g('UPGRADE_MIN_GAIN')}+ points better than what it wears", '', '"Only show swaps worth 20+ points."'],
            ['Spares kept per line', '; '.join(f"{s[2]}: {g(s[0])}" for s in g('SPARE_LINES') or []), 'Counted for each element or type on its own. Better spares go first; the rest are surplus or duplicates. Each element and type can also keep more or fewer.', '"Keep 3 bomb artifacts per element, and 2 fewer of everything on Water."'],
        ]],
    ]


def write_review(R, out, name='rune-review.html'):
    data = review_data(R)
    data['rules'] = rules_data(sys.modules.get(type(R).__module__))
    w = data['ov']['wizard']
    path = os.path.join(out, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(page(f"Rune review{' · ' + w if w else ''}", data))
    return path


# ---------------------------------------------------------------- team report
def art_card_team(a, line_names):
    """Card data for an artifact from team_optimizer's Account.arts entry (raw SWEX record kept under 'raw')."""
    raw = a.get('raw') or {}
    attr = a['type'] == 1
    try:  # same line names as the rune review page
        import sw_review
        line_names = {**line_names, **{k: v[0] for k, v in sw_review.Review.LINES.items()}}
    except Exception:
        pass
    style = {1: 'Attack', 2: 'Defense', 3: 'HP', 4: 'Support', 98: 'Intangible'}
    return dict(id=a['id'], kind='Attribute' if attr else 'Type', eo=ELEM.get(a['attr'], 'Intangible') if attr else style.get(a['style'], 'Intangible'),
                main={100: 'HP', 101: 'ATK', 102: 'DEF'}.get(a['main'], '?'), mv=a['mainval'], lvl=raw.get('level', ''),
                qn=raw.get('natural_rank', 1), q={5: 'Legend', 4: 'Hero', 3: 'Rare', 2: 'Magic', 1: 'Normal'}.get(raw.get('natural_rank'), ''),
                lines=[[line_names.get(k, f'line {k}'), v, '' if k in (200, 201, 202) else '%'] for k, v in a['L'].items()])


def relic_card_team(x, user):
    k = x.get('kind')
    c = x.get('code')
    what = RELIC_CODES.get(c)
    eff = ((f"-{x['pct']}% damage taken per {x['thr']:,} {what[1]}" if what[0] == 'damage taken -' else f"+{x['pct']}% {what[0]} per {x['thr']:,} {what[1]}")
           if what else f"effect code {c} (ignored)") + (' (code guessed)' if k and k[2] == 'guess' else '')
    return dict(id=x['id'], lvl=x['level'], main=(x['main'] or '?').upper(), mv=x['mainval'], fam=RELIC_FAMILY.get((c - 1) // 3 + 1, 'Relic') if c else 'Relic',
                eff=eff, on=None, note=f'Shared relic, also usable by teammates. Chosen for {user}.')



def write_teams(teams, out, name='team-builds.html', title='Team builds'):
    """Several teams in one page, one tab each. teams: team_data() dicts, each with optional "tab" (short tab label), "title",
    "summary" (a line under the title) and "figs" ([[number, label], ...] shown as headline figures)."""
    path = os.path.join(out, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(page(title, dict(kind='team', name=title, teams=teams)))
    return path


def write_team(data, out, name='team-report.html'):
    """data: the dict team_optimizer.team_data() returns (also saved as team-report.json)."""
    path = os.path.join(out, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(page('Team builds' if data.get('teams') else 'Team report · ' + ', '.join(u['name'] for u in data.get('units', [])), data))
    return path


# ---------------------------------------------------------------- page
def page(title, data):
    blob = json.dumps(data, separators=(',', ':'), ensure_ascii=False, default=lambda o: float(o) if hasattr(o, '__float__') else str(o))
    blob = blob.replace('</', '<\\/').replace('<!--', '<\\!--')
    t = title.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    return (HTML.replace('%TITLE%', t).replace('%CSS%', CSS).replace('%JS%', JS).replace('%DATA%', blob))


HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%TITLE%</title>
<style>%CSS%</style></head>
<body>
<header id="top"><div class="bar"><a class="brand" href="#overview" id="brand">Rune review</a><nav id="nav"></nav></div></header>
<main id="app"><p class="loading">Loading the report…</p></main>
<dialog id="dlg"><div id="dlgbody"></div><form method="dialog"><button class="btn" id="dlgclose">Close</button></form></dialog>
<footer class="foot">Made by the Summoners War rune review kit. Opens offline; nothing here is sent anywhere.</footer>
<script type="application/json" id="data">%DATA%</script>
<script>%JS%</script>
</body></html>
"""

CSS = r"""
:root{color-scheme:light dark;
--bg:light-dark(#ffffff,#0f1317);--panel:light-dark(#f3f4f6,#181e24);--panel2:light-dark(#e7e9ed,#222a32);--ink:light-dark(#14181c,#e9edf1);
--mute:light-dark(#5b6570,#9aa6b2);--line:light-dark(#d9dde2,#2b343d);--acc:light-dark(#3451d1,#8fa2ff);--accbg:light-dark(#e8ecff,#1f2747);
--sell:light-dark(#c92a2a,#ff6b6b);--lsell:light-dark(#d9480f,#ff922b);--review:light-dark(#b07800,#fcc419);--keep:light-dark(#5b6570,#a5b0bb);
--good:light-dark(#087f5b,#38d9a9);--use:light-dark(#3451d1,#8fa2ff);--roll:light-dark(#7048e8,#b197fc);
--q5:#f08c00;--q4:#ae3ec9;--q3:#1c7ed6;--q2:#2f9e44;--q1:#868e96;--grind:light-dark(#c2255c,#f783ac);--gem:light-dark(#1971c2,#74c0fc)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
html{scroll-padding-top:72px}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;overflow-x:clip}
a{color:var(--acc)}
header{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line)}
.bar{max-width:1280px;margin:auto;display:flex;align-items:center;gap:20px;padding:0 max(3vw,16px);flex-wrap:wrap}
.brand{font-weight:700;color:var(--ink);text-decoration:none;font-size:17px;padding:12px 0}
nav{display:flex;gap:4px;overflow-x:auto;flex:1}
nav a{flex:none;padding:14px 12px 12px;color:var(--mute);text-decoration:none;border-bottom:3px solid transparent;font-weight:600}
nav a.on{color:var(--ink);border-bottom-color:var(--acc)}
nav a:focus-visible,.btn:focus-visible,select:focus-visible,input:focus-visible,th button:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
main{max-width:1280px;margin:auto;padding:24px max(3vw,16px) 48px}
h1{font-size:clamp(28px,4vw,42px);line-height:1.08;margin:8px 0 10px;letter-spacing:-.01em}
h2{font-size:21px;margin:36px 0 12px}
h3{font-size:16px;margin:20px 0 8px}
.sub{color:var(--mute);margin:0 0 20px;max-width:75ch}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:10px;overflow:hidden;margin:18px 0}
.fig{background:var(--bg);padding:14px 16px;text-decoration:none;color:var(--ink);display:block}
a.fig:hover{background:var(--panel)}
.fig b{display:block;font-size:30px;line-height:1.1;font-variant-numeric:tabular-nums}
.fig span{color:var(--mute);font-size:13px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:28px}
.panel{background:var(--panel);border-radius:10px;padding:16px 18px}
.note{color:var(--mute);font-size:13.5px}
ul.notes{padding-left:18px;color:var(--mute);font-size:14px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12.5px;color:var(--mute);font-weight:600;white-space:nowrap;position:sticky;top:0;background:var(--bg)}
th button{all:unset;cursor:pointer}
th button[data-dir]::after{content:attr(data-dir);margin-left:4px;color:var(--acc)}
td.n,th.n{text-align:right}
tbody tr.click{cursor:pointer}
tbody tr.click:hover{background:var(--panel)}
.small{font-size:13px;color:var(--mute)}
.tools{display:flex;flex-wrap:wrap;gap:10px;align-items:end;margin:6px 0 14px}
.tools label{display:grid;gap:3px;font-size:12.5px;color:var(--mute)}
select,input[type=search]{font:inherit;font-size:16px;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;min-height:42px}
input[type=search]{min-width:220px}
.btn{font:inherit;font-weight:600;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:9px 14px;min-height:42px;cursor:pointer}
.btn.on{background:var(--accbg);border-color:var(--acc);color:var(--acc)}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.seg .btn{border:0;border-radius:0;min-width:42px}
.chip{display:inline-block;font-size:12px;font-weight:700;padding:2px 8px;border-radius:999px;white-space:nowrap;border:1px solid currentColor}
.v-sell{color:var(--sell)}.v-lsell{color:var(--lsell)}.v-review{color:var(--review)}.v-keep{color:var(--keep)}.v-good{color:var(--good)}
.v-use{color:var(--use)}.v-roll{color:var(--roll)}.v-up{color:var(--good)}
.stack{display:flex;height:34px;border-radius:8px;overflow:hidden;margin:10px 0 8px}
.stack a{display:block;height:100%}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:13.5px}
.legend a{color:var(--ink);text-decoration:none}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.std{display:grid;grid-template-columns:56px 1fr 40px;gap:8px 12px;align-items:center;font-size:13.5px}
.track{position:relative;height:22px;background:var(--panel2);border-radius:6px}
.track .rng{position:absolute;top:0;bottom:0;background:var(--accbg);border:1px solid var(--acc);border-radius:6px}
.track .tk{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--acc)}
.track .lab{position:absolute;top:2px;font-size:11.5px;color:var(--mute);transform:translateX(-50%)}
.axis{display:flex;justify-content:space-between;font-size:11.5px;color:var(--mute);margin:4px 52px 0 68px}
.hbar{display:grid;grid-template-columns:minmax(90px,170px) 1fr 70px;gap:6px 12px;align-items:center;font-size:14px}
.hbar .b{height:14px;background:var(--acc);border-radius:4px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,215px),1fr));gap:14px}
.rc{border:1px solid var(--line);border-left:5px solid var(--q1);border-radius:10px;padding:12px 14px;background:var(--bg);cursor:pointer;display:flex;flex-direction:column;gap:6px}
.rc:hover{background:var(--panel)}
.rc.q5{border-left-color:var(--q5)}.rc.q4{border-left-color:var(--q4)}.rc.q3{border-left-color:var(--q3)}.rc.q2{border-left-color:var(--q2)}
.rc .hd{display:flex;align-items:center;gap:10px}
.hex{flex:none;width:34px;height:38px;display:grid;place-items:center;font-weight:800;color:#fff;background:var(--q1);clip-path:polygon(50% 0,100% 25%,100% 75%,50% 100%,0 75%,0 25%)}
.q5 .hex{background:var(--q5)}.q4 .hex{background:var(--q4)}.q3 .hex{background:var(--q3)}.q2 .hex{background:var(--q2)}
.aic{flex:none;width:34px;height:34px;border-radius:50%;display:grid;place-items:center;font-weight:800;color:#fff;background:var(--q1)}
.aic.sq{border-radius:8px;background:var(--panel2);color:var(--ink);border:2px solid var(--q1)}
.q5 .aic.sq{border-color:var(--q5)}.q4 .aic.sq{border-color:var(--q4)}.q3 .aic.sq{border-color:var(--q3)}.q2 .aic.sq{border-color:var(--q2)}
.aic.dm{border-radius:6px;transform:rotate(45deg) scale(.82);background:var(--acc)}.aic.dm span{transform:rotate(-45deg);color:var(--bg)}
.rc.rl{border-left-color:var(--acc);cursor:default}
.rc .ttl{font-weight:700;line-height:1.2}
.rc .ttl small{display:block;font-weight:500;color:var(--mute);font-size:12.5px}
.rc .mn{font-size:19px;font-weight:700}
.rc .inn{font-size:13px;color:var(--mute)}
.rc ul{list-style:none;margin:0;padding:0;font-size:14px;display:grid;gap:1px}
.rc li{display:flex;justify-content:space-between;gap:8px}
.gr{color:var(--grind);font-weight:600}.gm{color:var(--gem);font-size:11.5px;font-weight:700;margin-left:4px}
.rc .ft{display:flex;justify-content:space-between;align-items:center;font-size:12.5px;color:var(--mute);border-top:1px solid var(--line);padding-top:6px;gap:6px;flex-wrap:wrap}
.effs{display:grid;gap:5px;font-size:13px;margin:6px 0}
.effs div{display:grid;grid-template-columns:150px 1fr 52px;gap:8px;align-items:center}
.effs .t{height:10px;background:var(--panel2);border-radius:4px;position:relative;overflow:hidden}
.effs .t i{position:absolute;inset:0 auto 0 0;background:var(--acc);border-radius:4px}
.effs .t .m{position:absolute;top:0;bottom:0;width:2px;background:var(--ink);opacity:.5}
dialog{border:1px solid var(--line);border-radius:14px;background:var(--bg);color:var(--ink);padding:20px;width:min(560px,94vw);max-height:90vh}
dialog::backdrop{background:rgba(0,0,0,.45)}
.mhead{display:flex;flex-wrap:wrap;align-items:baseline;gap:10px 16px}
.el{font-weight:700}.el-Water{color:#1c7ed6}.el-Fire{color:#e8590c}.el-Wind{color:#e0a800}.el-Light{color:#9c8f6e}.el-Dark{color:#9c36b5}
:root .el-Light{color:light-dark(#8d7b3a,#f1e3a8)}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 14px}.tabs a{text-decoration:none;font-size:13.5px}
.statt td,.statt th{padding:5px 8px}
.pill{display:inline-block;background:var(--panel2);border-radius:6px;padding:2px 8px;margin:2px 4px 2px 0;font-size:13px}
.pass{color:var(--good);font-weight:700}.fail{color:var(--sell);font-weight:700}
.order{display:grid;gap:8px}
.order .row{display:grid;grid-template-columns:28px minmax(110px,190px) 1fr 70px;gap:10px;align-items:center}
.order .num{width:28px;height:28px;border-radius:50%;background:var(--acc);color:var(--bg);display:grid;place-items:center;font-weight:800;font-size:14px}
.order .b{height:18px;border-radius:5px;background:var(--acc)}
.more{margin:14px 0}
.loading{color:var(--mute)}
.phone{display:none}.phrow{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:end}
@media(max-width:640px){.phone{display:inline-grid}.desk{display:none}.bar{gap:0 12px}.brand{font-size:15px;padding:10px 0 0}nav{flex-basis:100%}nav a{padding:10px 10px 9px}
 h2{font-size:19px;margin-top:28px}.rc .mn{font-size:17px}.fig b{font-size:24px}.figs{grid-template-columns:repeat(2,minmax(0,1fr))}.fig:last-child:nth-child(odd){grid-column:1/-1}
 .order .row{grid-template-columns:28px minmax(70px,110px) 1fr 58px}.hbar{grid-template-columns:minmax(80px,120px) 1fr 52px}}
.foot{max-width:1280px;margin:auto;padding:16px max(3vw,16px) 32px;color:var(--mute);font-size:12.5px;border-top:1px solid var(--line)}
@media(max-width:640px){table{font-size:13px}.effs div{grid-template-columns:110px 1fr 46px}.axis{margin-left:60px}
 .stk thead{display:none}.stk tr{display:grid;padding-block:8px;border-bottom:1px solid var(--line)}.stk td{display:flow-root;border:0;padding:2px 0;padding-inline-start:8.5em;text-align:start}
 .stk td::before{content:attr(data-l);float:inline-start;width:8em;margin-inline-start:-8.5em;color:var(--mute);font-size:12px}.stk td:empty{display:none}}
@media(prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto!important}}
@media print{header,.tools,.more,dialog{display:none}}
"""

JS = r"""
{
const D = JSON.parse(document.getElementById('data').textContent);
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
const n0 = v => v == null || v === '' ? '' : Math.round(v).toLocaleString();
const n1 = v => v == null || v === '' ? '' : (+v).toFixed(1);
const app = $('#app');
const PHONE = () => window.matchMedia('(max-width: 640px)').matches;

const VG = [['sell','SELL','Sell'],['lsell','LIKELY SELL','Likely sell'],['review','REVIEW','Review'],['keep','KEEP','Keep'],
  ['roll','FINISH ROLLING','Finish rolling'],['good','GOOD SPARE','Good spare'],['up','UPGRADE','Upgrade'],['use','EQUIPPED','Equipped, no saved build'],['use','IN USE','In use']];
const vclass = v => { v = v || ''; for (const [c, p] of VG) if (v.startsWith(p)) return 'v-' + c; return 'v-keep'; };
const vgroup = v => { v = v || ''; if (v.startsWith('LIKELY SELL')) return 'lsell'; if (v.startsWith('SELL')) return 'sell';
  if (v.startsWith('REVIEW')) return 'review'; if (v.startsWith('KEEP')) return 'keep'; if (v.startsWith('GOOD')) return 'good';
  if (v.startsWith('FINISH')) return 'roll'; if (v.startsWith('EQUIPPED')) return 'equip'; if (v.startsWith('IN USE')) return 'use';
  if (v.startsWith('UPGRADE')) return 'up'; if (v.startsWith('SURPLUS')) return 'extra'; return 'other'; };
const chip = v => `<span class="chip ${vclass(v)}">${esc(v)}</span>`;
const GROUPS = {sell:'Sell', lsell:'Likely sell', review:'Review', keep:'Keep', roll:'Finish rolling', good:'Good spare', equip:'Equipped, no saved build', use:'In use', up:'Upgrade', extra:'Surplus: good, but you hold enough'};
const GCOL = {sell:'var(--sell)', lsell:'var(--lsell)', review:'var(--review)', keep:'var(--keep)', roll:'var(--roll)', good:'var(--good)', equip:'var(--panel2)', use:'var(--use)', up:'var(--good)', extra:'var(--keep)'};

const RUNE = {}; (D.runes || []).forEach(r => RUNE[r.id] = r);
const MON = {}; (D.mons || []).forEach(m => MON[m.uid] = m);
const ART = {}; (D.arts || []).forEach(a => ART[a.id] = a);
const mlink = uid => uid && MON[uid] ? `<a href="#monster/${uid}">${esc(MON[uid].name)}</a>` : '';
const stat = (n, v) => n.endsWith('%') || ['CR','CD','RES','ACC'].includes(n) ? `${v}%`.replace('%%','%') : v;

function card(r, o = {}) {
  const subs = r.subs.map(s => `<li><span>${esc(s[0].replace('%',''))}${s[3] ? '<span class="gm">GEM</span>' : ''}</span><span>+${esc(stat(s[0], s[1]))}${s[2] ? ` <span class="gr">+${esc(s[2])}</span>` : ''}</span></li>`).join('');
  const stars = r.st + '★' + (r.anc ? ' ancient' : '');
  return `<div class="rc q${r.rk}" data-rune="${r.id}" tabindex="0">
    <div class="hd"><div class="hex">${r.sl}</div><div class="ttl">${esc(r.set)} +${r.lvl}<small>${esc(stars)} · ${['','Normal','Magic','Rare','Hero','Legend'][r.q] || ''}${r.lk ? ' · locked' : ''}</small></div></div>
    <div class="mn">${esc(r.main.replace('%',''))} ${esc(stat(r.main, r.mv))}</div>
    ${r.inn ? `<div class="inn">Innate ${esc(r.inn[0].replace('%',''))} +${esc(stat(r.inn[0], r.inn[1]))}</div>` : ''}
    <ul>${subs}</ul>
    <div class="ft"><span>Score ${r.sc} · Eff ${n1(r.e)}%${r.el != null ? ` → ${n1(r.el)}%` : ''}</span>${o.verdict !== false && r.v ? chip(r.v) : ''}</div>
  </div>`;
}

function effBars(r) {
  const rows = [['Current', r.e], ['Max (rolls left)', r.em], ['With grinds you hold', r.ew], ['Max Hero', r.eh], ['Max Legend', r.el]].filter(x => x[1] != null);
  const pos = v => Math.max(0, Math.min(100, (v - 40) / (140 - 40) * 100));
  return `<div class="effs">${rows.map(([l, v]) => `<div><span>${l}</span><span class="t"><i style="width:${pos(v)}%"></i><span class="m" style="left:${pos(100)}%"></span></span><b>${n1(v)}%</b></div>`).join('')}</div><p class="small">Bar runs from 40% to 140%; the mark is 100%.</p>`;
}

function runeDialog(id) {
  const r = RUNE[id]; if (!r) return;
  $('#dlgbody').innerHTML = card(r) +
    (r.why ? `<h3>Why</h3><p>${esc(r.why)}</p>` : '') +
    `<p class="small">Where: ${esc(r.w || '')}${r.user ? ' · saved build on ' + mlink(r.user) : ''}${r.uid && r.uid !== r.user ? ' · worn by ' + mlink(r.uid) : ''} · total speed ${r.spd} · rune id ${r.id}</p>` +
    (r.el != null ? `<h3>Efficiency</h3>${effBars(r)}` : '') +
    (r.gs ? `<p><b>Grinds you hold:</b> ${esc(r.gs)}</p>` : '') + (r.gem ? `<p><b>Gem:</b> ${esc(r.gem)}</p>` : '') +
    (r.warn ? `<p class="v-lsell"><b>Speed tune warning:</b> ${esc(r.warn)}</p>` : '');
  if (!$('#dlg').open) $('#dlg').showModal();
}
document.addEventListener('click', e => {
  const go = e.target.closest('[data-go]'); if (go && !e.target.closest('a')) { nav(go.dataset.go); return; }
  const ac = e.target.closest('[data-art]'); if (ac && !e.target.closest('a')) { artDialog(+ac.dataset.art); return; }
  const c = e.target.closest('[data-rune]'); if (c && !e.target.closest('a')) { runeDialog(+c.dataset.rune || c.dataset.rune); return; }
});
document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.dataset && e.target.dataset.rune) runeDialog(+e.target.dataset.rune); });

// generic sortable, paged table
function table(el, cols, rows, o = {}) {
  let key = o.sort || null, dir = o.dir || -1, shown = o.page || 150;
  const draw = () => {
    const c = cols.find(c => c.k === key);
    const val = c ? (c.s || (r => r[c.k])) : null;
    const rs = c ? [...rows].sort((a, b) => { const x = val(a), y = val(b); return (x > y ? 1 : x < y ? -1 : 0) * dir; }) : rows;
    const head = cols.map(c => `<th class="${c.n ? 'n' : ''}"><button data-k="${c.k}" ${c.k === key ? `data-dir="${dir > 0 ? '▲' : '▼'}"` : ''}>${esc(c.l)}</button></th>`).join('');
    const body = rs.slice(0, shown).map(r => `<tr class="${o.click ? 'click' : ''}" ${o.click ? o.click(r) : ''}>${cols.map(c => `<td class="${c.n ? 'n' : ''}" data-l="${esc(c.l)}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join('')}</tr>`).join('');
    const sortSel = `<label class="phone">Sort by <select data-sort>${cols.map(c => `<option value="${c.k}" ${c.k === key ? 'selected' : ''}>${esc(c.l)}</option>`).join('')}</select></label><button class="btn phone" data-flip>${dir > 0 ? 'Low to high' : 'High to low'}</button>`;
    el.innerHTML = `<div class="phrow"><p class="small">${rs.length.toLocaleString()} rows${rs.length > shown ? `, showing ${shown}` : ''}.<span class="desk"> Click a column to sort.</span></p>${sortSel}</div><div class="scroll"><table class="stk"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>` +
      (rs.length > shown ? `<button class="btn more" id="${el.id}-more">Show ${Math.min(300, rs.length - shown)} more</button>` : '');
    el.querySelectorAll('th button').forEach(b => b.onclick = () => { if (key === b.dataset.k) dir = -dir; else { key = b.dataset.k; dir = cols.find(c => c.k === key).n ? -1 : 1; } draw(); });
    const m = el.querySelector('.more'); if (m) m.onclick = () => { shown += 300; draw(); };
    const ss = el.querySelector('[data-sort]'); if (ss) ss.onchange = () => { key = ss.value; dir = cols.find(c => c.k === key).n ? -1 : 1; draw(); };
    const fl = el.querySelector('[data-flip]'); if (fl) fl.onclick = () => { dir = -dir; draw(); };
  };
  draw();
}

const opts = (vals, cur, all = 'All') => `<option value="">${all}</option>` + vals.map(v => `<option ${String(v) === String(cur) ? 'selected' : ''} value="${esc(v)}">${esc(v)}</option>`).join('');
const uniq = a => [...new Set(a)].filter(x => x !== '' && x != null).sort((a, b) => a > b ? 1 : -1);
function qs() { const h = CUR.split('?')[1] || ''; return Object.fromEntries(new URLSearchParams(h)); }
function setq(view, q) { const s = new URLSearchParams(Object.entries(q).filter(([k, v]) => v !== '' && v != null)).toString(); CUR = view + (s ? '?' + s : ''); writeAddr(); }

// ---------------------------------------------------------------- review views
function overview() {
  const o = D.ov, R = D.runes;
  const cnt = g => R.filter(r => vgroup(r.v) === g).length;
  const sells = cnt('sell') + cnt('lsell');
  const order = ['sell','lsell','review','keep','roll','good','equip','use'];
  const tot = R.length;
  const segs = order.map(g => [g, cnt(g)]).filter(x => x[1]);
  const lo = 50, hi = 120, pos = v => Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
  const gm = [...D.mons].filter(m => m.inuse).sort((a, b) => b.gain - a.gain).slice(0, 8);
  const gmax = Math.max(1, ...gm.map(m => m.gain));
  app.innerHTML = `
  <h1>${sells.toLocaleString()} runes look sellable${o.wizard ? ` on ${esc(o.wizard)}` : ''}</h1>
  <p class="sub">Account level ${esc(o.level)} · ${o.nmon} monsters (${o.n6} 6★ level 40) · ${o.nrunes.toLocaleString()} runes · ${o.narts.toLocaleString()} artifacts.
  Every verdict is judged against your own runes in use: ${o.used} runes in ${o.nbuilds} saved builds on ${o.nbuilt} monsters.</p>
  <div class="figs">
    <a class="fig" href="#runes?g=sell"><b class="v-sell">${cnt('sell')}</b><span>Sell</span></a>
    <a class="fig" href="#runes?g=lsell"><b class="v-lsell">${cnt('lsell')}</b><span>Likely sell</span></a>
    <a class="fig" href="#runes?g=review"><b class="v-review">${cnt('review')}</b><span>Review</span></a>
    <a class="fig" href="#runes?g=good"><b class="v-good">${cnt('good')}</b><span>Good spares</span></a>
    <a class="fig" href="#gems?c=1"><b>${o.cand}</b><span>Gem/grind candidates</span></a>
    <a class="fig" href="#artifacts?g=up"><b>${o.nups}</b><span>Artifact upgrades for ${o.nupm} monsters</span></a>
  </div>
  ${D.rules ? `<div class="panel" style="display:flex;gap:12px 20px;flex-wrap:wrap;align-items:center;justify-content:space-between"><span><b>These verdicts follow settings you can change.</b> Every line is arguable. Tell Claude in plain words, for example "make likely sell the bottom 20%", and it reruns the review your way.</span><a class="btn" href="#rules" style="text-decoration:none">See your rules</a></div>` : ''}
  <h2>Where your ${tot.toLocaleString()} runes stand</h2>
  <div class="stack">${segs.map(([g, n]) => `<a href="#runes?g=${g}" title="${GROUPS[g]}: ${n}" style="width:${n / tot * 100}%;background:${GCOL[g]}"></a>`).join('')}</div>
  <div class="legend">${segs.map(([g, n]) => `<a href="#runes?g=${g}"><i style="background:${GCOL[g]}"></i>${GROUPS[g]} <b>${n}</b></a>`).join('')}</div>
  <div class="grid2">
   <section><h2>Your account standard</h2>
    <p class="sub">Efficiency of the runes you use, slot by slot. The band runs from your ${o.lab[0]} to your ${o.lab[2]}; the tick is the ${o.lab[1]}. Spares at or above the ${o.lab[2]} are good spares; finished runes under the ${o.lab[0]} with under ${o.lsm} speed are likely sells.${o.changed.length ? ' <b>' + o.changed.length + ' setting' + (o.changed.length > 1 ? 's are' : ' is') + ' changed from the defaults</b> (see Settings).' : ''}</p>
    <div class="std">${o.std.map(s => `<b>Slot ${s.sl}</b><div class="track"><div class="rng" style="left:${pos(s.p10)}%;width:${pos(s.p50) - pos(s.p10)}%"></div><div class="tk" style="left:${pos(s.p25)}%"></div></div><span class="small">${n0(s.p50)}%</span>`).join('')}</div>
    <div class="axis"><span>${lo}%</span><span>${(lo + hi) / 2}%</span><span>${hi}%</span></div>
    <div class="scroll"><table style="margin-top:14px"><thead><tr><th>Slot</th><th class="n">${cap(o.lab[0])}</th><th class="n">${cap(o.lab[1])}</th><th class="n">${cap(o.lab[2])}</th><th class="n">In use</th></tr></thead>
    <tbody>${o.std.map(s => `<tr><td>${s.sl}</td><td class="n">${n0(s.p10)}%</td><td class="n">${n0(s.p25)}%</td><td class="n">${n0(s.p50)}%</td><td class="n">${s.n}</td></tr>`).join('')}</tbody></table></div>
    <p class="note">Slot 2 SPD runes are judged on their potential with max Legend grinds: ${o.lab[0]} ${n0(o.s2[0])}%, ${o.lab[1]} ${n0(o.s2[1])}%, ${o.lab[2]} ${n0(o.s2[2])}%.</p>
   </section>
   <section><h2>Monsters with the most to gain</h2>
    <p class="sub">Sum of the efficiency each monster's runes gain at Max Legend gems and grinds. Click a name for its page.</p>
    <div class="hbar">${gm.map(m => `<a href="#monster/${m.uid}">${esc(m.name)}</a><div class="b" style="width:${m.gain / gmax * 100}%"></div><span class="small">+${n0(m.gain)}%</span>`).join('')}</div>
    <p class="note">${o.cand} runes are under 100% now but reach 100% at Max Hero or Legend. ${o.heldgain} runes gain 3%+ with grinds you already hold.
    ${o.spdwarn ? `${o.spdwarn} runes sit in 2+ saved builds with a SPD line that could still move: grinding or gemming SPD there changes every one of those speed tunes.` : ''}</p>
   </section>
  </div>
  <h2>Gaps and surplus</h2>
  <p class="sub">Good spares for each set, against the runes of that set you use. A low count per 10 in use is a set to farm or keep more of.</p>
  <div class="grid2"><div class="scroll"><table><thead><tr><th>Set</th><th class="n">In use</th><th class="n">Good spares</th><th>Spares per 10 in use</th></tr></thead><tbody>
   ${o.gaps.map(g => `<tr><td><a href="#runes?set=${encodeURIComponent(g.set)}">${esc(g.set)}</a>${g.farm ? '<div class="small">farmed to exact need: few spares is normal</div>' : ''}</td><td class="n">${g.inuse}</td><td class="n">${g.good}</td>
     <td><div style="display:flex;gap:8px;align-items:center"><div style="height:10px;border-radius:3px;background:${g.farm ? 'var(--keep)' : g.per10 < 2 ? 'var(--lsell)' : 'var(--good)'};width:${Math.min(100, g.per10 * 10)}%"></div><span class="small">${n1(g.per10)}</span></div></td></tr>`).join('')}
   </tbody></table>${o.extra.length ? `<p class="note">Good spares in sets you don't use: ${o.extra.map(e => `${esc(e.set)} (${e.good})`).join(', ')}.</p>` : ''}</div>
   <div><div class="scroll"><table><thead><tr><th>Even-slot main stat</th><th class="n">In use</th><th class="n">Good spares</th></tr></thead><tbody>
   ${o.mains.map(m => `<tr><td><a href="#runes?slot=${m.sl}&main=${encodeURIComponent(m.main)}">Slot ${m.sl} ${esc(m.main)}</a></td><td class="n">${m.inuse}</td><td class="n">${m.good}</td></tr>`).join('')}</tbody></table></div>
   ${o.farm.map(f => `<p class="note">${esc(f)}</p>`).join('')}</div></div>
  ${o.notes.length ? `<h2>Notes on this export</h2><ul class="notes">${o.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}`;
}

function runesView() {
  const q = qs(), R = D.runes;
  if (q.view == null && PHONE()) q.view = 'cards';   // cards read better than a stacked table on a phone
  const sets = uniq(R.map(r => r.set)), mains = uniq(R.map(r => r.main));
  app.innerHTML = `<h1>Runes</h1><p class="sub">Every rune with its verdict. Click a row or card for the full rune, the reason and its efficiency. Disagree with a verdict? Tell Claude why; the <a href="#rules">rules</a> can change.</p>
  <div class="tools">
   <label>Search<input type="search" id="f-q" placeholder="monster, set, reason…" value="${esc(q.q || '')}"></label>
   <label>Verdict<select id="f-g">${opts(Object.keys(GROUPS).filter(g => g !== 'up'), q.g, 'All verdicts').replace(/value="(\w+)">(\w+)</g, (m, v) => `value="${v}">${GROUPS[v]}<`)}</select></label>
   <label>Set<select id="f-set">${opts(sets, q.set, 'All sets')}</select></label>
   <label>Slot<select id="f-slot">${opts([1,2,3,4,5,6], q.slot, 'All slots')}</select></label>
   <label>Main<select id="f-main">${opts(mains, q.main, 'All mains')}</select></label>
   <label>Where<select id="f-w">${opts(['box', 'on a monster'], q.w, 'Anywhere')}</select></label>
   <div class="seg" role="group" aria-label="Layout"><button class="btn ${q.view !== 'cards' ? 'on' : ''}" id="f-tab">Table</button><button class="btn ${q.view === 'cards' ? 'on' : ''}" id="f-card">Cards</button></div>
  </div><div id="out"></div>`;
  const ids = ['q','g','set','slot','main','w'];
  const run = () => {
    const f = Object.fromEntries(ids.map(k => [k, $('#f-' + k).value]));
    f.view = q.view; setq('runes', f);
    const t = f.q.toLowerCase();
    const rs = R.filter(r => (!f.g || vgroup(r.v) === f.g) && (!f.set || r.set === f.set) && (!f.slot || r.sl == f.slot) && (!f.main || r.main === f.main) &&
      (!f.w || (f.w === 'box') === (r.uid == null)) &&
      (!t || `${r.set} ${r.main} ${r.v} ${r.why} ${r.w} ${r.user && MON[r.user] ? MON[r.user].name : ''}`.toLowerCase().includes(t)));
    const out = $('#out');
    if (q.view === 'cards') {
      let shown = 120;
      const draw = () => { out.innerHTML = `<p class="small">${rs.length.toLocaleString()} runes, lowest rune score first</p><div class="cards">${rs.slice().sort((a, b) => a.sc - b.sc).slice(0, shown).map(r => card(r)).join('')}</div>` +
        (rs.length > shown ? `<button class="btn more" id="cm">Show more</button>` : ''); const m = $('#cm'); if (m) m.onclick = () => { shown += 240; draw(); }; };
      draw();
    } else {
      table(out, [
        {k: 'v', l: 'Verdict', f: r => chip(r.v), s: r => ['sell','lsell','review','keep','roll','good','equip','use'].indexOf(vgroup(r.v))},
        {k: 'set', l: 'Rune', f: r => `<b style="white-space:nowrap">${esc(r.set)} ${r.sl} · ${esc(r.main)}</b>${r.anc ? ' <span class="small">ancient</span>' : ''}<div class="small">${r.st}★ +${r.lvl} ${['','Normal','Magic','Rare','Hero','Legend'][r.q] || ''}${r.lk ? ' · locked' : ''}</div>`},
        {k: 'subs', l: 'Substats', f: r => `<span class="small">${(r.inn ? [`<i>${esc(r.inn[0])} ${esc(r.inn[1])}</i>`] : []).concat(r.subs.map(s => `${esc(s[0])} ${esc(s[1])}${s[2] ? `<span class="gr">+${s[2]}</span>` : ''}${s[3] ? '<span class="gm">G</span>' : ''}`)).join(' · ')}</span>`, s: r => r.subs.length},
        {k: 'spd', l: 'SPD', n: 1},
        {k: 'sc', l: 'Score', n: 1},
        {k: 'e', l: 'Eff now', n: 1, f: r => n1(r.e)},
        {k: 'em', l: 'Max', n: 1, f: r => n1(r.em)},
        {k: 'ew', l: 'Held grinds', n: 1, f: r => n1(r.ew)},
        {k: 'el', l: 'Max Legend', n: 1, f: r => n1(r.el)},
        {k: 'w', l: 'Where / why', f: r => `${r.user ? mlink(r.user) : esc(r.w)}<div class="small">${esc(r.why)}</div>`, s: r => r.w},
      ], rs, {sort: q.g ? 'sc' : null, dir: 1, click: r => `data-rune="${r.id}" tabindex="0"`});
    }
  };
  ids.forEach(k => $('#f-' + k).addEventListener(k === 'q' ? 'input' : 'change', run));
  $('#f-tab').onclick = () => { setq('runes', {...qs(), view: 'table'}); runesView(); }; $('#f-card').onclick = () => { setq('runes', {...qs(), view: 'cards'}); runesView(); };
  run();
}

function monstersView() {
  const q = qs();
  app.innerHTML = `<h1>Monsters</h1><p class="sub">Monsters with a saved build, and any others wearing runes. Click one for its builds, stats, artifacts and gem and grind gains.</p>
  <div class="tools"><label>Search<input type="search" id="f-q" placeholder="name or element" value="${esc(q.q || '')}"></label>
  <label>Show<select id="f-s"><option value="">Saved builds only</option><option value="all" ${q.s === 'all' ? 'selected' : ''}>Everyone wearing runes</option></select></label></div><div id="out"></div>`;
  const run = () => {
    const t = $('#f-q').value.toLowerCase(), s = $('#f-s').value; setq('monsters', {q: $('#f-q').value, s});
    const ms = D.mons.filter(m => (s === 'all' || m.inuse) && (!t || `${m.name} ${m.el} ${m.arch}`.toLowerCase().includes(t)));
    table($('#out'), [
      {k: 'name', l: 'Monster', f: m => `<a href="#monster/${m.uid}"><b>${esc(m.name)}</b></a><div class="small"><span class="el el-${esc(m.el)}">${esc(m.el)}</span> ${esc(m.arch)}${m.fav ? ' · favorite' : ''}</div>`},
      {k: 'nb', l: 'Builds', n: 1, s: m => m.inuse ? m.builds.length : 0, f: m => m.inuse ? m.builds.length : '<span class="small">not saved</span>'},
      {k: 'spd', l: 'SPD', n: 1, s: m => m.builds[0].stats.SPD, f: m => n0(m.builds[0].stats.SPD)},
      {k: 'hp', l: 'HP', n: 1, s: m => m.builds[0].stats.HP, f: m => n0(m.builds[0].stats.HP)},
      {k: 'cr', l: 'CR', n: 1, s: m => m.builds[0].stats.CR, f: m => m.builds[0].stats.CR},
      {k: 'cd', l: 'CD', n: 1, s: m => m.builds[0].stats.CD, f: m => m.builds[0].stats.CD},
      {k: 'eff', l: 'Avg eff', n: 1, s: m => avgEff(m), f: m => n1(avgEff(m))},
      {k: 'gain', l: 'Gem/grind gain', n: 1, f: m => m.inuse ? '+' + n0(m.gain) + '%' : ''},
      {k: 'up', l: 'Artifact upgrades', n: 1, s: m => D.ups.filter(u => u.uid === m.uid).length, f: m => D.ups.filter(u => u.uid === m.uid).length || ''},
    ], ms, {sort: 'gain', click: m => `data-go="monster/${m.uid}"`});
  };
  $('#f-q').addEventListener('input', run); $('#f-s').addEventListener('change', run); run();
}
const avgEff = m => { const rs = m.builds[0].runes.map(i => RUNE[i]).filter(Boolean); return rs.length ? rs.reduce((a, r) => a + r.e, 0) / rs.length : 0; };

const ELC = {Water: '#1c7ed6', Fire: '#e8590c', Wind: '#e0a800', Light: '#b9a66b', Dark: '#9c36b5', Intangible: '#868e96'};
function artCard(a, o = {}) {
  const attr = a.kind === 'Attribute';
  const icon = attr ? `<div class="aic" style="background:${ELC[a.eo] || 'var(--q1)'}">${esc((a.eo || '?')[0])}</div>` : `<div class="aic sq">${esc((a.eo || '?')[0])}</div>`;
  return `<div class="rc q${a.qn || 1}" data-art="${a.id}" tabindex="0">
    <div class="hd">${icon}<div class="ttl">${esc(a.eo)} ${attr ? 'attribute' : 'type'} +${a.lvl}<small>${esc(a.q)}${a.lk ? ' · locked' : ''}</small></div></div>
    <div class="mn">${esc(a.main)} +${esc(a.mv)}</div>
    <ul>${a.lines.map(l => `<li><span>${esc(l[0])}</span><span>+${esc(l[1])}${esc(l[2] || '')}</span></li>`).join('')}</ul>
    ${a.sc != null ? `<div class="ft"><span>${a.key != null ? `Key rolls ${n1(a.key)} · ` : ''}Score ${a.sc} · Eff ${n1(a.eff)}% · fit ${a.fit}%</span>${o.verdict === false ? '' : chip(a.v)}</div>` : ''}${a.from ? `<div class="small">from ${esc(a.from)}${a.also ? ' · also in ' + esc(a.also) : ''}</div>` : ''}</div>`;
}
const artLine = a => artCard(a);
function artDialog(id) {
  const a = ART[id]; if (!a) return;
  const ups = D.ups.filter(u => u.spare === id || u.cur === id);
  $('#dlgbody').innerHTML = artCard(a) + (a.why ? `<h3>Why</h3><p>${esc(a.why)}</p>` : '') +
    `<p class="small">Where: ${a.uid && MON[a.uid] ? mlink(a.uid) : esc(a.w)}${a.bf ? ` · best fit ${esc(a.bf)} at ${a.fit}%` : ''} · artifact id ${a.id}</p>` +
    ups.map(u => u.spare === id ? `<p class="v-good"><b>Upgrade for ${mlink(u.uid)}:</b> +${u.gain} fit points over the piece it wears (${u.now}% → ${u.now + u.gain}%).</p>`
                                : `<p><b>${mlink(u.uid)} could swap this</b> for a spare that fits +${u.gain} points better.</p>`).join('');
  if (!$('#dlg').open) $('#dlg').showModal();
}
function relicCard(x) {
  return `<div class="rc rl"><div class="hd"><div class="aic dm"><span>${esc(x.fam[0])}</span></div><div class="ttl">${esc(x.fam)} relic +${x.lvl}<small>${x.lk ? 'locked' : 'relic id ' + x.id}</small></div></div>
    <div class="mn">${esc(x.main)} +${esc(x.mv)}%</div><div>${esc(x.eff)}</div>
    ${!x.on ? '' : x.on.length ? `<div class="small">On ${x.on.length} monster${x.on.length > 1 ? 's' : ''}: ${x.on.map(u => MON[u] ? mlink(u) : esc((x.names || {})[u] || '?')).join(', ')}</div>` : '<div class="small">Not on any monster</div>'}${x.note ? `<div class="small">${esc(x.note)}</div>` : ''}</div>`;
}

function monsterView(uid) {
  const m = MON[uid]; if (!m) { app.innerHTML = '<p>Monster not found.</p>'; return; }
  let bi = +(qs().b || 0); if (!m.builds[bi]) bi = 0;
  const b = m.builds[bi];
  const rs = b.runes.map(i => RUNE[i]).filter(Boolean);
  const S = ['HP','ATK','DEF','SPD','CR','CD','RES','ACC'];
  const ups = D.ups.filter(u => u.uid === uid);
  const gg = rs.filter(r => r.el - r.e >= 1 || r.gs || r.gem).sort((a, b) => (b.el - b.e) - (a.el - a.e));
  const arts = m.arts.map(i => ART[i]).filter(Boolean);
  app.innerHTML = `<p class="small"><a href="#monsters">← Monsters</a></p>
  <div class="mhead"><h1>${esc(m.name)}</h1><span class="el el-${esc(m.el)}">${esc(m.el)}</span><span>${esc(m.arch)}</span><span class="small">${m.cls}★ level ${m.lvl}${m.fav ? ' · favorite' : ''}${m.dd ? ' · main damage dealer (CD counts in full)' : ''}${m.tank ? ' · HP/DEF scaler (CD counts at half weight)' : ''}</span></div>
  ${m.builds.length > 1 ? `<div class="tabs">${m.builds.map((x, i) => `<a class="btn ${i === bi ? 'on' : ''}" href="#monster/${uid}?b=${i}">Build ${i + 1}<span class="small" style="display:block;font-weight:400">${esc(x.src)}</span></a>`).join('')}</div>` : `<p class="sub">${esc(b.src)}</p>`}
  ${b.unsaved ? '<p class="note">These runes are not saved in any deck or RTA build, so the review treats them as spares.</p>' : ''}
  <div class="grid2"><div><h2>Runes</h2><div class="cards">${rs.map(r => card(r)).join('')}</div>
   ${rs.length < 6 ? `<p class="note">Only ${rs.length} runes: a monster with fewer than 6 runes is never really used.</p>` : ''}</div>
   <div><h2>Stats</h2><div class="scroll"><table class="statt"><thead><tr><th>Stat</th><th class="n">Base</th><th class="n">Bonus</th><th class="n">Total</th></tr></thead><tbody>
    ${S.map(k => `<tr><td>${k}</td><td class="n">${n0(m.base[k])}</td><td class="n">+${n0(b.stats[k] - m.base[k])}</td><td class="n"><b>${n0(b.stats[k])}</b></td></tr>`).join('')}</tbody></table></div>
    <p class="note">Base plus runes and set bonuses. Towers, leader skills and buffs are not included.</p>
    ${m.skills.length ? `<h3>Skills</h3>${m.skills.map(s => `<div class="small"><b>S${s[0]} ${esc(s[1])}</b>: ${esc(s[2])}</div>`).join('')}` : ''}
   </div></div>
  ${gg.length ? `<h2>Gems and grinds</h2><div class="scroll"><table class="stk"><thead><tr><th>Rune</th><th class="n">Now</th><th class="n">With held grinds</th><th class="n">Max Hero</th><th class="n">Max Legend</th><th>What to do</th></tr></thead><tbody>
    ${gg.map(r => `<tr class="click" data-rune="${r.id}"><td>${esc(r.set)} ${r.sl} · ${esc(r.main)}</td><td class="n">${n1(r.e)}</td><td class="n">${n1(r.ew)}</td><td class="n">${n1(r.eh)}</td><td class="n"><b>${n1(r.el)}</b></td>
     <td class="small">${esc([r.gs, r.gem].filter(Boolean).join('; ') || 'max grinds/gems only')}${r.warn ? `<div class="v-lsell">${esc(r.warn)}</div>` : ''}</td></tr>`).join('')}</tbody></table></div>` : ''}
  ${(m.relics || []).length ? `<h2>Relic</h2><div class="cards">${m.relics.map(i => D.relics.find(x => x.id === i)).filter(Boolean).map(relicCard).join('')}</div>` : ''}
  <h2>Artifacts</h2>${arts.length ? `<div class="cards">${arts.map(artLine).join('')}</div>` : '<p class="note">No artifacts saved or worn.</p>'}
  ${ups.length ? `<h3>Upgrades from your spares</h3>${ups.map(u => `<div class="grid2" style="align-items:center;margin-bottom:12px"><div>${ART[u.cur] ? artLine(ART[u.cur]) : ''}</div><div><p class="v-good"><b>+${u.gain} fit points</b> (${u.now}% → ${u.now + u.gain}%)</p>${ART[u.spare] ? artLine(ART[u.spare]) : ''}</div></div>`).join('')}` : ''}
  ${m.pref ? `<h3>Artifact lines this monster wants</h3><p class="small">Built ${esc(m.pref.speed)}, scales off ${esc(m.pref.prim)}.</p>
   <p><b>Wants:</b> ${m.pref.want.map(x => `<span class="pill">${esc(x)}</span>`).join('') || 'none'}</p><p><b>Fine:</b> ${m.pref.fine.map(x => `<span class="pill">${esc(x)}</span>`).join('') || 'none'}</p>
   <p class="small"><b>Avoid:</b> ${esc(m.pref.avoid.join(', ') || 'none')}</p>` : ''}`;
}

function gemsView() {
  const q = qs();
  const base = D.runes.filter(r => r.v === 'IN USE');
  app.innerHTML = `<h1>Gems and grinds</h1><p class="sub">Runes in use, by how much efficiency they can still gain. Max Hero and Max Legend raise every grindable line to that grade's max grind and an existing gem to that grade's max gem. "With held grinds" uses the grinds you own, at the middle of their range.</p>
  <div class="tools"><label>Search<input type="search" id="f-q" placeholder="monster or set" value="${esc(q.q || '')}"></label>
  <label>Show<select id="f-c"><option value="">All runes in use</option><option value="1" ${q.c === '1' ? 'selected' : ''}>Candidates: under 100%, 100%+ at max</option><option value="2" ${q.c === '2' ? 'selected' : ''}>Gain 3%+ with grinds you hold</option><option value="3" ${q.c === '3' ? 'selected' : ''}>Gem advice only</option><option value="4" ${q.c === '4' ? 'selected' : ''}>Speed tune warnings</option></select></label></div><div id="out"></div>`;
  const run = () => {
    const t = $('#f-q').value.toLowerCase(), c = $('#f-c').value; setq('gems', {q: $('#f-q').value, c});
    const rs = base.filter(r => (!c || (c === '1' && r.e < 100 && Math.max(r.eh, r.el) >= 100) || (c === '2' && r.ew - r.e >= 3) || (c === '3' && r.gem) || (c === '4' && r.warn)) &&
      (!t || `${MON[r.user] ? MON[r.user].name : ''} ${r.set}`.toLowerCase().includes(t)));
    table($('#out'), [
      {k: 'user', l: 'Monster', f: r => mlink(r.user), s: r => MON[r.user] ? MON[r.user].name : ''},
      {k: 'set', l: 'Rune', f: r => `${esc(r.set)} ${r.sl} · ${esc(r.main)}${r.anc ? ' · anc' : ''}`},
      {k: 'e', l: 'Now', n: 1, f: r => n1(r.e)}, {k: 'ew', l: 'Held grinds', n: 1, f: r => n1(r.ew)},
      {k: 'eh', l: 'Max Hero', n: 1, f: r => n1(r.eh)}, {k: 'el', l: 'Max Legend', n: 1, f: r => `<b>${n1(r.el)}</b>`},
      {k: 'gain', l: 'Gain', n: 1, s: r => r.el - r.e, f: r => '+' + n1(r.el - r.e)},
      {k: 'gs', l: 'What to do', f: r => `<span class="small">${esc([r.gs, r.gem].filter(Boolean).join('; '))}</span>${r.warn ? `<div class="small v-lsell">${esc(r.warn)}</div>` : ''}`},
    ], rs, {sort: c === '2' ? 'ew' : 'gain', click: r => `data-rune="${r.id}" tabindex="0"`});
  };
  $('#f-q').addEventListener('input', run); $('#f-c').addEventListener('change', run); run();
}

// how many spares each setting kept and dropped, so the numbers can be tuned
function sparesBox() {
  const S = (D.ov.spares || []).filter(s => s[4] || s[5] || s[6]); if (!S.length) return '';
  const part = (line, head, num) => { const rows = S.filter(s => s[3] === line); return !rows.length ? '' : `<div class="scroll"><table><thead><tr><th>${head}</th><th class="n">${num}</th><th class="n">Kept</th><th class="n">Surplus</th><th class="n">Duplicate</th></tr></thead><tbody>
    ${rows.map(s => `<tr><td>${esc(s[1])}</td><td class="n">${line ? s[2] : s[2] ? (s[2] > 0 ? '+' : '') + s[2] : 'same'}</td><td class="n">${s[4]}</td><td class="n">${s[5]}</td><td class="n">${s[6]}</td></tr>`).join('')}</tbody></table></div>`; };
  return `<details style="margin:0 0 14px"><summary style="cursor:pointer;padding:8px 0;font-weight:600">How many spares are kept per line</summary>
    <p class="small">Each artifact counts at its best line. Duplicates are likely sells. Artifacts to sell for other reasons are left out. The numbers are settings: change them in the Team builder under "Artifact spares to keep", or ask Claude.</p>
    ${part(true, 'Line', 'Keep per line')}${part(false, 'Element or type', 'More or fewer')}</details>`;
}

function artifactsView() {
  const q = qs();
  const A = D.arts;
  app.innerHTML = `<h1>Artifacts</h1><p class="sub">Spare artifacts with a verdict, judged by the rolls in the lines your monsters really want. One roll is the top of a single roll; efficiency and grade don't decide it. In-use ${esc(D.ov.lab[2])} score: attribute ${esc(D.ov.amed[0])}, type ${esc(D.ov.amed[1])}.</p>
  <div class="tools"><label>Search<input type="search" id="f-q" placeholder="line, monster…" value="${esc(q.q || '')}"></label>
  <label>Verdict<select id="f-g"><option value="">All spares</option>${['sell','lsell','review','extra','keep','good','up','use'].map(g => `<option value="${g}" ${q.g === g ? 'selected' : ''}>${GROUPS[g]}</option>`).join('')}</select></label>
  <label>Kind<select id="f-k">${opts(['Attribute','Type'], q.k, 'Both kinds')}</select></label>
  <label>Element / type<select id="f-e">${opts(uniq(A.map(a => a.eo)), q.e, 'Any')}</select></label>
  <div class="seg" role="group" aria-label="Layout"><button class="btn ${q.view !== 'table' ? 'on' : ''}" id="f-card">Cards</button><button class="btn ${q.view === 'table' ? 'on' : ''}" id="f-tab">Table</button></div></div>${sparesBox()}<div id="out"></div>`;
  const run = () => {
    const f = {q: $('#f-q').value, g: $('#f-g').value, k: $('#f-k').value, e: $('#f-e').value, view: q.view}; setq('artifacts', f);
    const t = f.q.toLowerCase();
    const as = A.filter(a => (f.g ? vgroup(a.v) === f.g : a.v !== 'IN USE') && (!f.k || a.kind === f.k) && (!f.e || a.eo === f.e) &&
      (!t || `${a.v} ${a.why} ${a.w} ${a.bf} ${a.lines.map(l => l[0]).join(' ')}`.toLowerCase().includes(t)));
    if (q.view !== 'table') {
      const good = f.g === 'good' || f.g === 'up' || f.g === 'use';
      const srt = as.slice().sort((a, b) => (good ? -1 : 1) * (a.key - b.key || a.sc - b.sc));
      let shown = 120;
      const draw = () => { $('#out').innerHTML = `<p class="small">${as.length.toLocaleString()} artifacts, ${good ? 'highest' : 'lowest'} rolls in a key line first. Click one for the reason and any upgrade it gives.</p><div class="cards">${srt.slice(0, shown).map(a => artCard(a)).join('')}</div>` +
        (as.length > shown ? `<button class="btn more" id="am">Show more</button>` : ''); const m = $('#am'); if (m) m.onclick = () => { shown += 240; draw(); }; };
      draw(); return;
    }
    table($('#out'), [
      {k: 'v', l: 'Verdict', f: a => chip(a.v), s: a => ['sell','lsell','review','extra','keep','good','up','use'].indexOf(vgroup(a.v))},
      {k: 'eo', l: 'Artifact', f: a => `<b>${esc(a.eo)}</b> ${esc(a.kind)} · ${esc(a.main)}<div class="small">${esc(a.q)} +${a.lvl}${a.lk ? ' · locked' : ''}</div>`},
      {k: 'lines', l: 'Lines', f: a => `<span class="small">${a.lines.map(l => `${esc(l[0])} ${esc(l[1])}`).join(' · ')}</span>`, s: a => a.lines.length},
      {k: 'key', l: 'Key rolls', n: 1, f: a => n1(a.key)}, {k: 'sc', l: 'Score', n: 1}, {k: 'eff', l: 'Eff', n: 1, f: a => n1(a.eff)}, {k: 'fit', l: 'Best fit', n: 1, f: a => `${a.fit}%<div class="small">${esc(a.bf)}</div>`},
      {k: 'w', l: 'Where / why', f: a => `${a.uid && MON[a.uid] ? mlink(a.uid) : esc(a.w)}<div class="small">${esc(a.why)}</div>`},
    ], as, {sort: 'key', dir: f.g === 'good' || f.g === 'up' ? -1 : 1, click: a => `data-art="${a.id}" tabindex="0"`});
  };
  ['q','g','k','e'].forEach(k => $('#f-' + k).addEventListener(k === 'q' ? 'input' : 'change', run));
  $('#f-tab').onclick = () => { setq('artifacts', {...qs(), view: 'table'}); artifactsView(); }; $('#f-card').onclick = () => { setq('artifacts', {...qs(), view: ''}); artifactsView(); };
  run();
}

function relicsView() {
  const R = D.relics || [];
  app.innerHTML = `<h1>Relics</h1><p class="sub">Every relic you own. Relics are shared, so one relic can sit on several monsters at once. Most worn first.</p>
  ${R.length ? `<div class="cards">${R.map(relicCard).join('')}</div>` : '<p class="note">This export has no relics.</p>'}`;
}

function rulesView() {
  const R = D.rules || [];
  app.innerHTML = `<h1>These are your rules, not fixed ones</h1>
  <p class="sub">Every verdict on this page comes from a set of settings. They are reasonable defaults built from rune guides and experienced players, but each one is arguable, and the right answer depends on your account, the content you play and your own taste. You can change any of them by telling Claude in plain words. You don't need to edit code or know how it works.</p>
  <div class="grid2">
   <div class="panel"><h3 style="margin-top:0">What you can ask for</h3><ul class="notes" style="color:var(--ink)">
    <li><b>Change a setting.</b> "Make likely sell the bottom 20%." Claude updates the review and your project instructions, then runs it again.</li>
    <li><b>Ask why.</b> "Why is this Violent slot 4 a likely sell?" Every verdict has a reason, and Claude can walk you through it.</li>
    <li><b>Disagree.</b> "I use that rune on my Lushen; keep it." Claude can save the rule so the next review remembers.</li>
    <li><b>Teach it.</b> Paste a guide, a video summary or a rule a strong player gave you. Claude can turn it into a setting.</li>
    <li><b>Tell it about you.</b> "I mostly play RTA" or "I'm building a Giants B12 team" changes what matters.</li>
    <li><b>Ask for a different view.</b> "Show me only Swift runes with 20+ speed I could sell", or "make a page for my siege defenses".</li>
   </ul></div>
   <div class="panel"><h3 style="margin-top:0">Good to know</h3><ul class="notes" style="color:var(--ink)">
    <li>Claude can be wrong. If a verdict looks off, say so: you know your account better than any formula.</li>
    <li>Changes stick only if Claude saves them to your project instructions. Ask "save that as a rule" to be sure.</li>
    <li>Nothing is sold for you. This page only suggests; you decide in the game.</li>
    <li>Your account standard comes from the runes you have saved in decks and RTA builds. Save your real teams in decks before exporting, and the review gets sharper.</li>
   </ul></div>
  </div>
  ${R.map(([grp, rows]) => `<h2>${esc(grp)}</h2><div class="scroll"><table class="stk"><thead><tr><th>Setting</th><th>Now</th><th>Why</th><th>To change it, say for example</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td><b>${esc(r[0])}</b></td><td>${esc(r[1])}</td><td class="small">${esc(r[2])}</td><td class="small"><i>${esc(r[3])}</i></td></tr>`).join('')}</tbody></table></div>`).join('')}`;
}

// ---------------------------------------------------------------- team view
function teamView() {
  // "teams": several teams in one file, one tab each (the tab id is t0, t1, ...)
  const T = D.teams ? D.teams[+(CUR.match(/^t(\d+)/) || [0, 0])[1]] || D.teams[0] : D, U = T.units;
  const ordered = T.order && T.order.length ? T.order.map(n => U.find(u => u.name === n)).filter(Boolean) : [...U].sort((a, b) => (b.spd || 0) - (a.spd || 0));
  const smax = Math.max(1, ...U.map(u => u.spd || 0));
  const checks = T.checks || [];
  const okc = c => c.pass != null ? c.pass : (+c.have >= +c.need);
  const S = [['hp','HP'],['atk','ATK'],['df','DEF'],['cr','CR'],['cd','CD'],['res','RES'],['acc','ACC']];
  app.innerHTML = `<h1>${esc(T.title || U.map(u => u.name).join(' · '))}</h1>
  ${T.title ? `<p><b>${esc(U.map(u => u.name).join(' · '))}</b></p>` : ''}
  ${(T.figs || []).length ? `<div class="figs">${T.figs.map(f => `<div class="fig"><b>${esc(f[0])}</b><span>${esc(f[1])}</span></div>`).join('')}</div>` : ''}
  ${T.summary ? `<p>${esc(T.summary)}</p>` : ''}
  <p class="sub">${esc(T.context || '')}</p>
  ${T.turn ? `<p class="${T.turn.ok ? 'pass' : 'fail'}">${esc(T.turn.text)}</p>` : ''}
  ${checks.length ? `<div class="figs"><div class="fig"><b class="${checks.every(okc) ? 'pass' : 'fail'}">${checks.filter(okc).length} / ${checks.length}</b><span>checks pass</span></div></div>` : ''}
  <h2>Turn order</h2><div class="order">${ordered.map((u, i) => `<div class="row"><span class="num">${i + 1}</span><a href="#u-${i}" title="${esc(u.label || '')}">${esc(u.name)}</a><div class="b" style="width:${Math.max(3, ((u.spd || 0) - smax * 0.6) / (smax * 0.4) * 100)}%"></div><span class="small">${u.spd || '?'} SPD</span></div>`).join('')}</div>
  <p class="note">Combat speed: base + runes + Swift + leader + tower/totem. In-game "+" speed is the number on the monster screen. Bars start at 60% of the fastest unit, so gaps are easy to see.</p>
  <h2>Builds at a glance</h2><div class="scroll"><table class="stk"><thead><tr><th>Unit</th><th>Goal</th><th class="n">In-game SPD</th><th class="n">Combat SPD</th>${S.map(s => `<th class="n">${s[1]}</th>`).join('')}<th class="n">Score</th></tr></thead><tbody>
   ${U.map(u => u.stats ? `<tr><td><b>${esc(u.label || u.name)}</b><div class="small">${esc(u.sets || '')}</div></td><td>${esc(u.goal)}</td><td class="n">+${u.ig}</td><td class="n">${u.spd}</td>${S.map(s => `<td class="n">${n0(u.stats[s[0]])}</td>`).join('')}<td class="n">${u.goal === 'speed' ? '' : n0(u.score)}</td></tr>` : `<tr><td>${esc(u.name)}</td><td colspan="10">no build found</td></tr>`).join('')}</tbody></table></div>
  ${checks.length ? `<h2>Checks</h2><div class="scroll"><table class="stk"><thead><tr><th>Move</th><th>Unit</th><th>Target</th><th class="n">Needs</th><th class="n">Has</th><th class="n">Margin</th><th>Result</th><th>Note</th></tr></thead><tbody>
   ${checks.map(c => `<tr><td>${esc(c.move)}</td><td>${esc(c.unit)}</td><td>${esc(c.target)}</td><td class="n">${n0(c.need)}</td><td class="n">${n0(c.have)}</td><td class="n">${c.need ? n1((c.have / c.need - 1) * 100) + '%' : ''}</td><td class="${okc(c) ? 'pass' : 'fail'}">${okc(c) ? 'Pass' : 'Fail'}</td><td class="small">${esc(c.note || '')}</td></tr>`).join('')}</tbody></table></div>` : ''}
  ${U.map((u, i) => `<section id="u-${i}"><h2>${esc(u.label || u.name)}${u.sets ? ` <span class="small">${esc(u.sets)}</span>` : ''}</h2>
    ${u.info ? `<p class="small">${esc(u.info)}</p>` : ''}
    <div class="cards">${(u.runes || []).map(r => card(Object.assign({}, r, {v: ''}), {verdict: false}).replace('</ul>', `</ul><div class="small">from ${esc(r.from || '')}${r.also ? ' · also in ' + esc(r.also) : ''}</div>`)).join('')}</div>
    ${(u.arts || []).length || u.relic ? `<h3>Artifacts${u.relic ? ' and relic' : ''}</h3><div class="cards">${(u.arts || []).map(a => a.card ? artCard(Object.assign({}, a.card, {from: a.from, also: a.also}), {verdict: false}).replace('data-art=', 'data-x=') : `<p class="small"><b>${esc(a.desc)}</b> · from ${esc(a.from)}</p>`).join('')}${u.relic ? (typeof u.relic === 'object' ? relicCard(u.relic) : `<p class="small"><b>Relic:</b> ${esc(u.relic)}</p>`) : ''}</div>` : ''}
  </section>`).join('')}
  ${(T.notes || []).length ? `<h2>Notes</h2><ul class="notes">${T.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
  ${T.assumptions ? `<p class="note">${esc(T.assumptions)}</p>` : ''}`;
  // On a phone each table row becomes a small list, so every cell needs its column's name
  app.querySelectorAll('table.stk').forEach(t => t.querySelectorAll('tbody tr').forEach(tr => [...tr.cells].forEach((c, i) => { if (!c.dataset.l && t.tHead.rows[0].cells[i]) c.dataset.l = t.tHead.rows[0].cells[i].textContent; })));
}

// ---------------------------------------------------------------- router
// The current view lives in CUR, not only in the address bar: inside Claude's viewer (an about:srcdoc frame) changing
// the address throws, and a plain "#x" link would load the parent page. So links are caught here, and the address
// bar is updated only where the browser allows it.
const VIEWS = D.teams ? D.teams.map((t, i) => ['t' + i, t.tab || t.title || 'Team ' + (i + 1)]) : D.kind === 'team' ? [['team', 'Team']] :
  [['overview', 'Overview'], ['runes', 'Runes'], ['monsters', 'Monsters'], ['gems', 'Gems & grinds'], ['artifacts', 'Artifacts'], ['relics', 'Relics'], ['rules', 'Your rules']];
$('#brand').textContent = D.teams ? D.name || 'Team builds' : D.kind === 'team' ? 'Team report' : 'Rune review';
$('#brand').href = '#' + VIEWS[0][0];
let CUR = (() => { try { return location.hash.slice(1); } catch (e) { return ''; } })();
function writeAddr() { try { if (location.protocol !== 'about:' && location.hash.slice(1) !== CUR) history.replaceState(null, '', '#' + CUR); } catch (e) { /* viewer frame: keep CUR only */ } }
function nav(h, keepScroll) {
  h = String(h).replace(/^#/, '');
  if (D.kind === 'team' && h.startsWith('u-')) { const el = document.getElementById(h); if (el) el.scrollIntoView(); return; }
  CUR = h; writeAddr(); route(keepScroll);
}
function route(keepScroll) {
  const h = CUR.split('?')[0] || VIEWS[0][0];
  const [v, arg] = h.split('/');
  $('#nav').innerHTML = VIEWS.map(([k, l]) => `<a href="#${k}" class="${k === v || (v === 'monster' && k === 'monsters') ? 'on' : ''}">${l}</a>`).join('');
  try {
    ({overview, runes: runesView, monsters: monstersView, monster: () => monsterView(+arg || arg), gems: gemsView, artifacts: artifactsView, relics: relicsView, rules: rulesView, team: teamView}[v] || (D.kind === 'team' ? teamView : overview))();
  } catch (e) { app.innerHTML = `<p class="fail">This view failed to draw: ${esc(e.message)}</p>`; console.error(e); }
  if (!keepScroll) window.scrollTo(0, 0);
}
document.addEventListener('click', e => {
  const a = e.target.closest('a[href^="#"]'); if (!a || e.ctrlKey || e.metaKey) return;
  e.preventDefault(); if ($('#dlg').open) $('#dlg').close(); nav(a.getAttribute('href'));
});
window.addEventListener('hashchange', () => { let h = ''; try { h = location.hash.slice(1); } catch (e) {} if (h !== CUR) { CUR = h; route(); } });
route();
}
"""


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('json', help='team-report.json written by team_optimizer.py')
    ap.add_argument('--out', help='HTML file to write (default: next to the JSON)')
    a = ap.parse_args()
    data = json.load(open(a.json, encoding='utf-8'))
    if isinstance(data, list): data = dict(teams=data)   # a list of team reports becomes one page with a tab per team
    data['kind'] = 'team'
    out = a.out or os.path.splitext(a.json)[0] + '.html'
    d, n = os.path.split(os.path.abspath(out))
    print('wrote', write_team(data, d, n))


if __name__ == '__main__':
    main()
