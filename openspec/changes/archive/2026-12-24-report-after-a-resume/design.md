# Design

- **The record is written on exit, not at each `die`.** `set -e` and signals leave without passing through `die`, so an
  exit trap is the only place that sees them all. `mark` keeps the running step and whether a failure is already recorded.
- **The run id stays the dump's hash.** Files already written are read better too, without a new column.
- **Not covered:** `kill -9` and a machine that goes down. The step then has a start and no end, as before.
