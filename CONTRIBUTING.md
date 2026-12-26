# Contributing

New to the code? [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md) follows one team through it from start to finish.

Thanks for helping. A few things keep the tools trustworthy for everyone:

1. **Run the tests before you open a pull request.** `python tests/test_rune_builder.py` and
   `python tests/test_fixture.py`. CI runs them, plus the browser smoke test, on every pull request.
2. **Never commit a real SWEX export** or anything with a player's name, wizard id or guild. Use
   `tests/fixtures/synthetic-export.json`, or extend `tests/make_fixture.py` (then run it and commit both).
3. **Back mechanics with a source.** When you change how the game is modeled (damage, speed, a boss passive),
   say in the pull request where the number comes from (in-game text, a damage log, a calculator you checked against),
   and add a check to `tests/test_rune_builder.py` with the expected value.
4. **Write rules in your own words.** Don't paste text from guides or videos; restate the mechanic and credit
   the source.
5. **Keep the attack bar model in sync.** `team_optimizer.py` carries a copy of `atb_sim.py`'s model; a test fails if
   they drift apart. Change both.
6. **Rebuild the page after changing the tools.** The browser app inlines `team_optimizer.py`, `sw_review.py`,
   `sw_html.py` and the data: `python tools/team-builder/build.py`.
7. **Fetch data lightly.** Network code must stay as gentle as `swarfarm_update.py` (throttled, capped per run, cached,
   official APIs first). This tool complements community sites; it must never scrape one to replace it. See
   "For site owners" in the README.
8. Judgment numbers (cut-offs, weights) belong in the `SETTINGS` tables, not hard-coded, so users can change them.
9. **Add a line to `CHANGELOG.md`** under "Unreleased" when a user would notice the change. Say what is different for them,
   and link the pull request. If you move or rename something that `docs/HOW-IT-WORKS.md` describes, update it too.

## Releasing a version (maintainers)

1. In `CHANGELOG.md`, rename "Unreleased" to the next version with today's date, add a new empty "Unreleased", and update the
   links at the bottom.
2. Merge that, then tag the merge commit `v0.6.0` (or whichever number it is) and publish a GitHub release with that
   version's changelog text.
