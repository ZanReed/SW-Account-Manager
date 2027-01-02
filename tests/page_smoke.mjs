// Browser smoke test for the built team builder page (dist/build/kit/team-builder.html).
//
//   python tools/team-builder/build.py && node tests/page_smoke.mjs
//
// Loads the page in headless Chromium, loads the synthetic export, runs a quick optimize of the example team and
// checks that a report comes back with no page errors. Pyodide comes from the CDN; set PYODIDE_BASE to a local
// copy (a URL ending in /) to run offline.
import { chromium } from 'playwright';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
let html = readFileSync(join(root, 'dist/build/kit/team-builder.html'), 'utf8');
if (process.env.PYODIDE_BASE) html = html.replace(/\/\*BASES\*\/\[[^\]]*\]/, JSON.stringify([process.env.PYODIDE_BASE]));
// served over http: a module worker made from a blob cannot start on a file:// page
const server = createServer((req, res) => { res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }); res.end(html); });
await new Promise(r => server.listen(0, '127.0.0.1', r));

const fails = [];
const check = (name, ok, detail = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok || !detail ? '' : ': ' + detail}`); if (!ok) fails.push(name); };

const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
const errors = [];
page.on('pageerror', e => errors.push(e.message));
if (process.env.DEBUG) { page.on('console', m => console.log('console:', m.text().slice(0, 300))); page.on('worker', w => w.on('console', m => console.log('worker:', m.text().slice(0, 300)))); }
await page.goto(`http://127.0.0.1:${server.address().port}/`);
await page.waitForFunction(() => document.querySelectorAll('.unit').length === 3, null, { timeout: 30000 });
check('page: example team shows three monsters', true);

await page.setInputFiles('#file', join(root, 'tests/fixtures/synthetic-export.json'));
await page.waitForFunction(() => ['ok', 'err'].includes(document.getElementById('expinfo').className), null, { timeout: 30000 });
check('page: the synthetic export loads', await page.$eval('#expinfo', e => e.className) === 'ok', await page.$eval('#expinfo', e => e.textContent));

// big teams: favorites group first, element groups, search, favorites only (no run needed)
const big = await page.evaluate(() => {
  const saved = JSON.stringify(state); setMode('rta'); state.units = []; for (const o of OWNED.slice(0, 14)) addUnit(o);
  const rows = document.querySelectorAll('#units .urow').length, groups = [...document.querySelectorAll('#units .grpd > summary')].map(s => s.textContent);
  UI.u.q = OWNED[0].name; render(); const hit = document.querySelectorAll('#units .urow').length; UI.u.q = ''; render();
  const n = state.units.length, nf = state.units.filter(isFav).length; favOnly(true); const after = state.units.length, tf = teamFile().units.length; favOnly(false);
  const back = state.units.length; state = JSON.parse(saved); attachOwned(); render();
  return { rows, groups, hit, n, nf, after, tf, back, bar: !document.getElementById('ubar').hidden };
});
check('page: a big team folds into groups with favorites first', big.n > 10 && big.groups[0].startsWith('★ Favorites') && big.rows === big.nf, JSON.stringify(big));
check('page: the monster search narrows the list', big.hit >= 1 && big.hit < big.n, JSON.stringify(big));
check('page: "Favorites only" runs just the favorites and can be undone', big.nf > 0 && big.after === big.nf && big.tf === big.nf && big.back === big.n, JSON.stringify(big));
check('page: a small team shows full cards again', !big.bar, JSON.stringify(big));

// Sonia-proof switch on the third monster (Galleon): its team file gets "sonia_proof" and the report says so
await page.evaluate(() => { setMode('rta'); state.pool = 'all'; render(); });   // Sonia-proof shows in RTA only
await page.$$eval('.unit details', ds => ds.forEach(d => { d.open = true; }));
await page.$eval('#u2-sonia', e => { e.value = '1'; e.dispatchEvent(new Event('change', { bubbles: true })); });
await page.fill('#u2-soniaatk', '2200');
await page.waitForTimeout(300);
check('page: Sonia-proof goes into the team file', /"sonia_proof": 2200/.test(await page.$eval('#json', e => e.value)));

