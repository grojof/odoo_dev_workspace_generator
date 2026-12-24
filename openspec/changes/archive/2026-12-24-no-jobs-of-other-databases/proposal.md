# No scheduled jobs of databases nobody opened

## Why

A generated `odoo.conf` names no database and has one thread for scheduled jobs. Up to 18.0 that thread runs the jobs of
the databases the server has open (`registries.d`). From 19.0 on it runs those of `cron_database_list()`: with no
`db_name`, every database the role owns. All workspaces and client copies on a host share that role. Measured with a
real 19.0 and nothing opened: the jobs of eight databases ran.

## What changes

- From 19.0 on, `max_cron_threads = 0`, with the command that runs the jobs of one database.

## Non-goals

- Neutralising those copies: it is a separate action, and a copy may be there to be compared with production.

## Impact

- `odoo_dwg/templates.py`. Existing workspaces get it with *Refresh generated files*.
