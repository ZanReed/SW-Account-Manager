#!/usr/bin/env python3
"""Keep monster-data.json.gz up to date from SWARFARM, politely.

SWARFARM is a free, volunteer-run site on a small server. This script is built to ask it
for as little as possible:
  * It never runs on a schedule and never re-downloads data it already has.
  * By default (called from sw_review.py) it only looks up monsters that are in your export
    but missing from the data file (new releases): one request per missing monster, plus one
    request per 100 of their skills.
  * At most one request every REQUEST_GAP seconds, and a hard cap per run.
  * A 429 (too many requests) is honoured once if Retry-After is short; otherwise, and on any
    other error, it stops instead of retrying.
  * A monster SWARFARM doesn't list yet is not asked about again for RECHECK_DAYS days.
  * Generic User-Agent, no account or personal details are sent.
  * If SWARFARM can't be reached, it warns that the data may be out of date and carries on.

Usage (stand-alone; sw_review.py calls fetch_missing for you):
  python swarfarm_update.py status --data monster-data.json.gz
  python swarfarm_update.py refresh "Elucia,Iselia" --data monster-data.json.gz [--bestiary folder] [--out folder]
      Re-pull named monsters (all elements and awakenings of each name) after a balance patch,
      and report what changed. About one request per name, plus skills.
  python swarfarm_update.py patches --data monster-data.json.gz [--export export.json] [--bestiary folder] [--out folder]
      Check SWGT's balance patch list (1 request), read only the patches newer than the data
      (1 request each, at most 3), and refresh just the monsters they changed: by default only
      the ones in your export. The report includes SWGT's change notes. Run only when asked.
  python swarfarm_update.py full-refresh --data monster-data.json.gz --yes [--bestiary folder] [--out folder]
      Re-pull the whole bestiary (about 90 requests, 3+ minutes). Manual only; use it rarely,
      for example after a big patch that touched many monsters. Reports every change.
  python swarfarm_update.py build bestiary-monsters.json bestiary-skills.json monster-data.json.gz [--date YYYY-MM-DD]
      Rebuild the data file from full bestiary files you already have (no requests).
"""
import argparse, datetime, gzip, html, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

API = 'https://swarfarm.com/api/v2/'
USER_AGENT = 'sw-rune-review-kit/1.1 (occasional bestiary sync, max 1 request per 1.5 s)'
REQUEST_GAP = 1.5          # seconds between requests (SWARFARM publishes no limit; stay well under 1/s)
FULL_REFRESH_GAP = 2.0     # slower still for the rare full pull
MAX_REQUESTS = 50          # hard cap per run for automatic / targeted lookups
MAX_FULL_REQUESTS = 150    # hard cap for a full refresh (needs about 90)
MAX_RETRY_AFTER = 60       # honour a 429 once if it asks us to wait this long or less; otherwise stop
RECHECK_DAYS = 7           # don't re-ask about a monster SWARFARM didn't have for this many days
TIMEOUT = 30

HEAL = {'Heal', 'Self-Heal', 'Recovery'}
HARM = {'Decrease ATB', 'Remove Buff', 'Steal Buff', 'Increase Cooltime', 'Absorb ATB'}
SW = {'MAX HP': 'H', 'ATK': 'A', 'DEF': 'D', 'SPD': 'S'}


def today():
    return datetime.date.today().isoformat()


class Stop(Exception):
    """Raised to end a run early (cap reached, error, network blocked)."""


SWGT = 'https://swgt.io/controllers/balancePatch/'
SWGT_GAP = 2.0             # seconds between SWGT page requests
SWGT_MAX_PATCHES = 3       # at most this many patch pages per run (plus the list page)
PATCH_CHECK_DAYS = 60      # a review checks SWGT's patch list automatically when the last check is this old


