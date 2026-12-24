# Read client repositories without running them

## Why

Classifying a client's add-ons archive runs `git log` and `git status` in each delivered repository. Git obeys the
configuration in the `.git` that came in the archive, and several keys name a program. Reproduced on 2026-12-24
with git 2.43.0:

| Command | Runs |
|---|---|
| `git status` | `core.fsmonitor`, `filter.<x>.clean`, and the `core.fsmonitor` of each submodule |
| `git log` with `log.showSignature` | `gpg.program` |
| either, in a partial clone with an object missing | `core.sshCommand`, to fetch it from the client's remote |

So an archive from a compromised server ran its code as the operator, on a host with other clients' databases.
The last one also contacted the client's remote, which the documentation says never happens.

## What changes

- Git reads each delivered repository through a git directory of the tool's own, with only the configuration keys it
  needs.
- `tools/verify_intake.py` reads a repository that names a program at each of those points, and checks that none
  runs.

## Non-goals

- The modules in the archive. They are read as text here, and run later with Odoo, behind the firewall.

## Impact

- `odoo_dwg/system.py`. A submodule's own uncommitted files no longer mark it as changed in its parent.
