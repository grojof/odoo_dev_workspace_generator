## MODIFIED Requirements

### Requirement: Reading the ledger needs no menu; changing it does

The following SHALL be non-interactive commands. They write nothing and print to standard output:

| Command | What it does | Exits non-zero when |
|---|---|---|
| List the findings | Shows id, severity, audience and decision | A finding is still `pending` |
| Show one finding in full | Prints every field of that finding | — |
| Validate the ledger | Checks the ledger against the schema | The ledger is invalid |
| Render a report | Prints the report to standard output, for any report kind and language | — |

Changing the ledger SHALL be a menu action that previews what it will write and asks for confirmation:
- starting a ledger;
- adding findings from a JSON file;
- recording a decision;
- setting a phase's state;
- withdrawing a finding;
- writing the reports into the environment's reports directory.

Between the reading and the writing, another run may have changed the ledger or the environment's decisions on
modules. The system SHALL then keep both: it SHALL write a module's decision over what the file has at that moment, and
SHALL refuse to write a ledger made from an older text.

#### Scenario: Two decisions at once

- **WHEN** two `migrate decide … --write` run at the same time, for two modules
- **THEN** the file has both decisions

#### Scenario: Pending decisions in a script

- **WHEN** the list command is run on a ledger with findings still `pending`
- **THEN** it prints them and exits non-zero, having written nothing