class Client:
    def __init__(self, gap=REQUEST_GAP, cap=MAX_REQUESTS, base=None, site='SWARFARM', raw=False):
        self.gap, self.cap, self.count, self.last = gap, cap, 0, 0.0
        self.base, self.site, self.raw = base or API, site, raw
        self.waited_429 = False

    def get(self, path, **params):
        if self.count >= self.cap:
            raise Stop(f'request cap reached ({self.cap}); run again later for the rest.')
        wait = self.last + self.gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        url = self.base + path + ('?' + urllib.parse.urlencode(params) if params else '')
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT,
                                                   'Accept': 'text/html' if self.raw else 'application/json'})
        self.count += 1
        self.last = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.read().decode('utf-8', 'replace') if self.raw else json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and not self.waited_429:
                ra = e.headers.get('Retry-After', '')
                secs = int(ra) if ra.isdigit() else None
                if secs is not None and secs <= MAX_RETRY_AFTER:
                    self.waited_429 = True
                    time.sleep(secs + 1)
                    self.count -= 1          # the retried request replaces the refused one
                    return self.get(path, **params)
                raise Stop(f'{self.site} asked us to slow down (429); stopped. Try again much later.')
            hint = f' (this chat\'s network settings may block {self.site})' if e.code in (403, 407) else ''
            raise Stop(f'{self.site} answered HTTP {e.code}{hint}; stopped without retrying.')
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Stop(f'could not reach {self.site} ({getattr(e, "reason", e)}); network may be blocked.')

    def pages(self, path, **params):
        page = 1
        while True:
            d = self.get(path, page=page, page_size=100, **params)
            yield from d['results']
            if not d.get('next'):
                return
            page += 1


# ---------------------------------------------------------------- compact data format
def compact(m, skills):
    """One monster in monster-data.json.gz form: [name, element, archetype, speed, speed flags, skills]."""
    sk = []
    team_spd = booster = self_spd = False
    for sid in m['skills']:
        k = skills.get(sid)
        if not k:
            continue
        effs = [(e['effect']['name'], e['effect'].get('type'), e['self_effect']) for e in k['effects']]
        dmg = bool(k['multiplier_formula']) and not k['passive']
        flags = ''.join(c for c, on in (
            ('d', dmg),
            ('h', any(n in HEAL for n, _, _ in effs)),
            ('x', any((t == 'Debuff' or n in HARM) and not s for n, t, s in effs)),
            ('b', any(n == 'Bomb' for n, _, _ in effs)),
            ('p', k['passive'])) if on)
        sw = ''.join(SW[x] for x in (k['scales_with'] or []) if x in SW) if dmg else ''
        # hits, then o = hits all enemies, A / D = gives an ATK / DEF buff to allies or itself, u = attacks together with an ally, i = ignores DEF,
        # then the damage formula of one hit: used to work out each monster's key artifact lines
        more = ''.join(c for c, on in (('o', k.get('aoe')), ('A', any(n == 'Increase ATK' for n, _, _ in effs)),
                                       ('D', any(n == 'Increase DEF' for n, _, _ in effs)), ('u', any(n == 'Ally Attack' for n, _, _ in effs)),
                                       ('i', any(n == 'Ignore DEF' for n, _, _ in effs))) if on)
        sk.append([k['slot'], flags, sw, k['name'], k.get('hits') or 0, more, k['multiplier_formula'] or ''])
        team_spd |= any(n == 'Increase ATK SPD' and not s for n, _, s in effs)
        booster |= any(n == 'Increase ATB' and not s for n, _, s in effs)
        self_spd |= any(n == 'Increase ATK SPD' and s for n, _, s in effs)
    spd_flags = ('T' if team_spd and not booster else '') + ('B' if booster else '') + ('S' if self_spd and not team_spd else '')
    return [m['name'], m['element'], m['archetype'], m['speed'], spd_flags, sk]


def load(path):
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as f:
        raw = json.load(f)
    meta = raw.pop('_meta', {})
    meta.setdefault('data_date', None)
    meta.setdefault('fetched', {})
    meta.setdefault('not_found', {})
    return raw, meta


def save(path, mons, meta):
    out = dict(mons)
    out['_meta'] = meta
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        json.dump(out, f, separators=(',', ':'), ensure_ascii=False)


def age_days(meta):
    d = meta.get('data_date')
    if not d:
        return None
    return (datetime.date.today() - datetime.date.fromisoformat(d)).days


