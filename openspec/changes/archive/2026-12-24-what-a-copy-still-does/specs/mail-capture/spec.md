## MODIFIED Requirements

### Requirement: Mail is captured without losing the way back

The system SHALL offer an action that stops a database's mail leaving the host **without altering any
existing mail configuration**. It SHALL deactivate the active `ir_mail_server` rows, deactivate
`fetchmail_server` rows where that table exists, and add one mail server of its own pointing at the local
capture with a sequence that makes Odoo prefer it.

The added server SHALL be derived from an existing row of that database's own `ir_mail_server`, overriding
only the fields the capture defines, so that it satisfies whatever columns that version of Odoo requires. It SHALL
carry over neither the row's certificate, nor the senders it is limited to, nor its owner.
Where the table has no rows to derive from, the action SHALL add none and SHALL say that Odoo will fall
back to the configuration file.

The action SHALL record, inside the same database, which rows it deactivated and which it added, so the
record survives the dump and restore of every migration step.

Applying it twice SHALL leave the capture in effect: the second application SHALL NOT deactivate the server
the first one added.

A database named by the operator MUST be a valid PostgreSQL database name before any command is built with
it; otherwise the action SHALL stop naming the value.

#### Scenario: A copied production database stops mailing out

- **WHEN** capture is applied to a database whose `ir_mail_server` points at a real SMTP host
- **THEN** that server is deactivated with its host, user and password unchanged, a server pointing at the
  capture is added and preferred, and the next mail Odoo sends appears in Mailpit

#### Scenario: A server with a certificate, or a personal one

- **WHEN** the row the server is derived from authenticates with a certificate, or belongs to a user (19.0)
- **THEN** the capture is added, and takes the mail of every sender

#### Scenario: Capturing twice still captures

- **WHEN** capture is applied to a database it has already captured
- **THEN** the server it added before is still the active one

#### Scenario: An invalid database name is refused

- **WHEN** the operator names `db"; DROP DATABASE x --` as the database to capture
- **THEN** the action stops naming the value, and no command is planned
