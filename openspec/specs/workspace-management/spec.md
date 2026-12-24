# workspace-management Specification

## Purpose

Maintains an existing workspace from its validated `workspace.json`: repair a venv, refresh the shared clones, add a version, refresh the generated files (changed files only, each previous version kept as a backup) and redirect a rehearsal database's mail to the local capture. Every action is previewed and confirmed, destructive ones need a phrase, and addons, venvs and databases are touched only by the action that names them.

## Requirements

### Requirement: Discover existing workspaces

The system SHALL discover existing workspaces by listing the directories under `<base>` (excluding the shared
`.repos` cache and dotted entries) and present them for selection in the management flow.

#### Scenario: List workspaces for management

- **WHEN** the user opens the manage flow and `<base>` contains `acme` and `beta` plus `.repos`
- **THEN** `acme` and `beta` are offered and `.repos` is not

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

### Requirement: Change a workspace's core

The system SHALL offer, for an existing workspace, to change its core from official Odoo to OCB and back, for all its
versions. The plan SHALL clone what the shared cache lacks, install the new core's requirements in the venvs that are
built, and rewrite the generated files. It SHALL NOT remove the other core's clone, which other workspaces may use, or
touch a database, and SHALL say that each database needs all its modules updated once.

#### Scenario: From Odoo to OCB

- **WHEN** a workspace on official Odoo 18.0 changes its core and the plan is applied
- **THEN** its `odoo.conf`, scripts and editor files name `ocb-18.0`, its profile says `ocb`, and `odoo-18.0` stays in
  the cache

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

### Requirement: Check what the client's modules need

The system SHALL offer, for an existing workspace, an action that follows the `depends` of every module under
`addons-custom`, per version, over that version's add-ons directories, and names each module that is in none of
them and who asks for it. When an OCA repository of the shared cache has it, it SHALL name the repository. It SHALL
ask the version's venv, as Odoo does on installing them, for the Python libraries those modules declare, and name
the missing ones and the ones at another version. It SHALL offer to install the missing ones, constrained to what
the venv has, and SHALL NOT change anything else.

#### Scenario: A client's module that needs an OCA module and a library

- **WHEN** a client's module depends on `partner_firstname`, whose repository the workspace does not have, and
  declares the library `pyfiglet`, which the venv does not have
- **THEN** the check names both, and offers to install `pyfiglet`

### Requirement: Restore a client's backup into a workspace

The system SHALL offer, for an existing workspace, an action that restores a client's backup into a new database, with
its attached files, and neutralises it. It SHALL accept, recognised by content and not by name:
- the zip of Odoo's database manager, whose `dump.sql` may be compressed or under other directories;
- a custom-format dump;
- a plain SQL dump, compressed or not.

**Odoo SHALL NOT see the database before it is neutralised.** It SHALL be created as a template, which Odoo leaves out
of the databases it lists and runs scheduled jobs for. The last step SHALL check that nothing in it can act on the
outside, and only then make it an ordinary database. A plan that stops before SHALL leave it hidden, or remove it when
the restore itself did not finish, and SHALL say how to delete what is left.

A backup is data of others:
- commands for `psql` inside a plain dump SHALL be refused, and said; where `psql` cannot refuse them, the action SHALL
  stop before reading the backup;
- from an archive, only entries named as Odoo names its attached files SHALL be written, all under the filestore.

It SHALL refuse a backup whose manifest names a version the workspace does not have, and SHALL NOT replace a database or
a filestore that exists. A backup that was cut SHALL stop the plan and leave no database.

After it, it SHALL name the installed modules that are in none of the version's add-ons directories, the restore errors
of no known class, and the command that opens the database. When the database is of another version than the chosen
one, it SHALL say so and not give the command.

#### Scenario: A backup downloaded from Odoo Online

- **WHEN** the operator gives a zip with `dump.sql`, `manifest.json` of 18.0 and `filestore/`, in a workspace with 18.0
- **THEN** the database is restored with its attachments, neutralised, and visible to Odoo, and the Enterprise modules
  the workspace has no code for are named

#### Scenario: The neutralisation fails

- **WHEN** a step after the restore fails
- **THEN** the database is not among those Odoo lists, so no server runs its scheduled jobs, and the operator is told how
  to delete it

