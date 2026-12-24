# Design

## A git directory of the tool's own

Git has no option to ignore a repository's configuration. For each repository, a temporary git directory holds
links to the client's objects and references, copies of its `HEAD`, index and the like, no hook, and a
configuration written from a short list of keys. The client's files are only the work tree.

- **Rejected: switching off each dangerous key with `-c`.** Filters have names of the client's choosing,
  configuration files can include others, and new git versions add keys. A list of what may pass does not age that
  way.
- **Rejected: `safe.directory`.** It refuses repositories of another user. The archive is unpacked by the operator,
  so its repositories are theirs.

## What still comes from the client

Line endings, modes, links and case decide whether a file counts as changed: without `core.autocrlf`, every file
checked out on Windows would. The operator's own git configuration keeps applying, Git LFS included.
