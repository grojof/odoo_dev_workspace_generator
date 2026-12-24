## ADDED Requirements

### Requirement: Change a workspace's core

The system SHALL offer, for an existing workspace, to change its core from official Odoo to OCB and back, for all its
versions. The plan SHALL clone what the shared cache lacks, install the new core's requirements in the venvs that are
built, and rewrite the generated files. It SHALL NOT remove the other core's clone, which other workspaces may use, or
touch a database, and SHALL say that each database needs all its modules updated once.

#### Scenario: From Odoo to OCB

- **WHEN** a workspace on official Odoo 18.0 changes its core and the plan is applied
- **THEN** its `odoo.conf`, scripts and editor files name `ocb-18.0`, its profile says `ocb`, and `odoo-18.0` stays in
  the cache
