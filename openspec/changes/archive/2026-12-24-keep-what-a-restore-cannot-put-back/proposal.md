# Keep what a restore cannot put back

## Why

The restore of a neutralised database skips a recorded value when its column or row no longer exists. After a
migration that is common: settings move to other models. It said so in a PostgreSQL notice, which the quiet apply does
not print, showed `[OK]`, and then dropped the record, the only copy of production's value. The operator learnt on
the day of the cutover, from what did not work.

## What changes

- Those values are kept in a table, `odwg_not_restored`, with production's value.
- The restore raises a warning, which the quiet apply prints, and the action names each one afterwards.
- A mail server gone since the capture is a warning too.

## Non-goals

- Finding the new place of a value: it depends on the module and the version.

## Impact

- `odoo_dwg/{neutralise,egress}.py`, `odoo_dwg/workflows/common.py`. The migrated database may end with one table of
  the tool's, which the operator drops.
