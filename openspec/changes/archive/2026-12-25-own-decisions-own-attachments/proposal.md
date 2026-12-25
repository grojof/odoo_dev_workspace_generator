# The driver applies its own decisions, and the migrated database opens with its attachments

## Why

Found while checking the documentation against the code:

- The driver keyed the decisions by module only. With several pairs of versions in one file, as the documentation offers, a
  decision for another pair let a module with no code through.
- Without an intake the steps use Odoo's default directory, and `open_for_testing.sh` used the environment's: the migrated
  database opened without its attachments.

## What changes

Both do what the documentation says. An environment gets it when it is generated again.