// bombs and continuous damage: a bomb skill can be listed on a planned kill, which then asks for the enemy's turns
const bomb = await page.evaluate(() => { const keep = JSON.stringify(state); const mid = findByName('Taurus', 'Wind');
  state.units = [{ name: 'Taurus', mid, goal: 'damage' }]; setMode('cairos'); state.kills = [{ ei: 'custom', hp: 30000, def: 1000, el: '', res: 15, atk: ['Taurus|2', '', ''], et: { 0: '2' } }];
  applyPreset(state.units[0], 'nuker'); render(); const tf = teamFile();
  const r = { turns: !!document.getElementById('k0et0'), hit: tf.kill_checks[0].attackers[0], cr: state.units[0].styleT.CR, m4: state.units[0].mains[4] }; state = JSON.parse(keep); attachOwned(); render(); return r; });
check('page: a planned bomb asks for the enemy turns and passes them on', bomb.turns && bomb.hit.enemy_turns === 2 && bomb.hit.skill === 2, JSON.stringify(bomb));
const im = await page.evaluate(() => { const keep = JSON.stringify(state); setMode('cairos'); const out = [['Abyss Hard', /Abyssal/], ['B10', /Ancient Giant/], ['Abyss Hard', /Kuhn/]].map(([st, nm]) => { state.dungeon = "Giant's Keep"; state.stage = st;
  const ix = enemies().findIndex(e => e.boss && nm.test(e.n)); state.units = [{ name: 'Taurus', mid: findByName('Taurus', 'Wind'), goal: 'damage' }]; state.kills = [{ ei: String(ix), atk: ['Taurus|2', '', ''] }]; return teamFile().kill_checks[0].target.dot_immune; });
  state = JSON.parse(keep); attachOwned(); render(); return out; });
check('page: B10 bosses and Abyss mid-bosses take continuous damage, the final Abyss boss is left to the optimizer (immune)', im[0] === undefined && im[1] === false && im[2] === false, JSON.stringify(im));
const jo = await page.evaluate(() => ['John', 'Figaro', 'Malaka'].map(n => { const mid = Object.keys(DATA).find(k => DATA[k].name === n); return [isBomber(mid), noBombSize(mid).length]; }));
check('page: John and Figaro have a built-in bomb size, Malaka\'s Firecracker still asks for one', JSON.stringify(jo) === '[[true,0],[false,0],[true,1]]', JSON.stringify(jo));
check('page: the nuker preset drops crit for a bomber', bomb.cr === 0 && bomb.m4.join() === 'ATK%', JSON.stringify(bomb));

// stats and sets to aim for: shown per content, and the debuffer preset asks for the accuracy that content needs
const aims = await page.evaluate(() => { const keep = JSON.stringify(state); const acc = {}, li = {};
  for (const m of ['siege', 'rta', 'raid', 'laby']) { setMode(m); render(); li[m] = document.querySelectorAll('#mtips li').length; applyPreset(state.units[0], 'debuff'); acc[m] = state.units[0].styleT.ACC; }
  setMode('cairos'); render(); const none = !document.getElementById('mtips');
  state = JSON.parse(keep); attachOwned(); render(); return { acc, li, none }; });
check('page: stats and sets to aim for, per content', aims.li.siege >= 6 && aims.li.rta >= 3 && aims.none, JSON.stringify(aims));
check('page: the debuffer preset uses the accuracy each content needs', aims.acc.siege === 85 && aims.acc.raid === 15 && aims.acc.laby === 40, JSON.stringify(aims));

