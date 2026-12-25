## ADDED Requirements

### Requirement: One run at a time, on the code of the rehearsal

The driver SHALL refuse to start while another run of the same environment is under way, or while an Odoo that it started
has not ended. It SHALL then write nothing, in the log included.

Before each step, the driver SHALL write the commit of each clone the step runs: Odoo, OpenUpgrade and the OCA
repositories. When a step ends well, those commits SHALL be kept in `logs/<version>.code`. If the next run of that step
is on other commits, the driver SHALL warn, with each repository's commit then and now, and go on.

Before restoring, the driver SHALL warn when the disk of the checkpoints has less space free than they may take: the size of
the source dump, once per checkpoint.

#### Scenario: Two terminals

- **WHEN** `run_migration.sh` is started while the same environment is migrating
- **THEN** it ends with an error that says so, and the run under way is not touched

#### Scenario: The shared clones were refreshed after the rehearsal

- **WHEN** the rehearsal ran 18.0 on one commit of OpenUpgrade, and the cutover finds another
- **THEN** the driver warns before the step, with both commits
