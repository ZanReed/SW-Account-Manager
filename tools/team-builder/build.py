"""Builds the team builder page: python tools/team-builder/build.py

Writes <TB_WORK>/build/kit/team-builder.html, one self-contained page (data and Python sources inlined; Pyodide is
loaded from the jsDelivr CDN). Open it in a browser, no server needed. TB_WORK defaults to dist/ at the repository root.

Inputs beside this file: app.html (the page template) and pve.json (PvE enemy and boss stats for the Cairos,
Dimension Hole and raid pickers, from SWGT). Optional, left out of the repository (see local/README.md):
  local/pve.json      overrides pve.json
  local/logged.json   logged reference teams for the "logged teams" picker
  TB_PYODIDE=<folder> a local Pyodide runtime: also builds the artifact variant that carries its own runtime
"""
import base64, gzip, json, sys, os, re
HERE = os.path.dirname(os.path.abspath(__file__))
S = os.path.dirname(HERE) + '/'                       # tools/
ROOT = os.path.dirname(os.path.dirname(HERE))
W = os.environ.get('TB_WORK', os.path.join(ROOT, 'dist'))
src = os.environ.get('TB_SRC', os.path.join(HERE, 'app.html'))
os.makedirs(W + '/test', exist_ok=True)
html = open(src, encoding='utf-8').read()
sys.path.insert(0, S)
def _optional(name, fallback=None):
    for p in (os.path.join(HERE, 'local', name), fallback):
        if p and os.path.exists(p):
            return json.load(open(p, encoding='utf-8'))
    return {}
_pve = _optional('pve.json', os.path.join(HERE, 'pve.json'))
for _c in _pve.values():
    for _d in _c.values():
        for _st in _d.values():
            for _e in _st:
                _e['n'] = re.sub(r'\s*\[translated.*?\]', '', _e['n']); _e['n'] = re.sub(r'\s*-\s*Abyss$', '', _e['n']).replace('Pure ', '')
assert '/*PVEDATA*/{}' in html
html = html.replace('/*PVEDATA*/{}', json.dumps(_pve, separators=(',', ':'), ensure_ascii=False))
import team_optimizer as _T
import sw_review as _RV
assert '/*REVSETTINGS*/{}' in html
html = html.replace('/*REVSETTINGS*/{}', json.dumps(_RV.settings_schema(), separators=(',', ':')))
_logged = _optional('logged.json')
assert '/*LOGGED*/{}' in html
html = html.replace('/*LOGGED*/{}', json.dumps(_logged, separators=(',', ':'), ensure_ascii=False))
assert '/*OPTSETTINGS*/{}' in html
html = html.replace('/*OPTSETTINGS*/{}', json.dumps(_T.settings_schema(), separators=(',', ':')))
assert '/*STYLES*/{}' in html
html = html.replace('/*STYLES*/{}', json.dumps(_T.styles_schema(), separators=(',', ':')))
assert '/*CRITDATA*/{}' in html
html = html.replace('/*CRITDATA*/{}', json.dumps({'names': sorted(_T.ALWAYS_CRIT), 'only': {k: sorted(v) for k, v in _T.ALWAYS_CRIT_ONLY.items()}, 'passive': sorted(_T.ALWAYS_CRIT_PASSIVE), 'bombs': sorted(_T.BOMB_SKILLS), 'bombSize': _T.BOMB_SIZE}))
opt = open(S + 'team_optimizer.py', 'rb').read(); swh = open(S + 'sw_html.py', 'rb').read()
rev = open(S + 'sw_review.py', 'rb').read()
mon = gzip.open(S + 'monster-data.json.gz', 'rt', encoding='utf-8').read().replace('</', '<\\/').replace('<!--', '<\\!--')
data = gzip.open(S + 'team-data.json.gz', 'rt', encoding='utf-8').read()
data = json.dumps(json.loads(data), separators=(',', ':'), ensure_ascii=False).replace('</', '<\\/').replace('<!--', '<\\!--')
embed = ('<script type="application/json" id="team-data">' + data + '</script>\n'
         '<script type="text/plain" id="src-optimizer">' + base64.b64encode(opt).decode() + '</script>\n'
         '<script type="text/plain" id="src-html">' + base64.b64encode(swh).decode() + '</script>\n'
         '<script type="text/plain" id="src-review">' + base64.b64encode(rev).decode() + '</script>\n'
         '<script type="application/json" id="mon-data">' + mon + '</script>')
