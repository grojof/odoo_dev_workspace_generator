# Refuse copies cut short

## Why

Two copies could be incomplete and be taken for whole. Both reproduced on 2026-12-24, PostgreSQL 16.16:

- **The reference database.** Killing `pg_restore`, or giving it half a dump, left 371 tables with 0 rows. The step
  ended with exit code 0, because `|| true` lets the errors be classified afterwards, and a killed process writes
  none. The count of tables did not help: it included the table of contents' comments, so it expected 725 tables of
  371 and warned every time.
- **The working database's attachments.** The driver linked the reference's files only when the working database had
  no filestore. A second run in the same environment, as a cutover after a rehearsal, kept the first one's.

## What changes

- The restore fails when it does not reach the end, and removes the database it has just created.
- Tables and views are counted, in the dump and in the database, and a difference is a finding of high severity.
- The driver links the reference's files at every restore. The copies opened for testing are linked under another
  name until they are whole.
- The driver restores with `--no-acl`, as the intake does.

## Non-goals

- Counting rows: a restore that reaches the end reports every table whose data failed.

## Impact

- `odoo_dwg/{intake,planners,templates}.py`, `odoo_dwg/workflows/intake.py`.
