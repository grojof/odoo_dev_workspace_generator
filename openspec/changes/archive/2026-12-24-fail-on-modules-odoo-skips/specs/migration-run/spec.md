## ADDED Requirements

### Requirement: A step that leaves a module behind has failed

After each step that Odoo ends well, the driver SHALL look for modules left `to upgrade` that the step could
load. If there is any, the step SHALL fail before its repairs and its checkpoint, naming them and the log.
Odoo skips such a module with a warning and exit code 0: its migration scripts did not run, and the next
step's would run on data they do not expect.

A module the step has no code to load SHALL NOT fail it: the coverage named it before the step, and the
operator decided on it.

#### Scenario: A dependency missing at load time

- **WHEN** Odoo ends a step with exit code 0 and leaves `to upgrade` a module whose code the step has
- **THEN** the step is recorded as failed, no checkpoint is written, and the run stops naming the module

#### Scenario: A module decided as dropped

- **WHEN** the module left `to upgrade` has no code at that step, or is marked `installable: False`, and the
  operator decided on it
- **THEN** the step goes on
