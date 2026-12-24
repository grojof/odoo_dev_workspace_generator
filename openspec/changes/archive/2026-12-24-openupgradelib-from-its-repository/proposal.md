# openupgradelib from its repository

## Why

OpenUpgrade 18.0's `base` calls `openupgrade.add_inherits_parent_xmlids` since 2026-10-20 (OCA/OpenUpgrade 591f248).
On 2026-12-24 the last release on PyPI, 3.13.7, does not have it: 3.14 exists only as a tag. The environment cloned
the head of OpenUpgrade and installed the library from PyPI, so every new environment to 18.0 or later stopped at
`base`.

OpenUpgrade installs the head of the library's repository, in `test-requirements.txt` and in its CI.

## What changes

- The library comes from the head of its repository.
- An environment already created gets it when it is generated again, without rebuilding its virtualenv.

## Impact

- `odoo_dwg/planners.py`.
- The head also has fixes 3.13.7 does not, one of them for rows `merge_records` lost in many2many tables.
- The library is no longer a fixed release, as the OpenUpgrade checkout is not: both are the heads OCA tests together.