#### Scenario: A plain dump with a command for the shell

- **WHEN** `dump.sql` has a line `\! curl …`
- **THEN** the command does not run, and the action says that the backup had it

#### Scenario: A backup cut while downloading

- **WHEN** the dump has no last line, or its archive is damaged
- **THEN** the plan stops, and the database it had created is removed

### Requirement: Take an OCA repository out of a workspace

The system SHALL offer an action that removes an OCA repository from a workspace's profile, its generated files and its
links. The files SHALL be written before the links go, so that none names a directory that is not there. The shared
clone SHALL stay. Afterwards it SHALL check what the client's modules need.

#### Scenario: A repository a client's module needs

- **WHEN** the operator removes `web`, and a client's module depends on `web_responsive`
- **THEN** no file of the workspace names `web`, and the check says that `web_responsive` is missing

### Requirement: Delete a database and its files

The system SHALL offer an action that deletes a database of the configured role and its attached files, after the operator
types its name. It SHALL say that the list includes the databases of other workspaces and migrations. It SHALL refuse a
database with open connections and one that is not of Odoo, and SHALL warn when it was never neutralised. It SHALL also
delete a copy that was left half restored. The files SHALL go only after the database.

#### Scenario: A copy that is no longer needed

- **WHEN** the operator chooses `acme_18` and types `acme_18`
- **THEN** the database and its filestore are gone, and the rest are not touched

#### Scenario: A database with a server open

- **WHEN** a server has the database open
- **THEN** nothing is deleted, and the operator is told to stop it

### Requirement: Delete a workspace

The system SHALL offer an action that deletes a workspace after the operator types its name: its virtualenvs, links,
generated files with their backups, and the clones of the client's repositories. Shared clones and databases SHALL stay,
and so SHALL any file the tool did not make, which it SHALL name. The profile SHALL be the last file to go, so that an
interrupted deletion can be repeated.

It SHALL delete nothing, and SHALL name what stops it, while:
- a process runs from the workspace;
- a clone, or a submodule of one, has changes without a commit, commits in no remote branch, stashed changes, or ignored
  files other than caches;
- `addons-custom` has a module or a file in no repository.

#### Scenario: A commit that was not pushed

- **WHEN** a clone has a local branch with a commit that no remote branch has
- **THEN** nothing is deleted, and the clone is named with the reason

#### Scenario: Notes in the workspace

- **WHEN** a workspace with everything pushed and a `notes.txt` is deleted
- **THEN** only `notes.txt` stays, and the action says so

### Requirement: Refresh an existing workspace's generated files

The system SHALL offer, for an existing workspace, an action that rewrites the files the generator produces
from the workspace's `workspace.json`:
- the per-version configs and run scripts;
- `setup_venv.sh`;
- `.vscode/*`;
- `<name>.code-workspace`;
- `odools.toml`;
- the README;
- the profile.

Only files whose content would change SHALL be written. An existing file that changes SHALL first be copied
to `<file>.bak-<date>`, stamped finely enough that two runs in the same second cannot share a name and
overwrite each other's backup. The interpreter of each version SHALL be read from its venv's `pyvenv.cfg`, so the files
describe and rebuild the venvs as they are; a version without a venv SHALL get the default interpreter. The
action SHALL NOT touch addons, venvs, clones or databases, and SHALL be previewed and confirmed. **Add a
version** SHALL write files the same way.

#### Scenario: Up-to-date workspace

- **WHEN** the refresh runs on a workspace whose generated files already match the generator
- **THEN** it reports that every generated file is up to date and plans nothing

#### Scenario: Stale and hand-edited files

- **WHEN** a workspace's `launch.json` predates the current generator and its `odoo18.conf` was edited by hand
- **THEN** the plan copies each to its dated `.bak-<date>`, rewrites only those two files, and leaves every other file untouched

#### Scenario: Interpreters are preserved

- **WHEN** a workspace's Odoo 14 venv was built with `uv` Python 3.8 and a version is added or files are
  refreshed
- **THEN** the regenerated `setup_venv.sh` and README still build and describe Odoo 14 on `uv` Python 3.8