def fetch_skills(client, ids):
    ids = sorted(set(ids))
    got = {}
    for i in range(0, len(ids), 100):
        for s in client.pages('skills/', id__in=','.join(map(str, ids[i:i + 100]))):
            got[s['id']] = s
    return got


def diff(old, new):
    """Human-readable list of changes between two compact entries."""
    if old is None:
        return ['new monster']
    out = []
    for i, label in ((0, 'name'), (2, 'archetype'), (3, 'base speed'), (4, 'speed-buff flags')):
        if old[i] != new[i]:
            out.append(f'{label} {old[i]!r} -> {new[i]!r}')
    os_, ns = {s[0]: s for s in old[5]}, {s[0]: s for s in new[5]}
    for slot in sorted(set(os_) | set(ns)):
        a, b = os_.get(slot), ns.get(slot)
        if a != b:
            out.append(f'skill {slot}: {a[3] + " " + a[1] + "/" + a[2] if a else "none"} -> '
                       f'{b[3] + " " + b[1] + "/" + b[2] if b else "none"}')
    return out


# ---------------------------------------------------------------- operations
def fetch_missing(mons, meta, com2us_ids, log=print):
    """Look up monsters missing from the data. Returns the number of monsters added.
    Mutates mons/meta. Never raises: problems become warnings."""
    t = today()
    todo = []
    for cid in sorted(set(int(c) for c in com2us_ids)):
        if str(cid) in mons:
            continue
        seen = meta['not_found'].get(str(cid))
        if seen and (datetime.date.today() - datetime.date.fromisoformat(seen)).days < RECHECK_DAYS:
            continue
        todo.append(cid)
    if not todo:
        return 0
    lookups = MAX_REQUESTS - 10            # leave room for the skill requests
    if len(todo) > lookups:
        log(f'{len(todo)} unknown monsters; looking up the first {lookups} now, the rest on a later run.')
        todo = todo[:lookups]
    log(f'{len(todo)} monster(s) in the export are not in the monster data; looking them up on SWARFARM '
        f'(max {MAX_REQUESTS} requests, {REQUEST_GAP}s apart).')
    client = Client()
    found, added = {}, 0
    try:
        for cid in todo:
            r = client.get('monsters/', com2us_id=cid)['results']
            if r:
                found[cid] = r[0]
            else:
                meta['not_found'][str(cid)] = t
        if found:
            skills = fetch_skills(client, [s for m in found.values() for s in m['skills']])
            for cid, m in found.items():
                mons[str(cid)] = compact(m, skills)
                meta['fetched'][str(cid)] = t
                meta['not_found'].pop(str(cid), None)
                added += 1
    except Stop as e:
        log(f'WARNING: {e} Monster data may be out of date; unknown monsters are shown by id.')
    log(f'SWARFARM: {client.count} request(s); {added} monster(s) added; '
        f'{sum(1 for c in todo if str(c) in meta["not_found"])} not listed on SWARFARM yet '
        f'(new releases can take a while to appear; re-checked after {RECHECK_DAYS} days).')
    return added


MON_FIELDS = ('base_hp', 'base_attack', 'base_defense', 'speed', 'crit_rate', 'crit_damage', 'resistance', 'accuracy',
              'max_lvl_hp', 'max_lvl_attack', 'max_lvl_defense', 'leader_skill')
SKILL_FIELDS = ('name', 'multiplier_formula', 'cooltime', 'hits', 'aoe', 'passive', 'scales_with', 'upgrades', 'description')


