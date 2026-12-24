# Fail on modules Odoo skips

## Why

Reproduced on 18.0 on 2026-12-24, with `--update all` over four installed modules: one updated, one now marked
`installable: False`, one whose code is gone and one that depends on it. Odoo ended with exit code 0 and left the
last three `to upgrade`, at their old version. Its log says "Some modules have inconsistent states".

The driver looks at the exit code, so it wrote the checkpoint and went on. The module's migration scripts never ran
for that step, and the next step's ran on data they do not expect. The coverage check missed the first case because
it looked for the directory only, and OCA branches keep unported modules there with `installable: False`.

## What changes

- The preflight and the driver count a module marked `installable: False` as missing, and say where it is.
- After each step, a module left `to upgrade` that the step could load fails it.

## Non-goals

- Modules with no code at a step: the coverage already asks the operator about them.

## Impact

- `odoo_dwg/{preflight,templates}.py`. A chain that used to finish may now stop and ask for a decision.
