# Design

## Fail open on WSL only

A clean stop removes the hooks, but WSL does not give the service one, so nothing that runs at stop time can fix
this. The kernel can: a queue rule with `bypass` accepts the packet when no program reads the queue.

- **Rejected: a private network namespace for the distribution.** It keeps failing closed and leaves the others
  alone, but Windows' localhost forwarding to Odoo and Mailpit would have to be rebuilt.
- **Rejected: `true` everywhere.** A server shares its network with nobody, and failing closed protects it.

**Trade-off.** If the daemon crashes on WSL, nothing is filtered until systemd restarts it (within 30 s).
Neutralisation and mail capture are the layers that do not depend on it.

## Telling WSL

`/proc/sys/kernel/osrelease` contains `microsoft` on WSL. The planner stays pure: it receives the answer.