def detail_diff(om, nm, osk, nsk):
    """Field-level changes between full bestiary records (base stats, multipliers, cooldowns, skill-ups, effects)."""
    out = [f'{f} {om.get(f)!r} -> {nm.get(f)!r}' for f in MON_FIELDS if om.get(f) != nm.get(f)]
    for sid in sorted(set(om['skills']) | set(nm['skills'])):
        a, b = osk.get(sid), nsk.get(sid)
        if a is None or b is None:
            out.append(f'skill {sid} {"added" if a is None else "removed"}')
            continue
        for f in SKILL_FIELDS:
            if a.get(f) != b.get(f):
                out.append(f'skill {b["slot"]} {b["name"]}: {f} {a.get(f)!r} -> {b.get(f)!r}')
        ea = sorted((e['effect']['name'], e.get('chance'), e.get('turns'), e.get('quantity')) for e in a['effects'])
        eb = sorted((e['effect']['name'], e.get('chance'), e.get('turns'), e.get('quantity')) for e in b['effects'])
        if ea != eb:
            out.append(f'skill {b["slot"]} {b["name"]}: effects {ea} -> {eb}')
    return out


def load_bestiary(folder):
    if not folder:
        return None, None
    bm = json.load(open(os.path.join(folder, 'bestiary-monsters.json'), encoding='utf-8'))
    bs = json.load(open(os.path.join(folder, 'bestiary-skills.json'), encoding='utf-8'))
    return {m['com2us_id']: m for m in bm}, {s['id']: s for s in bs}


def refresh_names(mons, meta, names, log=print, bestiary=None):
    """Re-pull named monsters. bestiary = (monsters by com2us_id, skills by id) from full files, or None.
    With it, the report shows base stat, multiplier, cooldown and skill-up changes and the dicts are updated."""
    client = Client()
    found, changes = {}, {}
    try:
        for name in names:
            r = list(client.pages('monsters/', name=name.strip()))
            if not r:
                log(f'  no SWARFARM monster named {name!r}')
            for m in r:
                found[m['com2us_id']] = m
        skills = fetch_skills(client, [s for m in found.values() for s in m['skills']])
    except Stop as e:
        log(f'WARNING: {e}')
        return changes
    bm, bs = bestiary or (None, None)
    for cid, m in found.items():
        new = compact(m, skills)
        if bm is not None and cid in bm:
            d = detail_diff(bm[cid], m, bs, skills)
        else:
            d = diff(mons.get(str(cid)), new)
        if bm is not None:
            bm[cid] = m
            bs.update({sid: skills[sid] for sid in m['skills'] if sid in skills})
        if d:
            changes[f'{m["element"]} {m["name"]} ({cid})'] = d
        mons[str(cid)] = new
        meta['fetched'][str(cid)] = today()
    log(f'SWARFARM: {client.count} request(s); {len(found)} monster form(s) refreshed.')
    return changes


def full_refresh(mons, meta, log=print, bestiary_out=None, bestiary=None):
    client = Client(gap=FULL_REFRESH_GAP, cap=MAX_FULL_REQUESTS)
    try:
        allm = list(client.pages('monsters/'))
        alls = {s['id']: s for s in client.pages('skills/')}
    except Stop as e:
        log(f'WARNING: {e} Nothing was changed.')
        return None
    new = {str(m['com2us_id']): compact(m, alls) for m in allm}
    newfull = {m['com2us_id']: m for m in allm}
    changes = {}
    for k in sorted(set(mons) | set(new), key=int):
        if k not in new:
            changes[f'{mons[k][1]} {mons[k][0]} ({k})'] = ['no longer on SWARFARM (kept)']
            continue
        bm, bs = bestiary or (None, None)
        if bm is not None and int(k) in bm:
            d = detail_diff(bm[int(k)], newfull[int(k)], bs, alls)
        else:
            d = diff(mons.get(k), new[k])
        if d:
            changes[f'{new[k][1]} {new[k][0]} ({k})'] = d
    mons.update(new)
    meta['data_date'] = today()
    meta['fetched'] = {}
    meta['not_found'] = {}
    if bestiary_out:
        os.makedirs(bestiary_out, exist_ok=True)
        json.dump(allm, open(os.path.join(bestiary_out, 'bestiary-monsters.json'), 'w', encoding='utf-8'))
        json.dump(list(alls.values()), open(os.path.join(bestiary_out, 'bestiary-skills.json'), 'w', encoding='utf-8'))
    log(f'SWARFARM: {client.count} request(s); {len(allm)} monsters, {len(alls)} skills.')
    return changes


