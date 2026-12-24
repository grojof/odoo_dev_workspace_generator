## MODIFIED Requirements

### Requirement: A read-only role sees no secret

The system SHALL offer an action that creates a role on the reference database with these limits:
- it can read that database only: it is granted nothing in any other. PostgreSQL lets every role connect to every
  database, so it can still see the names of another's tables;
- it can `SELECT` only, sequences included — reading where a sequence stands, never advancing it, because a
  wizard leaves no rows and its id sequence is the only trace that it was ever used;
- its transactions are read-only by default;
- it cannot create temporary tables;
- it cannot read a declared catalogue of secret columns: user passwords, PINs, API and two-factor keys, mail and
  fetchmail passwords, payment provider keys and saved cards, what a neutralisation recorded, gift card codes, API and IAP tokens, webhook
  addresses, tax certificate keys and passwords, portal access tokens, `ir_config_parameter.value`, and
  attachment contents;
- it cannot read a view, materialized or not, that reads one of those columns, by name, as part of a whole row, or
  through another view: a view reads with its owner's rights.

Tables holding a secret column SHALL be granted column by column, so that `SELECT *` on them fails rather
than leaking.

The role's password SHALL be random. It SHALL be written only to the operator's `~/.pgpass`, with mode
`600`, and SHALL never be printed.

#### Scenario: A hidden column

- **WHEN** the role selects `password` from `res_users`, or `value` from `ir_config_parameter`
- **THEN** PostgreSQL refuses it with a permission error

#### Scenario: A view that renames a hidden column

- **WHEN** a client's module defines a view with `password AS note` over `res_users`, and another over that one
- **THEN** PostgreSQL refuses the role both, and a view over the same table that reads no secret stays readable

#### Scenario: A write, even with read-only switched off

- **WHEN** the role sets `default_transaction_read_only` off and runs an `UPDATE` in a read-write
  transaction
- **THEN** PostgreSQL refuses it with a permission error
