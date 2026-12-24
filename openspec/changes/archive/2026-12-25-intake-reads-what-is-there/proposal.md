# The intake reads what is there

## Why

Steps of the intake answered wrong without an error, and people decide on their answers:

- the audit of the client's own modules counted no print of any document. Odoo's web client downloads every PDF through
  `POST /report/download`, whose address does not name it (`addons/web/controllers/report.py`), so a document in daily
  use could be labelled as not used;
- an `addons_path` on several lines was read up to the first, and its modules were reported without code;
- every active job was reported as past its call;
- a filestore of another database was taken;
- running a step on a newer copy left the old figures in the ledger, with the new ones in its tables;
- two `migrate decide --write` at once lost a decision.

A directory with `_` or `.` in its name, and changes without a commit, stopped the classification. And the audit did not
see that a unique index was missing in 19.0, and reported long names as missing from 17.0 on.

## What changes

Each is read as Odoo writes it, and what cannot be known is said to be unknown.

## Impact

- `intake.py`, `audit.py`, `findings.record`, `system.held`, and the steps that use them.
