## ADDED Requirements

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