def _text(fragment):
    fragment = re.sub(r'<i class="fas fa-long-arrow-right"></i>', ' -> ', fragment)
    return html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', fragment))).strip()


def swgt_patch_list(client):
    """[(date, patch id, monsters changed)] newest first, from SWGT's balance patch list page."""
    t = client.get('list')
    rows = re.findall(r'<td data-sort="\d+">\s*([A-Z][a-z]+ \d{1,2}, \d{4})\s*</td>\s*<td[^>]*>(\d+)</td>.*?balancePatchID=(\d+)', t, re.S)
    out = [(datetime.datetime.strptime(d, '%B %d, %Y').date().isoformat(), int(pid), int(n)) for d, n, pid in rows]
    if not out:
        raise Stop('could not read SWGT\'s balance patch list (page layout may have changed).')
    return sorted(out, reverse=True)


def swgt_patch(client, pid):
    """(com2us ids of changed monsters, change notes) for one SWGT balance patch page."""
    t = client.get('specific', balancePatchID=pid)
    ids = [int(i) for i in dict.fromkeys(re.findall(r'monsterSearch/\?com2usID=(\d+)', t))]
    notes = []
    for c in re.findall(r'<div class="balance-patch-card"(.*?)class="balance-patch-expand-icon"', t, re.S):
        g = lambda rx: (lambda m: _text(m.group(1)) if m else '')(re.search(rx, c, re.S))
        notes.append(dict(name=g(r'balance-patch-monster-name">(.*?)</div>'), element=g(r'data-element="(\w+)"'),
                          skill=(g(r'skill-badge[^>]*>(.*?)<') + ' ' + g(r'balance-patch-skill-name">(.*?)</div>')).strip(),
                          type=g(r'data-change-type="(.*?)"'), change=g(r'balance-patch-change-preview">(.*?)</div>')))
    return ids, notes


def refresh_ids(mons, meta, ids, log=print, bestiary=None, client=None):
    """Re-pull monsters by com2us id (one request each, plus skills). Returns ({label: changes}, [unchanged ids])."""
    client = client or Client()
    found, changes, same = {}, {}, []
    try:
        for cid in ids:
            r = client.get('monsters/', com2us_id=cid)['results']
            if r:
                found[cid] = r[0]
        skills = fetch_skills(client, [s for m in found.values() for s in m['skills']])
    except Stop as e:
        log(f'WARNING: {e}')
        return changes, same
    bm, bs = bestiary or (None, None)
    for cid, m in found.items():
        new = compact(m, skills)
        d = detail_diff(bm[cid], m, bs, skills) if bm is not None and cid in bm else diff(mons.get(str(cid)), new)
        if bm is not None:
            bm[cid] = m
            bs.update({sid: skills[sid] for sid in m['skills'] if sid in skills})
        label = f'{m["element"]} {m["name"]} ({cid})'
        if d:
            changes[label] = d
        else:
            same.append(label)
        mons[str(cid)] = new
        meta['fetched'][str(cid)] = today()
    log(f'SWARFARM: {client.count} request(s); {len(found)} monster(s) refreshed.')
    return changes, same


def days_since_patch_check(meta):
    d = max([x for x in (meta.get('data_date'), meta.get('patch_check')) if x], default=None)
    return (datetime.date.today() - datetime.date.fromisoformat(d)).days if d else None


