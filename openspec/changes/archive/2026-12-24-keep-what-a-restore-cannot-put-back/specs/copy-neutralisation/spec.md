## MODIFIED Requirements

### Requirement: Production settings come back only when explicitly asked

The system SHALL offer an action that restores a neutralised database's recorded values. It SHALL run
**only when the operator chooses it and types its confirmation phrase**. No migration step, driver, seed,
workspace action or other flow SHALL call it.

It SHALL:
- put back exactly the recorded original values;
- restore the mail capture through the mail capture's own restore;
- remove its record once everything it names has been dealt with.

A recorded value whose table, column or row no longer exists, because a migration moved it, SHALL NOT be lost
with the record. The action SHALL keep it in a table of the database (`odwg_not_restored`) with production's
value, and SHALL name, after the restore, each table and column, its rows and what is gone. It SHALL NOT print
the values, which may be secrets.

A row that did not exist in production SHALL be left as neutralised and named, for the operator to decide.
This covers a cron created by a migration step, and any row first recorded after the source database's
first neutralisation.

Where no neutralisation is recorded, the action SHALL say so and change nothing.

#### Scenario: A migrated database opened for testing stays neutralised

- **WHEN** a migration chain finishes and the resulting database is opened on the development host
- **THEN** it is still neutralised, and nothing restored it

#### Scenario: The day of the cutover

- **WHEN** the operator restores the migrated database and types the phrase
- **THEN** the production crons are active again with the state they had, the tax integration is back in
  production mode, `web.base.url` and `database.uuid` are production's, mail flows through the client's
  own servers, and the crons the migration created are listed as left off

#### Scenario: A setting the migration moved to another table

- **WHEN** the recorded column of a tax integration no longer exists in the migrated database
- **THEN** the other values are put back, the action warns that this one was not, and its production value can be
  read in `odwg_not_restored`

#### Scenario: Nothing recorded

- **WHEN** restore is run on a database that was never neutralised
- **THEN** it reports that no neutralisation is recorded and changes nothing
