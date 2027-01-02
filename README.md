# SW Account Manager

Summoners War rune and team optimizer: reviews your rune box from a SWEX export, builds teams for RTA, siege and PvE, and checks PvE speed teams' planned kills with an expected success rate. Runs in the browser.

Not affiliated with or endorsed by Com2uS. Summoners War is a trademark of Com2uS.

**Just want to use it?** Start with the [kit page](kit/README.md): the Team builder, the full kit as a zip, and the artifact guide.

## What's here

| Path | What it does |
| --- | --- |
| `tools/sw_review.py` | Rune and artifact review: a keep / sell / finish-rolling verdict for every rune, rune score, current / max / max-with-held-grinds efficiency, gem and grind priorities, and gaps. Judges your runes against your own in-use runes, slot by slot. Writes an offline HTML report plus CSVs. Standard library only. |
| `tools/team_optimizer.py` | Team optimizer: the best runes and artifacts for a team from your whole box, with goals (speed, damage, bruiser, tank), set and slot rules, stat floors, shared rune pools, simulated turn order, kill checks and an expected success rate for PvE. Needs numpy. |
| `tools/atb_sim.py` | Attack bar / turn order simulator (fills, boosts, speed buffs, cooldowns, overfill). |
| `tools/sw_html.py` | HTML pages for the review and team reports. |
| `tools/swarfarm_update.py` | Refreshes monster data from SWARFARM for new monsters or balance patches, politely rate-limited. |
| `tools/team-builder/` | The browser app: `app.html` is the page template, `build.py` inlines the Python tools and data into one page that runs them with Pyodide. `pve.json` holds enemy and boss stats (HP, DEF, speed, RES, element, passives) for every wave of the Cairos dungeons at Abyss Hard, Dimension Hole and rift raids. |
| `tools/monster-data.json.gz`, `tools/team-data.json.gz` | Monster base stats, skills, skill-ups and leader skills, built from SWARFARM. |
| `tests/` | Regression tests, a synthetic export fixture and a browser smoke test. |
| `RULES.md` | The rune and game rules the tools follow, in plain words. |
| `docs/HOW-IT-WORKS.md` | A walkthrough of the code, following one team from the export to the report. Start here if you want to read or change the code. |
| `CHANGELOG.md` | What changed in each version. |

## Quick start

You need Python 3.10+ (numpy for the optimizer) and a JSON export from [SWEX (Summoners War Exporter)](https://github.com/Xzandro/sw-exporter).

```sh
pip install numpy

# rune box review: writes rune-review-output/ next to the export
python tools/sw_review.py my-export.json --offline

# team optimizer: print an example team file, edit it, then run it
python tools/team_optimizer.py my-export.json --example > team.json
python tools/team_optimizer.py my-export.json --team team.json
```

**Build styles.** A monster in a team file can carry `"style"` (for example `"tanky_bruiser"`, `"crit_bruiser"`, `"res_acc_wall"`) instead of exact numbers. The style sets the goal and soft targets: a build short of a target scores lower but is still allowed. `"style_targets"` changes or drops targets and `"style_strength"` is `lean`, `firm` (default) or `must` (targets become floors; the default in PvE, Temple of Chaos, siege offense, arena and World Guild Battle offense, while RTA, siege defense and World Guild Battle defense (`"side": "defense"`) stay soft). The player picks the style; the tools never recommend one for a monster. See `STYLES` in `tools/team_optimizer.py`.

`python tools/sw_review.py --help` and `python tools/team_optimizer.py --help` list every option. The review's judgment numbers (percentile cut-offs, speed thresholds, artifact weights) are settings: `--list-settings`, `--preset lenient|standard|strict`, or `--set KEY=VALUE`.

### The browser app

```sh
python tools/team-builder/build.py
# open dist/build/kit/team-builder.html in a browser
```

The page carries the tools and data inside it and loads Pyodide (Python in the browser) from the jsDelivr CDN. Load your export and it runs the review and the optimizer locally: your export never leaves your computer.

## Tests

```sh
python tests/test_rune_builder.py     # unit and rule checks, a few seconds
python tests/test_fixture.py          # review + team build end to end on the synthetic export
python tests/make_fixture.py --check  # the committed fixture matches its generator

# browser smoke test (needs Node and Playwright)
python tools/team-builder/build.py
npm install playwright && npx playwright install chromium
node tests/page_smoke.mjs
```

`tests/fixtures/synthetic-export.json` is made up by `tests/make_fixture.py` from a fixed random seed; it holds no real account data. Please never commit a real export: it identifies your account.

`test_rune_builder.py <export.json>` also runs checks that need a real export. The pinned team regressions (`SW_REFERENCE_EXPORT=1`) are tied to the maintainer's private reference export, so they only pass on that file.

CI runs the Python tests and the browser smoke test on every pull request.

## For site owners

This is a free, community-maintained engine, built to work alongside the sites the community already relies on
(SWARFARM, SWGT, swcalc.cz and others) rather than to replace them. It holds no database of its own beyond the monster
data it needs to calculate. The data, logs and rankings those sites collect stay theirs.

If you run one of those sites, you're welcome to plug the engine into your own data: run the review or optimizer on
your users' uploads, feed it your enemy stats or logged teams, or build premium features on top. The MIT license
allows all of that. Issues and pull requests that make integration easier are very welcome, for example a cleaner
input format or a hook for your data.

**Fetching data politely.** The only network access in the tools is `tools/swarfarm_update.py`. It looks up only
monsters missing from the bundled data, or ones a balance patch changed, at one request every 1.5 seconds with a hard
cap of 50 requests per run, a generic User-Agent, and it stops on errors. Please keep any data fetching you add at least
that light: prefer a site's official API or export, cache what you fetch, and never pull a site's data wholesale to
rebuild what it offers.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

- Monster and skill data: [SWARFARM](https://swarfarm.com) (bestiary API). Thank you to the SWARFARM team.
- Export format: [SWEX](https://github.com/Xzandro/sw-exporter) by Xzandro.
- With thanks to MozesSW and jx9, whose videos and guides taught much of the game knowledge behind these rules. The rules here are restated in our own words; any mistakes are ours.
- The Sonia-proof build option follows Mark Nachazel's [Sonia proof calculator](https://github.com/marknach/sonia-proof-calculator) (the idea and the threshold; no code was copied).
- PvE enemy and boss stats (`tools/team-builder/pve.json`): from [SWGT](https://swgt.io). Dimension Hole level 5 was replaced on 2026-12-23 with stats measured in real runs (most HP is 15-35% lower than SWGT listed); levels 1 to 4 are still SWGT's. Sacreon's phase 1 DEF includes its +50% passive. Speed tick and damage checks were compared against SWGT and swcalc.cz.

## License

[MIT](LICENSE)