assert '<!--EMBED-->' in html
single = html.replace('<!--EMBED-->', embed)
os.makedirs(W + '/build/kit', exist_ok=True); os.makedirs(W + '/build/artifact', exist_ok=True)
open(W + '/build/kit/team-builder.html', 'w', encoding='utf-8').write(single)
# artifact: data and sources beside the page
open(W + '/build/artifact/index.html', 'w', encoding='utf-8').write(html.replace('<!--EMBED-->', ''))
open(W + '/build/artifact/team-data.json', 'w', encoding='utf-8').write(json.dumps(json.loads(gzip.open(S + 'team-data.json.gz', 'rt', encoding='utf-8').read()), separators=(',', ':'), ensure_ascii=False))
open(W + '/build/artifact/sw_review.py', 'wb').write(rev); open(W + '/build/artifact/monster-data.json', 'w', encoding='utf-8').write(gzip.open(S + 'monster-data.json.gz', 'rt', encoding='utf-8').read())
open(W + '/build/artifact/team_optimizer.py', 'wb').write(opt); open(W + '/build/artifact/sw_html.py', 'wb').write(swh)
# artifact ships its own worker file and Python runtime
a=html.index("const WORKER_SRC = `")+len("const WORKER_SRC = `"); z=html.index("`;\nlet blobWorker")
open(W + '/build/artifact/worker.js','w',encoding='utf-8').write(html[a:z].replace('\\`','`'))
PY = os.environ.get('TB_PYODIDE')
if not PY:
    print({f: os.path.getsize(W + '/build/kit/' + f) for f in os.listdir(W + '/build/kit')}); sys.exit(0)
PY = PY.rstrip('/') + '/'
# The artifact page carries its data, sources and the runtime's binary files in itself (2026-12-21): one user's Firefox could
# not fetch the page's own files. Scripts still come from the own folder, or from the CDN when that fails.
_g = lambda raw: base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode()
_whl = [f for f in os.listdir(PY) if f.startswith('numpy-') and f.endswith('.whl')][0]
# The artifact page stays small (a large page fails the review that lets people outside the organization open it).
# Its data lives in own files; emb/<id>.js carries the same data as a script for browsers that refuse the fetch.
os.makedirs(W + '/build/artifact/emb', exist_ok=True)
def _emb(i, s): open(W + '/build/artifact/emb/' + i + '.js', 'w', encoding='ascii').write('(window.__EMB=window.__EMB||{})[' + json.dumps(i) + ']="' + s + '";\n')
_emb('team-data', _g(json.dumps(json.loads(gzip.open(S + 'team-data.json.gz', 'rt', encoding='utf-8').read()), separators=(',', ':'), ensure_ascii=False).encode()))
_emb('mon-data', _g(gzip.open(S + 'monster-data.json.gz', 'rb').read()))
_emb('src-optimizer', _g(opt)); _emb('src-html', _g(swh)); _emb('src-review', _g(rev))
_emb('rt-wasm', _g(open(PY + 'pyodide.asm.wasm', 'rb').read())); _emb('rt-lock', _g(open(PY + 'pyodide-lock.json', 'rb').read()))
_emb('rt-stdlib', base64.b64encode(open(PY + 'python_stdlib.zip', 'rb').read()).decode()); _emb('rt-numpy', base64.b64encode(open(PY + _whl, 'rb').read()).decode())
embed_art = ''
art = html.replace('<!--EMBED-->', embed_art).replace('/*OWN*/false', '/*OWN*/true')
open(W + '/build/artifact/index.html', 'w', encoding='utf-8').write(art)
# local test copies: Pyodide served from localhost
m = re.search(r'/\*BASES\*/\[[^\]]*\]', html); assert m
CSP = '<meta http-equiv="Content-Security-Policy" content="default-src \'self\' \'unsafe-inline\'; script-src \'self\' \'unsafe-inline\' \'wasm-unsafe-eval\'; connect-src \'self\'; worker-src \'self\' blob:; style-src \'self\' \'unsafe-inline\'; font-src *">'
open(W + '/test/single.html', 'w', encoding='utf-8').write(single.replace(m.group(0), '["http://localhost:8123/pyodide-full/"]'))
# the artifact test copy: strict policy (own files only) and NO working CDN, to prove the bundled runtime is enough
open(W + '/test/index.html', 'w', encoding='utf-8').write(art.replace(m.group(0), '["http://localhost:8123/nowhere/"]').replace('<head>', '<head>' + CSP, 1))
# a copy that imitates a browser where the page's own files cannot be reached at all: no 'self' anywhere, no network requests,
# scripts only inline, from blob: or from the stand-in CDN on another port
CSP_FF = '<meta http-equiv="Content-Security-Policy" content="default-src \'unsafe-inline\'; script-src \'self\' \'unsafe-inline\' \'wasm-unsafe-eval\' blob: http://localhost:8124; connect-src \'none\'; worker-src blob:; style-src \'unsafe-inline\'; font-src *">'
open(W + '/test/ff.html', 'w', encoding='utf-8').write(art.replace(m.group(0), '["http://localhost:8124/pyodide-full/"]').replace('<head>', '<head>' + CSP_FF, 1))
for f in ('team-data.json', 'team_optimizer.py', 'sw_html.py', 'sw_review.py', 'monster-data.json', 'worker.js'):
    open(W + '/test/' + f, 'wb').write(open(W + '/build/artifact/' + f, 'rb').read())
os.makedirs(W + '/test/emb', exist_ok=True)
for f in os.listdir(W + '/build/artifact/emb'): open(W + '/test/emb/' + f, 'wb').write(open(W + '/build/artifact/emb/' + f, 'rb').read())
print({f: os.path.getsize(W + '/build/kit/' + f) for f in os.listdir(W + '/build/kit')})
