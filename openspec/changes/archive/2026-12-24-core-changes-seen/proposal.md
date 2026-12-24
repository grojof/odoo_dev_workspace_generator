# The changes to a client's core that went unseen

## Why

The source a client's modules run on is built from the commit this step records, and its patches are ported from what it
lists. Two cases gave a wrong answer with `info` severity:

- only `addons/` and `odoo/addons/` were compared: a patched `odoo/models.py` was "0 files differ";
- Odoo's packages move the modules of `addons/` into `odoo/addons/`. Nothing matched, and the commit with fewest files
  won: the official 18.0 nightly of 2026-12-24 was recorded as a commit of 2026-11-11, the oldest one compared.

## What changes

- All of `odoo/` is compared. An archive without it is told.
- A package is recognised by what its build appends to `odoo/release.py`, and its paths are read as the repository has
  them. When it names its commit, that is the one compared.
- What the Debian build rewrites is counted apart. The modules that are not in the repository are named, once each.

## Impact

- `odoo_dwg/intake.py`, `odoo_dwg/system.py`, `odoo_dwg/workflows/intake.py`.