// Boomerang Warrior + Chakram Dancer: the partner is automatic, and unticking it sends an empty list
const tup = await page.evaluate(() => { const keep = JSON.stringify(state); const id = n => +Object.keys(DATA).find(i => DATA[i].name === n);
  setMode('cairos'); state.units = ['Sabrina', 'Shaina'].map(n => Object.assign({}, state.units[0], { name: n, mid: id(n) }));
  state.kills = [{ ei: 'custom', hp: 60000, def: 1300, atk: ['Sabrina|2', 'Shaina|2'] }]; render();
  const box = [...document.querySelectorAll('span')].find(x => /^Hit 1 is a team-up/.test(x.textContent)).parentElement, chip = [...box.querySelectorAll('.chip')].find(x => x.textContent === 'Shaina');
  const on = chip.getAttribute('aria-pressed'), auto = killChecks()[0].attackers.map(a => a.with); chip.click(); const off = killChecks()[0].attackers.map(a => a.with);
  Object.assign(state, JSON.parse(keep)); render(); return { on, auto, off }; });
check('page: team-up partner is filled in and can be unticked', tup.on === 'true' && tup.auto.every(x => x === undefined) && Array.isArray(tup.off[0]) && !tup.off[0].length && tup.off[1] === undefined, JSON.stringify(tup));

// a Homunculus shows the skills the loaded copy has learned
const homu = await page.evaluate(() => { const names = () => skillsOf('1000113').map(s => s.name).join(', '); learnedSkills({ unit_list: [{ unit_master_id: 1000113, skills: [[10131012, 5], [10132021, 6], [10133030, 5]] }] });
  const got = names(); learnedSkills(EXPORT); return [got, names()]; });
check('page: a Homunculus shows its learned skills', homu[0] === 'Shock Ray - Amplify, Air Magic Bullet - Advance, Sharp Wind' && homu[1].startsWith('Magic Ray'), JSON.stringify(homu));

// monsters whose damage grows per buff or debuff get a box for the count, and it goes into the team file
const grow = await page.evaluate(() => { const keep = JSON.stringify(state); const id = n => n === 'Elsharion' ? 19214 : +Object.keys(DATA).find(i => DATA[i].name === n);
  state.units = ['Elsharion', 'Argen', 'Julie'].map(n => Object.assign({}, state.units[0], { name: n, mid: id(n), ownBuffs: '5', enemyDebuffs: '3' })); render();
  const g = state.units.map(growsWith), txt = [...document.querySelectorAll('.lab, label, .grp')].map(x => x.textContent).join(' '), labels = [/Buffs on it when it hits/, /Debuffs on the enemy when it hits/].every(r => r.test(txt)), f = JSON.stringify(teamFile());
  Object.assign(state, JSON.parse(keep)); render(); return { g, labels, buffs: (f.match(/"own_buffs":5/g) || []).length, debuffs: (f.match(/"enemy_debuffs":3/g) || []).length }; });
check('page: per-buff and per-debuff monsters get their count boxes', grow.labels && grow.buffs === 1 && grow.debuffs === 1 && !grow.g[2].buff && !grow.g[2].debuff, JSON.stringify(grow));

// a skill kept short of max, and a boss that starts after the side crystal is dead, both reach the team file
const late = await page.evaluate(() => { const keep = JSON.stringify(state); const id = n => +Object.keys(DATA).find(i => DATA[i].name === n && DATA[i].awaken);
  Object.assign(state, { mode: 'cairos', dungeon: 'Steel Fortress', stage: 'Abyss Hard', enemy: '' });
  state.units = ['Teon', 'Agrius'].map(n => Object.assign({}, state.units[0], { name: n, mid: id(n), locked: false, lv: n === 'Teon' ? { 2: '2' } : {} }));
  const en = enemies(), ix = f => String(en.findIndex(f)); state.kills = [{ ei: ix(e => /Glancing/.test(e.n)), atk: ['', '', ''] }, { ei: ix(e => e.boss && e.w === 4), atk: ['', '', ''] }]; render();
  const first = !!document.getElementById('k0after'), box = document.getElementById('k1after'), was = killChecks().map(k => !!k.after_previous); box.click();
  const t = teamFile(), out = { first, was, now: killChecks().map(k => !!k.after_previous), lv: t.units.map(u => u.skill_levels || null), txt: [...document.querySelectorAll('summary')].map(x => x.textContent).filter(x => /^Skill levels/.test(x)) };
  Object.assign(state, JSON.parse(keep)); render(); return out; });
