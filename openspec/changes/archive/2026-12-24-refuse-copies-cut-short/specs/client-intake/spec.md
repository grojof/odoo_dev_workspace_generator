## MODIFIED Requirements

### Requirement: A client dump is restored into a reference nobody modifies

The system SHALL offer an action that restores a client's custom-format dump into a database it names the
reference, and that it SHALL NOT modify afterwards: every copy the operator works on is taken from it.

The restore SHALL:
- not carry the dump's owners or grants;
- drop nothing that exists: an existing database of that name SHALL be refused;
- verify the tables and views restored against the dump's table of contents: a difference SHALL be a finding of
  high severity;
- fail when it does not reach the end (stopped, or given a cut dump), and remove the database it had created:
  such a restore leaves every table and no rows.

Every error `pg_restore` reports SHALL be classified against a declared list of known classes. Each class
states why it loses no data, and the source that shows it. An error of no known class SHALL be recorded
as a finding of high severity, never passed over. The first known class is an aggregate built on
`array_cat(anyarray)`: PostgreSQL 14 changed `array_cat` to `anycompatiblearray`, the aggregate stores no
data, and code that uses it recreates it when it runs.

#### Scenario: A dump from PostgreSQL 12 restored on 16

- **WHEN** the dump defines `CREATE AGGREGATE … (SFUNC = array_cat, STYPE = anyarray)`
- **THEN** the restore reports that one error as the known class, with its reason, and records a finding of
  low severity, and every table and view of the table of contents is present

#### Scenario: A restore cut short

- **WHEN** `pg_restore` is killed half-way, or the dump is incomplete
- **THEN** the action fails with its last lines, the database is removed, nothing is recorded, and the action can
  be run again with the same name

#### Scenario: An error nobody has seen

- **WHEN** `pg_restore` reports an error matching no known class
- **THEN** the error is recorded as a finding of high severity with its text, and the action says the
  reference may be incomplete
