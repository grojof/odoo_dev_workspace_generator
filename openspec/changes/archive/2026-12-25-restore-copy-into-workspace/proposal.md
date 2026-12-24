# Restore a client's copy into a workspace

## Why

To reproduce a client's problem you need its database. The tool restored one only for a migration. For a workspace it
was done by hand: restore, then remember to neutralise. Between the two, a server of 19.0 or later that is running on
the host runs the scheduled jobs of the new database: mail, invoices to the tax agency, bank synchronisation.

The migration's restore takes only `pg_dump -Fc`. Odoo's database manager and Odoo Online give a zip.

## What changes

A menu action restores the backup, puts its filestore in place, neutralises the database, checks it, and only then lets
Odoo see it. It names what the workspace has no code for.

## Impact

- New `odoo_dwg/backup.py`, `planners.plan_restore_copy`, a menu action.
- `tools/verify_restore_copy.py` runs the plan on a real PostgreSQL.
- The migration's own restore does not change.