check('page: a skill left short of max and a kill in order reach the team file', !late.first && !late.was[1] && !late.now[0] && late.now[1] && late.lv[0] && late.lv[0][2] === 2 && late.lv[1] === null && late.txt[0] === 'Skill levels: S2 at level 2', JSON.stringify(late));

// every Cairos dungeon shows its own tips, and other content shows none
const tips = await page.evaluate(() => { const keep = JSON.stringify(state); const out = {};
  for (const d of Object.keys(PVE.cairos)) { Object.assign(state, { mode: 'cairos', dungeon: d, stage: 'Abyss Hard', enemy: '' }); render(); out[d] = document.querySelectorAll('#dtips li').length; }
  state.mode = 'rta'; render(); out.rta = document.querySelectorAll('#dtips li').length;
  Object.assign(state, JSON.parse(keep)); render(); return out; });
check('page: each Cairos dungeon shows its tips, other content none', tips.rta === 0 && Object.entries(tips).every(([k, n]) => k === 'rta' || n >= 4), JSON.stringify(tips));

// a logged team whose monster has another awakening than the player's: warn, and offer the same team logged with theirs (made-up logs)
const awk = await page.evaluate(() => { const keep = JSON.stringify(state), own = OWNED.slice(), had = LOGGED["Punisher's Crypt"];
  const box = (...ids) => OWNED.splice(0, OWNED.length, ...ids.map(id => ({ mid: id, name: DATA[id].name, element: DATA[id].element, awaken: DATA[id].awaken, label: DATA[id].name })));
  const u = (id, spd) => ({ n: DATA[id].name, el: DATA[id].element, id: +id, spd, b: DATA[id].spd, sets: '', cr: 0, cd: 0, acc: 0, res: 0, atk: 0, hp: 0, df: 0 });
  const t = (...units) => ({ units, runs: 10, ok: 1, secs: 20, by: '', label: '' }), note = () => $('savenote').textContent, btn = () => $('loggedswap');
  setMode('cairos'); state.dungeon = "Punisher's Crypt"; box('13911', '10632');
  LOGGED["Punisher's Crypt"] = [t(u('10612', 60), u('13911', 50)), t(u('13911', 80), u('10632', 60))];
  loadLogged(0); const r = { warned: /^Check the move order: Sieq was logged first-awakened and yours is second-awakened/.test(note()), first: state.order.join(), offer: !!btn() };
  if (btn()) btn().click(); Object.assign(r, { second: state.order.join(), quiet: !/Check the move order/.test(note()) && !btn() });
  LOGGED["Punisher's Crypt"].pop(); loadLogged(0); r.alone = /No logged team here has the same monsters/.test(note()) && !btn();
  box('13911', '10612'); loadLogged(0); r.same = !/Check the move order/.test(note());
  if (had) LOGGED["Punisher's Crypt"] = had; else delete LOGGED["Punisher's Crypt"];
  OWNED.splice(0, OWNED.length, ...own); $('savenote').textContent = ''; Object.assign(state, JSON.parse(keep)); render(); return r; });
check('page: a logged team with another awakening warns about its move order', awk.warned && awk.first === 'Sieq,Julie' && awk.offer && awk.second === 'Julie,Sieq' && awk.quiet && awk.alone && awk.same, JSON.stringify(awk));

