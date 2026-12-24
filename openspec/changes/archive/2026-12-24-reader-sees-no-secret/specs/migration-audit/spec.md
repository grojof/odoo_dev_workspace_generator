## MODIFIED Requirements

### Requirement: Required fields left empty are found

The audit SHALL count, for each stored, required, non-x2many field of a non-transient model, the records
holding no value:
- for a column that is not `NOT NULL`, a NULL value;
- for a binary field, no attachment for that record and field, and a NULL column where one exists.

Fields empty on active records, or on a table without an `active` column, SHALL be findings. Fields empty
only on archived records SHALL be information. Every identifier in the counting query SHALL be validated
and quoted.

A column the connected role may not read, as the read-only role of a client copy may not read a secret, SHALL be
named and left out of the count. The check SHALL then not be reported as clean.

#### Scenario: A certificate without its file

- **WHEN** a required binary field of a regular model has no attachment for one record
- **THEN** that model and field are reported with a count of 1

#### Scenario: Only archived records

- **WHEN** a required field is NULL only on records whose `active` is false
- **THEN** it is reported as information, and does not raise the exit code

#### Scenario: A secret, read with the role of a client copy

- **WHEN** the audit runs as that role and a required field it may not read can hold no value
- **THEN** the other required fields are counted, that one is named as not checked, and with nothing else found the
  exit code is 2
