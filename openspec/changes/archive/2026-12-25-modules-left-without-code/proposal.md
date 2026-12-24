# Modules left without code

## Why

A whole chain 12.0 to 18.0 from Odoo's demo data ended with `account_statement_import_file` "to upgrade" and no code.
Odoo reports "Some modules have inconsistent states" at every update from then on.

It starts as `account_bank_statement_import`, which Odoo 12.0 shipped. OpenUpgrade 14.0 renames it to a module of
OCA/bank-statement-import. Coverage said "is not renamed — Odoo dropped it; OpenUpgrade removes it": all three false.
Nothing named the module at the end.

Retiring it afterwards worked, with a `dropped` decision and `--redo-modules`. That run showed another fault: after a
stage with nothing to carry, `--redo-modules` did not restore the target checkpoint, so it ran without the tables the
driver keeps for it.

## What changes

- Coverage tells a module given away from one Odoo dropped, and names its repository. It no longer says that OpenUpgrade
  removes them.
- The client-modules stage names each module installed without code that no decision names.
- `--redo-modules` always restores the target checkpoint.

## Impact

- `odoo_dwg/preflight.py`, `carry.py`, `templates.py`. An environment already generated needs generating again.
- Nothing new blocks a chain: most clients have these modules because Odoo installed them by itself.
