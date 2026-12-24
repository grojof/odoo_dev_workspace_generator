# Workspaces on OCB

## Why

Migrations already run on the client's core, official Odoo or OCB. Workspaces only had official Odoo. A client on OCB
was developed and debugged on code that is not the one in production.

## What changes

- The profile says which core the workspace runs on. Creation asks for it, and an action changes it.
- Profiles from before run on official Odoo, as they did.

## Impact

- `odoo_dwg/models.py`, `planners.py`, `templates.py`, `workflows/workspace.py`.
- One core per workspace, not per version: a client runs one, and a workspace is a client's.
- At 18.0 and 19.0 both cores have the same `requirements.txt`, so a change keeps the venvs.
