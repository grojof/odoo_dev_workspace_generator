# Take in what clients hand over

## Why

- The intake took only `pg_dump -Fc`. Odoo's database manager and Odoo Online give a zip, and many clients send that or
  plain SQL.
- An OCA module counted as the client's own unless its directory was a clone of OCA's. Many clients copy OCA's modules
  into their repository, or send the add-ons without `.git`. Those modules were listed as custom code to port, though
  OCA has them at the target.

## What changes

- The restore of a workspace's copy (`backup.py`) also serves the intake. The driver still takes only a custom-format
  dump, so the intake writes one from the reference.
- OCA's modules are also known by the `website` of their manifest, which OCA requires.

## Impact

- `planners.plan_intake_restore`, `intake.manifest_oca_repo`, two steps of the intake.
- Not covered: Enterprise modules.