def check_patches(mons, meta, owned=None, since=None, log=print, bestiary=None):
    """Read SWGT's balance patch list, then refresh only the monsters changed since the data was pulled.
    Returns report lines, or None if nothing could be checked."""
    since = since or max([meta.get('data_date') or '2000-01-01'] + list(meta.get('patches', {}).values()))
    sw = Client(gap=SWGT_GAP, cap=1 + SWGT_MAX_PATCHES, base=SWGT, site='SWGT', raw=True)
    lines = []
    try:
        plist = swgt_patch_list(sw)
        meta['patch_check'] = today()
        new = [p for p in plist if p[0] > since and str(p[1]) not in meta.get('patches', {})]
        if not new:
            log(f'No balance patches on SWGT after {since} (latest: {plist[0][0]}). Nothing to refresh.')
            return [f'No balance patches after {since}; latest on SWGT is {plist[0][0]}.']
        if len(new) > SWGT_MAX_PATCHES:
            log(f'{len(new)} patches since {since}; reading the oldest {SWGT_MAX_PATCHES} now, run again for the rest.')
            new = sorted(new)[:SWGT_MAX_PATCHES]
        ids, notes = [], {}
        for date, pid, n in sorted(new):
            pi, pn = swgt_patch(sw, pid)
            ids += pi
            notes[(date, pid)] = pn
    except Stop as e:
        log(f'WARNING: {e}')
        return None
    ids = list(dict.fromkeys(ids))
    todo = [i for i in ids if owned is None or i in owned]
    lines.append(f'SWGT: {sw.count} request(s). Patches read: ' + ', '.join(f'{d} ({n} monsters)' for d, _, n in sorted(new))
                 + f'. Changed monsters: {len(ids)}; refreshing {len(todo)}' + (' you own.' if owned is not None else '.'))
    cap = MAX_REQUESTS - 10
    if len(todo) > cap:
        lines.append(f'Refreshing the first {cap} now to stay under the request cap; run again for the rest.')
        todo = todo[:cap]
    changes, same = refresh_ids(mons, meta, todo, log=log, bestiary=bestiary)
    done = all(str(i) in meta['fetched'] and meta['fetched'][str(i)] == today() for i in todo)
    if done and len(todo) == len([i for i in ids if owned is None or i in owned]):
        meta.setdefault('patches', {}).update({str(pid): date for date, pid, _ in new})
    lines.append('')
    lines.append('## Changes found in SWARFARM data')
    lines += [f'- **{k}**: ' + '; '.join(v) for k, v in changes.items()] or ['- none']
    if same:
        lines.append('')
        lines.append('Unchanged from your data (already included when the data was pulled, or SWARFARM hasn\'t caught up yet, or the change is to '
                     'text or effects the data doesn\'t track; to re-check later, run patches again with --since <a date before the patch>): ' + ', '.join(same))
    for (date, pid), pn in notes.items():
        lines.append('')
        lines.append(f'## SWGT change notes: balance patch {date} (https://swgt.io/controllers/balancePatch/specific?balancePatchID={pid})')
        lines += [f'- {x["element"]} {x["name"]}, {x["skill"]} ({x["type"]}): {x["change"]}' for x in pn]
    return lines


def status_line(mons, meta):
    a = age_days(meta)
    s = f'Monster data: {len(mons)} monsters from SWARFARM'
    s += f', pulled {meta["data_date"]} ({a} day{"" if a == 1 else "s"} ago)' if a is not None else ', date unknown'
    if meta['fetched']:
        s += f'; {len(meta["fetched"])} added or refreshed since (latest {max(meta["fetched"].values())})'
    if meta.get('patch_check'):
        s += f'; balance patches last checked {meta["patch_check"]}'
    n = days_since_patch_check(meta)
    if n is not None:
        s += f'; next automatic patch check in {max(0, PATCH_CHECK_DAYS - n)} days'
    return s + '.'


