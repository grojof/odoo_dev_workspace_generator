## MODIFIED Requirements

### Requirement: Egress control and mail capture readiness

`provision check` SHALL report, without changing anything:
- whether OpenSnitch is installed and its service is running, and which hardened settings the running
  configuration does not have;
- whether Mailpit is installed and its service is running, and, when it is older than the version the tool installs, that
  it is and how to update it.

Both SHALL be reported as optional.

#### Scenario: Softened configuration is flagged

- **WHEN** OpenSnitch runs with `DefaultAction` set to `allow`
- **THEN** the check reports the setting and that it differs from the hardened `deny`

#### Scenario: A Mailpit installed by an earlier version of the tool

- **WHEN** Mailpit runs with a version older than the one the tool installs
- **THEN** the check warns, names both, and says to apply the mail capture again
