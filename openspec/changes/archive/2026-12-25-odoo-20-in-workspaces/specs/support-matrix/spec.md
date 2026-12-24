## MODIFIED Requirements

### Requirement: Single authoritative support matrix

The system SHALL declare exactly one support matrix as pure data, covering: the supported host operating
system releases, the minimum Python the tool itself runs on, and — for every Odoo version the tool handles —
the minimum Python, the maximum Python, the recommended interpreter, and the minimum PostgreSQL. No other
module SHALL declare a competing bound for any of these facts.

The matrix SHALL cover every version a workspace hosts, 12.0 to 20.0. A migration chain SHALL accept only the versions
OpenUpgrade migrates to, up to 19.0, and SHALL name them when it refuses another.

#### Scenario: Every supported Odoo version has a complete row

- **WHEN** the matrix is queried for each Odoo version the tool handles
- **THEN** each version yields a minimum Python, a maximum Python, a recommended interpreter and a minimum
  PostgreSQL — a bound for each, carrying the `untested` tier where no official source states one

#### Scenario: 20.0 in a workspace and in a chain

- **WHEN** a workspace is asked for 20.0, and a migration from 18.0 to 20.0
- **THEN** the workspace is planned with a Python from 3.12 to 3.14 and PostgreSQL 16 or later, and the migration is
  refused, naming 19.0 as its last version

#### Scenario: A version outside the matrix is rejected, not guessed

- **WHEN** the matrix is queried for an Odoo version it does not declare
- **THEN** the lookup reports the version as unsupported rather than falling back to a default bound