def write_report(out, title, changes):
    p = os.path.join(out, 'monster-data-changes.md')
    lines = [f'# {title} ({today()})', '']
    if not changes:
        lines.append('No changes found.')
    for k, v in changes.items():
        lines.append(f'- **{k}**: ' + '; '.join(v))
    open(p, 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for c in ('status', 'refresh', 'patches', 'full-refresh'):
        p = sub.add_parser(c)
        if c == 'refresh':
            p.add_argument('names', help='comma-separated monster names as SWARFARM spells them (awakened or not)')
        p.add_argument('--data', default='monster-data.json.gz')
        p.add_argument('--out', help='where to write the updated data file (default: overwrite --data)')
        if c != 'status':
            p.add_argument('--bestiary', help='folder with bestiary-monsters.json and bestiary-skills.json: report '
                                              'multiplier/cooldown/base stat changes and write updated copies to --out')
        if c == 'patches':
            p.add_argument('--export', help='SWEX export: refresh only monsters you own (recommended)')
            p.add_argument('--since', help='check patches after this date (YYYY-MM-DD); default: the data date')
        if c == 'full-refresh':
            p.add_argument('--yes', action='store_true', help='confirm a full pull (about 90 requests)')
            p.add_argument('--bestiary-out', help='also save full bestiary JSON files to this folder')
    b = sub.add_parser('build')
    b.add_argument('monsters'); b.add_argument('skills'); b.add_argument('out')
    b.add_argument('--date', help='date the bestiary files were pulled (YYYY-MM-DD); default: file date')
    a = ap.parse_args()

    if a.cmd == 'build':
        ms = json.load(open(a.monsters, encoding='utf-8'))
        sk = {s['id']: s for s in json.load(open(a.skills, encoding='utf-8'))}
        mons = {str(m['com2us_id']): compact(m, sk) for m in ms}
        date = a.date or datetime.date.fromtimestamp(os.path.getmtime(a.monsters)).isoformat()
        save(a.out, mons, {'data_date': date, 'source': 'SWARFARM', 'fetched': {}, 'not_found': {}})
        print(len(mons), 'monsters written to', a.out, 'dated', date)
        return

    mons, meta = load(a.data)
    if a.cmd == 'status':
        print(status_line(mons, meta))
        return
    out_dir = a.out or os.path.dirname(os.path.abspath(a.data))
    os.makedirs(out_dir, exist_ok=True)
    if a.cmd == 'refresh':
        names = [n for n in a.names.split(',') if n.strip()]
        if len(names) > MAX_REQUESTS // 2:
            sys.exit(f'Too many names ({len(names)}); refresh at most {MAX_REQUESTS // 2} at a time.')
        best = load_bestiary(a.bestiary)
        changes = refresh_names(mons, meta, names, bestiary=best if a.bestiary else None)
        title = 'Monster data refresh: ' + ', '.join(n.strip() for n in names)
    elif a.cmd == 'patches':
        owned = None
        if a.export:
            owned = {u['unit_master_id'] for u in json.load(open(a.export, encoding='utf-8')).get('unit_list', [])}
        best = load_bestiary(a.bestiary)
        lines = check_patches(mons, meta, owned=owned, since=a.since, bestiary=best if a.bestiary else None)
        if lines is None:
            sys.exit('Could not check for balance patches; the data is unchanged and may be out of date.')
        p = os.path.join(out_dir, 'monster-data-changes.md')
        open(p, 'w', encoding='utf-8').write(f'# Balance patch check ({today()})\n\n' + '\n'.join(lines) + '\n')
        print('\n'.join(lines[:3]))
        print('Report:', p)
        changes = None
    else:
        if not a.yes:
            sys.exit('A full refresh makes about 90 requests to SWARFARM, a volunteer-run site. '
                     'Prefer "refresh <names>" for a balance patch. Re-run with --yes to confirm.')
        best = load_bestiary(a.bestiary)
        changes = full_refresh(mons, meta, bestiary_out=a.bestiary_out or (out_dir if a.bestiary else None), bestiary=best if a.bestiary else None)
        if changes is None:
            sys.exit(1)
        title = 'Monster data full refresh'
    dest = os.path.join(out_dir, 'monster-data.json.gz')
    save(dest, mons, meta)
    if a.cmd in ('refresh', 'patches') and a.bestiary and best[0] is not None:
        json.dump(list(best[0].values()), open(os.path.join(out_dir, 'bestiary-monsters.json'), 'w', encoding='utf-8'))
        json.dump(list(best[1].values()), open(os.path.join(out_dir, 'bestiary-skills.json'), 'w', encoding='utf-8'))
        print('Updated bestiary files written to', out_dir)
    if not a.bestiary:
        print('Note: without --bestiary the report shows skill and speed changes only, not multiplier or base stat changes.')
    if changes is not None:
        print(f'{len(changes)} monster(s) changed. Report: {write_report(out_dir, title, changes)}. Data: {dest}')
    else:
        print('Data:', dest)


if __name__ == '__main__':
    main()
