# The read-only role sees no secret

## Why

The role an auditor, or an AI, reads a client's copy with is meant to see no secret. On real 17.0, 18.0 and 19.0
databases it could read `res_users_apikeys.key`, `auth_totp_device.key`, `payment_token.provider_ref` and others,
whose names the rule did not know. And a view reads with its owner's rights: one that renamed a hidden column
handed it over.

## What changes

- The catalogue covers what Odoo 17.0 to 20.0 reserves to administrators, by name and by table.
- A view that reads a hidden column, a whole row that has one, or another such view, is not granted.
- The audit's check of required fields counts what the role may read and names the rest; one hidden column used to
  leave the whole check unread.
- The specification no longer says that the role cannot connect to another database.

## Non-goals

- Secrets in free text: notes, mails, the code of a server action. The documentation says so.
- Keeping the role out of the other databases: see the design.

## Impact

- `odoo_dwg/{intake,audit}.py`, `odoo_dwg/workflows/{intake,checks}.py`. An existing role changes when the action is run again.
