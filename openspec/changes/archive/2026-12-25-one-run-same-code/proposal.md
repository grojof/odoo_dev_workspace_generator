# One run at a time, on the code of the rehearsal

## Why

- Two runs of one environment wrote the same database and the same checkpoints, and nothing stopped the second.
- The clones of Odoo, OpenUpgrade and OCA are shared. Refreshing them for another client, between the rehearsal and the
  cutover, made the cutover run code that nobody had tried, without a word.
- A full disk was found at a checkpoint, hours into the chain.

## What changes

The driver holds its environment, records the commits of each step and compares them with the last run's, and looks at the
space before it starts. The last two only warn.

## Impact

- `templates.render_run_migration_sh`. An environment gets it when it is generated again.
- Not covered: the client's own code, and the space that PostgreSQL needs.
