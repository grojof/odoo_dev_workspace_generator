# Retire what a workspace no longer needs

## Why

The tool made workspaces, added repositories and restored clients' databases, and removed nothing. By hand, `rm -rf` of
a workspace takes the commits that were not pushed, and `dropdb` leaves the client's attachments on the disk.

## What changes

Three menu actions: remove an OCA repository, delete a database with its files, and delete a workspace.

## Impact

- `system.client_work` and `running_from`, three plans, three menu actions.
- `tools/verify_delete_workspace.py` runs them with git and PostgreSQL.
- The tool can now delete a client's clone, which it never did. Only when deleting its workspace, and only if a new clone
  would be the same.
