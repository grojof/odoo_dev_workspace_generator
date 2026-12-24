# Design

## How Odoo does not see it

Odoo asks PostgreSQL for the databases of its role that are not templates (`list_dbs`: 12.0-19.0 `odoo/service/db.py`,
20.0 `odoo/modules/db.py`). Both the list of the login page and the scheduled jobs come from it. A database created with
`IS_TEMPLATE true` can be restored and changed like any other.

A temporary name would not do: the jobs run whatever the name is. Refusing connections would refuse the restore too.

## Whose commands run

`dump.sql` goes to `psql`, where a line `\! command` runs in the shell. `\restrict <key>` makes `psql` refuse every
command until it gets the same key. Odoo's own restore does this. The key is new each time. It is tried first against
`psql` alone: one that does not know it ends the step.

Recent versions of `pg_dump` write their own `\restrict` at the start of the dump. It is refused as well, as expected,
and not reported.

## Errors do not stop the restore

A dump of another server has errors that lose no data: roles that are not here, settings of a newer version. As in the
migration's restore, they go to a file, and those of no known class are shown. What does stop it is a dump that was
cut. A plain one gives no error for that, so its last line is looked for.