// supports keep their usual gear unless the player turns that off (Zan 2026-12-26)
const ug = await page.evaluate(() => { const e = $('usual'), was = e.value, on = teamFile().usual_gear; e.value = 'no'; e.dispatchEvent(new Event('input', { bubbles: true })); const off = teamFile().usual_gear;
  e.value = was; e.dispatchEvent(new Event('input', { bubbles: true })); return { was, on: on === undefined, off, back: teamFile().usual_gear === undefined }; });
check('page: the usual gear choice reaches the team file', ug.was === 'yes' && ug.on && ug.off === false && ug.back, JSON.stringify(ug));

// the deep search is a choice: it reaches the team file, and only then
const ds = await page.evaluate(() => { const e = $('quality'), was = e.value, set = v => { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); return [teamFile().search, $('eta').textContent]; }; const r = { was, deep: set('deep'), full: set('full') }; set(was); return r; });
check('page: deep search reaches the team file only when picked', ds.was === 'full' && ds.deep[0] === 'deep' && /^Roughly/.test(ds.deep[1]) && ds.full[0] === undefined, JSON.stringify(ds));
await page.$eval('#quality', e => { e.value = 'quick'; e.dispatchEvent(new Event('change', { bubbles: true })); });
await page.click('#run');
await page.waitForTimeout(500);
await page.waitForFunction(() => document.getElementById('cancel').hidden, null, { timeout: 600000 });
const status = await page.$eval('#status', e => e.textContent);
const frame = page.frames().find(f => f !== page.mainFrame());
const report = frame ? await frame.evaluate(() => document.body.innerText) : '';
check('page: optimize finishes with a report', report.includes('Bernard') && report.includes('Julie'), status);
// result cards list every rune and artifact of the final build, changed or not (player feedback 2026-12-22)
const fb = await page.evaluate(() => (lastRows || []).filter(r => r.steps).map(r => { const a = [...document.querySelectorAll('#changes article')].find(x => x.querySelector('b').textContent === r.name);
  const d = a && [...a.querySelectorAll('details')].find(x => /Full build/.test(x.querySelector('summary').textContent)); return { name: r.name, want: r.steps.length, got: d ? d.querySelectorAll(':scope > div > div').length : -1 }; }));
check('page: result cards show the full build', fb.length > 0 && fb.every(x => x.got === x.want && x.want >= 6), JSON.stringify(fb));
const sl = await page.evaluate(() => [...document.querySelectorAll('#steps article')].map(a => a.querySelectorAll(':scope > div').length));
check('page: change list names every piece', sl.length === fb.length && sl.every((n, i) => n === fb[i].want), JSON.stringify(sl));

// a deep search that ran out of time offers to search that one monster again, and both choices can be undone (Zan 2027-01-02)
const df = await page.evaluate(() => { const keep = JSON.stringify(state), rows = lastRows, real = window.start_run, got = []; window.start_run = () => got.push(JSON.parse($('json').value));
  state.quality = 'deep'; lastRows = JSON.parse(JSON.stringify(rows)); const r = lastRows.find(x => !x.failed && x.ids && !x.locked), i = state.units.findIndex(u => u.name === r.name); r.deep = { text: 'x', wide: { why: [], mains: { 2: 'SPD', 4: 'CD', 6: 'HP%' } } };
  const buttons = () => { drawChanges(lastRows); return [...document.querySelectorAll('.deepfix button')]; }, labels = buttons().map(b => b.textContent), was = JSON.stringify(state.units[i].mains || {});
  buttons()[0].click(); LASTASK.undo(); const undone = !state.units[i].deepSecs && JSON.stringify(state.units[i].mains || {}) === was; buttons()[1].click(); const me = got.map(t => t.units[i]), held = got[0].units.filter((u, j) => j !== i).every(u => u.use_runes || u.locked);
  window.start_run = real; lastRows = rows; LASTASK = null; Object.assign(state, JSON.parse(keep)); render(); drawChanges(rows); return { labels, undone, held, mains: me[0].slot_main, secs: me.map(u => u.deep_seconds), start: me.every(u => u.deep_start && u.deep_start.runes.length === 6 && !u.use_runes), second: me[1].slot_main, clean: !document.querySelector('.deepfix') && !('deep_start' in teamFile().units[i]) }; });
