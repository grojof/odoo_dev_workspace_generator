## ADDED Requirements

### Requirement: Restore a client's backup into a workspace

The system SHALL offer, for an existing workspace, an action that restores a client's backup into a new database, with
its attached files, and neutralises it. It SHALL accept, recognised by content and not by name:
- the zip of Odoo's database manager, whose `dump.sql` may be compressed or under other directories;
- a custom-format dump;
- a plain SQL dump, compressed or not.

**Odoo SHALL NOT see the database before it is neutralised.** It SHALL be created as a template, which Odoo leaves out
of the databases it lists and runs scheduled jobs for. The last step SHALL check that nothing in it can act on the
outside, and only then make it an ordinary database. A plan that stops before SHALL leave it hidden, or remove it when
the restore itself did not finish, and SHALL say how to delete what is left.

A backup is data of others:
- commands for `psql` inside a plain dump SHALL be refused, and said; where `psql` cannot refuse them, the action SHALL
  stop before reading the backup;
- from an archive, only entries named as Odoo names its attached files SHALL be written, all under the filestore.

It SHALL refuse a backup whose manifest names a version the workspace does not have, and SHALL NOT replace a database or
a filestore that exists. A backup that was cut SHALL stop the plan and leave no database.

After it, it SHALL name the installed modules that are in none of the version's add-ons directories, the restore errors
of no known class, and the command that opens the database. When the database is of another version than the chosen
one, it SHALL say so and not give the command.

#### Scenario: A backup downloaded from Odoo Online

- **WHEN** the operator gives a zip with `dump.sql`, `manifest.json` of 18.0 and `filestore/`, in a workspace with 18.0
- **THEN** the database is restored with its attachments, neutralised, and visible to Odoo, and the Enterprise modules
  the workspace has no code for are named

#### Scenario: The neutralisation fails

- **WHEN** a step after the restore fails
- **THEN** the database is not among those Odoo lists, so no server runs its scheduled jobs, and the operator is told how
  to delete it

#### Scenario: A plain dump with a command for the shell

- **WHEN** `dump.sql` has a line `\! curl …`
- **THEN** the command does not run, and the action says that the backup had it

#### Scenario: A backup cut while downloading

- **WHEN** the dump has no last line, or its archive is damaged
- **THEN** the plan stops, and the database it had created is removed
