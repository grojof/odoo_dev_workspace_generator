## MODIFIED Requirements

### Requirement: Declared unique and check constraints missing from PostgreSQL are found

The audit SHALL list, as a finding, each `ir_model_constraint` row of type `u` of an installed module
whose table exists, when neither a constraint nor an index of that name exists. So SHALL it each unique index, which
19.0 and 20.0 record with type `i`; the plain indexes, of the same type, SHALL not be read. Foreign-key rows SHALL not
be read.

A name over 63 characters SHALL be compared as the database has it: its first 63, as PostgreSQL cuts it, or its first
54 and a checksum, as Odoo does from 17.0 on.

#### Scenario: A constraint OpenUpgrade could not add

- **WHEN** `ir_model_constraint` records `account_journal_code_company_uniq` for an installed module and PostgreSQL has no constraint or index of that name
- **THEN** it is reported with its model and definition

#### Scenario: Two invoices with one number, in 19.0

- **WHEN** `ir_model_constraint` records the unique index `account_move_unique_name` and PostgreSQL does not have it
- **THEN** it is reported

#### Scenario: A name longer than PostgreSQL keeps

- **WHEN** a recorded constraint name is 70 characters and PostgreSQL has a constraint named with its first 63
- **THEN** it is not reported
