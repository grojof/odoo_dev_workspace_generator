# The report and the live view, after a resume

## Why

A chain that fails is resumed with the same command, and that is the normal case. The step log names a run by the source
dump's hash, so the resumed run had the id of the failed one, and both were read as one:

- the `skip` of the second run replaced the `ok` of the first, and only `ok` steps were searched for errors: the report
  said that no step's log held an error;
- the first failure stayed as the outcome, so the live view ended at once.

Besides, only Odoo's own failure was recorded. A failed hook, repair or checkpoint, or Ctrl-C, left the step running
for ever.

## What changes

- Each `run-start` opens a run. A skipped step is read from the run that carried it out.
- The driver records every way out, with its reason.
- The live view shows the client-modules stage too, and only what the running step has logged in this run.

## Impact

- `odoo_dwg/runlog.py`, the driver in `odoo_dwg/templates.py`, `odoo_dwg/workflows/migration.py`. A driver already
  generated keeps recording as before; the report reads both.