check('page: an unfinished deep search offers a rerun of that monster only', df.labels.length === 2 && /^Keep SPD \/ CD \/ HP% and search up to 4.5 minutes$/.test(df.labels[0]) && df.undone && df.held && JSON.stringify(df.mains) === '{"2":["SPD"],"4":["CD"],"6":["HP%"]}' && df.secs.every(x => x === 270) && df.start && !df.second && df.clean, JSON.stringify(df));

check('page: report has the Sonia-proof note', report.includes('Sonia-proof'), report.slice(0, 200));
// artifact choices for a tank reach the team file, and the page explains the ones that are on
const arts = await page.evaluate(() => { const keep = JSON.stringify(state); Object.assign(state.units[2], { goal: 'tank', locked: false, style: '', dmgFirst: true, vsElem: 'Fire', atkElem: 'Wind', atkW: '50', leftArt: 'bulk', rightArt: 'accuracy' }); render();
  const t = teamFile().units[2], seen = ['dfirst', 'vs', 'atkel', 'atkw', 'left', 'right'].every(x => document.getElementById('u2-' + x)), txt = document.querySelectorAll('.unit')[2].textContent;
  state.units[2].goal = 'speed'; render(); const sp = teamFile().units[2], gone = !document.getElementById('u2-dfirst') && !!document.getElementById('u2-right');
  Object.assign(state, JSON.parse(keep)); render(); return { t, seen, txt: /Damage first: when/.test(txt) && /Built to face Fire/.test(txt), gone, sp }; });
check('page: artifact choices reach the team file', arts.seen && arts.txt && arts.t.damage_first === true && arts.t.vs_element === 'Fire' && arts.t.attack_element === 'Wind' && arts.t.attack_weight === 50 && arts.t.left_artifact === 'bulk' && arts.t.right_artifact === 'accuracy', JSON.stringify(arts.t));
check('page: damage first is for tanks and bruisers, the sides for everyone', arts.gone && !arts.sp.damage_first && arts.sp.right_artifact === 'accuracy', JSON.stringify(arts.sp));
// artifact spares: a number per kind of line, element and type, and numbers saved by an older version carry over
const spares = await page.evaluate(() => { const fields = document.querySelectorAll('#rsparebox .rs').length; const set = (k, v) => { const e = document.getElementById('rs-' + k); e.value = v; e.dispatchEvent(new Event('change', { bubbles: true })); };
  set('SPARE_BOMB', '4'); set('SPARE_WATER', '-2'); const got = reviewSettings(), sum = document.getElementById('rsparesum').textContent;
  localStorage.setItem('sw-review-settings-v1', JSON.stringify({ preset: 'standard', vals: { ARTS_MANY: 7 } })); return { fields, got, sum }; });
check('page: every spares setting has a field and reaches the review', spares.fields === 23 && spares.got.SPARE_BOMB === 4 && spares.got.SPARE_WATER === -2 && /2 changed/.test(spares.sum), JSON.stringify(spares));
await page.reload(); await page.waitForFunction(() => document.querySelectorAll('.unit').length === 3, null, { timeout: 30000 });
const old = await page.evaluate(() => reviewSettings());
check('page: the old spares number carries over', JSON.stringify(old) === '{"SPARE_DEALT":7,"SPARE_TAKEN":7,"SPARE_ADDL":7}', JSON.stringify(old));
check('page: no page errors', errors.length === 0, errors.join(' | ').slice(0, 300));

await browser.close(); server.close();
console.log(`\n${fails.length ? fails.length + ' FAILED: ' + fails.join('; ') : 'ALL PASSED'}`);
process.exit(fails.length ? 1 : 0);
