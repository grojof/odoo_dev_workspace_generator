## ADDED Requirements

### Requirement: Add a client's repository

The system SHALL clone a client's repository into `addons-custom/odoo<major>/<repo>` for each version the
operator gives a branch for, with its history and its submodules, and then offer to refresh the files that name
the add-ons directories. A submodule that cannot be read SHALL be said and SHALL NOT lose the rest.

It SHALL accept only an https address without a user or a password, an ssh one or a path of the host, and only
branches the repository has. No git command SHALL wait for an answer: a repository that needs a password or an
unknown host SHALL fail with git's own message and the command to try by hand. An existing directory SHALL NOT
be touched.

#### Scenario: A repository with one branch per version

- **WHEN** the workspace has 17.0 and 18.0 and the operator gives the repository's branches `17.0` and `18.0`
- **THEN** each is cloned under its version's directory, and each instance loads the modules of its own

#### Scenario: A repository git has no access to

- **WHEN** the address needs a password that git does not have
- **THEN** the action says what git answered and how to try it, and plans nothing

## MODIFIED Requirements

### Requirement: Manage-only operations act on existing resources with confirmation

The system SHALL provide manage-only operations on an existing workspace. At minimum:
- regenerate or repair a per-instance venv;
- refresh the shared repositories: clone and link what the profile names and is missing, and fast-forward the rest;
- add an Odoo version to the workspace;
- add OCA repositories;
- add a client's repository.

Each operation:
- MUST act only on an already-existing workspace, whose `workspace.json` SHALL be validated as a profile
  before anything is planned;
- MUST assemble a previewed plan;
- MUST require confirmation before any host-mutating step, and explicit confirmation for a destructive one
  (e.g. removing and rebuilding a venv).

Adding a version or OCA repositories SHALL leave the loaded profile unchanged until its plan has been applied.

#### Scenario: An OCA repository added to the profile by hand

- **WHEN** `workspace.json` names an OCA repository that is not on disk and the shared repositories are refreshed
- **THEN** the plan clones and links it for each version, as well as refreshing the others

#### Scenario: Regenerate a venv requires confirmation

- **WHEN** the user chooses to regenerate the `odoo18` venv of an existing workspace
- **THEN** the plan to remove and rebuild `.venv/odoo18` is previewed and runs only after explicit confirmation

#### Scenario: Add a version reuses the shared cache

- **WHEN** the user adds version `19.0` to an existing workspace and `19.0` is already in the shared cache
- **THEN** the plan adds `config/odoo19.conf` and the `.venv/odoo19` venv without re-cloning `19.0`

#### Scenario: A declined addition changes nothing

- **WHEN** the user adds version `19.0` and declines or fails the plan
- **THEN** the workspace's profile still lists only its previous versions, for every later action

#### Scenario: A manipulated profile is refused

- **WHEN** an existing workspace's `workspace.json` contains a version with shell syntax
- **THEN** management reports the invalid profile and plans nothing

#### Scenario: Management refuses a missing workspace

- **WHEN** a management operation targets a workspace name that does not exist under `<base>`
- **THEN** the operation reports the workspace is missing and makes no changes
