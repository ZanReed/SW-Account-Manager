#!/usr/bin/env python3
"""Build tests/fixtures/synthetic-export.json: a made-up SWEX export for the tests.

Nothing in it comes from a real account. Monsters are picked by name from tools/team-data.json.gz and every rune,
artifact, deck and item is drawn from a seeded random generator, so the file is the same on every run.

    python tests/make_fixture.py            write the fixture
    python tests/make_fixture.py --check    exit 1 if the committed fixture differs from a fresh build
"""
import gzip, json, os, random, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'tests', 'fixtures', 'synthetic-export.json')
WIZ = 1

# Monsters the tests and the example team ask for, plus a spread of common picks.
NAMES = [('Bernard', 2), ('Julie', 1), ('Galleon', 1), ('Lushen', 1), ('Veromos', 1), ('Bella', 1), ('Chasun', 1),
         ('Baretta', 1), ('Belladeon', 1), ('Konamiya', 1), ('Sigmarus', 1), ('Verdehile', 1), ('Shaina', 1),
         ('Sabrina', 1), ('Theomars', 1), ('Lapis', 1), ('Briand', 1), ('Hwahee', 1), ('Megan', 1), ('Bastet', 1),
         ('Mav', 1), ('Shannon', 1), ('Darion', 1), ('Kumar', 1), ('Liam', 1), ('Raoq', 1), ('Tiana', 1),
         ('Fran', 1), ('Kro', 1), ('Lisa', 1)]

MAIN = {1: 2448, 2: 63, 3: 160, 4: 63, 5: 160, 6: 63, 8: 42, 9: 58, 10: 80, 11: 64, 12: 64}
SLOT_MAINS = {1: [3], 2: [8, 2, 4, 6], 3: [5], 4: [9, 10, 2, 4, 6], 5: [1], 6: [2, 4, 6, 11, 12]}
ROLL = {1: (135, 375), 2: (5, 8), 3: (10, 20), 4: (5, 8), 5: (10, 20), 6: (5, 8), 8: (4, 6), 9: (4, 6),
        10: (4, 7), 11: (4, 8), 12: (4, 8)}
SETS = [1, 2, 3, 4, 5, 6, 8, 10, 11, 13, 15, 16, 17, 18, 19, 22, 24, 25]


def rune(rng, rid, slot, owner=0):
    main = rng.choice(SLOT_MAINS[slot])
    pool = [s for s in ROLL if s != main and not (slot == 1 and s == 5) and not (slot == 3 and s == 3)]
    subs = rng.sample(pool, 4)
    rolls = [1] * 4
    for _ in range(4):
        rolls[rng.randrange(4)] += 1
    extra = rng.choice([3, 4, 5, 5, 5])          # original grade: rare / hero / legend
    sec = []
    for s, n in zip(subs, rolls):
        lo, hi = ROLL[s]
        val = sum(rng.randint(lo, hi) for _ in range(n))
        grind = rng.choice([0, 0, 0, rng.randint(1, 5)]) if s in (2, 3, 4, 5, 6, 8) else 0
        sec.append([s, val, 0, grind])
    lvl = rng.choice([12, 15, 15, 15, 9])
    return {'rune_id': rid, 'wizard_id': WIZ, 'occupied_type': 1 if owner else 2, 'occupied_id': owner, 'slot_no': slot,
            'rank': extra, 'class': rng.choice([6, 6, 6, 5]), 'set_id': rng.choice(SETS), 'upgrade_limit': 15,
            'upgrade_curr': lvl, 'base_value': 0, 'sell_value': 0, 'pri_eff': [main, MAIN[main]], 'prefix_eff': [0, 0],
            'sec_eff': sec, 'extra': extra}


def artifact(rng, rid, owner=0, slot=0):
    typ = slot or rng.choice([1, 2])
    own = list(range(300, 310)) if typ == 1 else list(range(400, 412))
    codes = rng.sample(list(range(218, 227)) + own, 4)
    return {'rid': rid, 'wizard_id': WIZ, 'occupied_id': owner, 'slot': typ if owner else 0, 'type': typ,
            'attribute': rng.randint(1, 5) if typ == 1 else 0, 'unit_style': 0 if typ == 1 else rng.randint(1, 4),
            'natural_rank': 5, 'rank': 5, 'level': 15, 'pri_effect': [rng.choice([100, 101, 102]), 100, 15, 0, 0],
            'sec_effects': [[c, rng.randint(2, 8), 0, 0, 0] for c in codes], 'locked': 0, 'source': 0, 'extra': [],
            'date_add': '2026-01-01 00:00:00', 'date_mod': '2026-01-01 00:00:00'}


