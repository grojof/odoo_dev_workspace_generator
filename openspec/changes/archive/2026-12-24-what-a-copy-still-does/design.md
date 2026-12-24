# Design

## Changing one recorded value

A restore gives back exactly what it recorded, so the exception is as narrow as OpenUpgrade's own step: only a website's
domain, only without a scheme, and only when the first neutralisation was before 15.0 and the database is now past it.
The version of each run was already recorded.

- **Rejected: not emptying the domain.** Odoo's own neutralisation empties it, so that a copy does not answer as the
  client's site.