def build():
    rng = random.Random(20261220)
    data = json.load(gzip.open(os.path.join(ROOT, 'tools', 'team-data.json.gz'), 'rt', encoding='utf-8'))
    by = {}
    for mid, m in data.items():
        by.setdefault((m['name'], m['awaken']), (mid, m))
    units, inv_runes, inv_arts = [], [], []
    rid, aid = 1000, 5000
    for i, key in enumerate(NAMES):
        if key not in by:
            continue
        mid, m = by[key]
        uid = 100 + i
        runes = []
        for s in range(1, 7):
            rid += 1
            runes.append(rune(rng, rid, s, uid))
        arts = []
        for t in (1, 2):
            aid += 1
            arts.append(artifact(rng, aid, uid, t))
        units.append({'unit_id': uid, 'wizard_id': WIZ, 'unit_master_id': int(mid), 'unit_level': 40, 'class': 6,
                      'con': m['hp'] // 15, 'atk': m['atk'], 'def': m['def_'], 'spd': m['spd'], 'resist': m['res'],
                      'accuracy': m['acc'], 'critical_rate': m['cr'], 'critical_damage': m['cd'],
                      'skills': [[s['c2u'], 1] for s in m['skills']], 'runes': runes, 'artifacts': arts,
                      'relics': [], 'attribute': {'Water': 1, 'Fire': 2, 'Wind': 3, 'Light': 4, 'Dark': 5}.get(m['element'], 1),
                      'create_time': '2026-01-01 00:00:00', 'homunculus': 0, 'awakening_info': []})
    for _ in range(240):
        rid += 1
        inv_runes.append(rune(rng, rid, rng.randint(1, 6)))
    for _ in range(60):
        aid += 1
        inv_arts.append(artifact(rng, aid))
    eq = lambda u: {'unit_id': u['unit_id'], 'rune_id_list': [r['rune_id'] for r in u['runes']],
                    'artifact_id_list': [a['rid'] for a in u['artifacts']]}
    decks = [{'deck_type': 1, 'deck_seq': n + 1, 'unit_id_list': [u['unit_id'] for u in units[n * 4:n * 4 + 4]] + [0] * 4,
              'leader_unit_id': units[n * 4]['unit_id'], 'equip': [eq(u) for u in units[n * 4:n * 4 + 4]]} for n in range(4)]
    crafts = [{'craft_item_id': 9000 + k, 'wizard_id': WIZ, 'craft_type': ct, 'craft_type_id': st * 10000 + stat * 100 + g,
               'sell_value': 0, 'amount': rng.randint(1, 5), 'update_ts': 0}
              for k, (ct, st, stat, g) in enumerate([(2, 13, 8, 5), (2, 3, 4, 4), (1, 15, 9, 5), (1, 13, 12, 4), (2, 19, 2, 5)])]
    return {
        'command': 'HubUserLogin', 'wizard_id': WIZ,
        'wizard_info': {'wizard_id': WIZ, 'wizard_name': 'SyntheticTester', 'wizard_level': 50},
        'unit_list': units, 'runes': inv_runes, 'artifacts': inv_arts, 'deck_list': decks,
        'defense_deck_info': {'wizard_id': WIZ, 'unit_id_list': [u['unit_id'] for u in units[:4]], 'equip': [eq(u) for u in units[:4]]},
        'guildsiege_defense_deck_equip_list': {'1': {'wizard_id': WIZ, 'deck_id': 1, 'equip': [eq(u) for u in units[16:19]]}},
        'world_arena_rune_equip_list': [{'rune_id': r['rune_id'], 'occupied_id': u['unit_id']} for u in units[:8] for r in u['runes']],
        'world_arena_artifact_equip_list': [{'artifact_id': a['rid'], 'artifact_type': a['type'], 'occupied_id': u['unit_id'], 'slot': a['type']}
                                            for u in units[:8] for a in u['artifacts']],
        'favorite_unit_list': [{'wizard_id': WIZ, 'type': 1, 'unit_id_list': [[], [u['unit_id'] for u in units[:6]]]}],
        'rune_craft_item_list': crafts,
        'rune_lock_list': [{'wizard_id': WIZ, 'rune_id': r['rune_id'], 'lock_type': 1} for r in inv_runes[:5]],
        'relics': [], 'building_list': [], 'deco_list': [], 'inventory_info': [],
    }


def dump(d):
    return json.dumps(d, indent=1, sort_keys=True) + '\n'


if __name__ == '__main__':
    text = dump(build())
    if '--check' in sys.argv:
        same = os.path.exists(OUT) and open(OUT, encoding='utf-8').read() == text
        print('fixture up to date' if same else 'fixture is stale: run python tests/make_fixture.py')
        sys.exit(0 if same else 1)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, 'w', encoding='utf-8').write(text)
    print(f'wrote {OUT}')
