# Client repositories in a workspace

## Why

A client's modules come in a git repository. Cloned where the workspace says, `addons-custom`, Odoo does not see
them: `get_modules` (`odoo/modules/module.py`) looks one level inside each entry of `addons_path`, and only
`addons-custom` was named. Asked to install one, 18.0 warns `invalid module names, ignored`, 19.0 and 20.0 say
nothing, and all three end with exit code 0. The same happens to every submodule of an Odoo.sh repository.

One directory for all versions does not work either when each version is a branch of that repository.

Around it, two more things failed:

- the refresh of the files says to run *Refresh shared repos* to clone an OCA repository added to the profile, and
  that action only pulled the clones already there;
- an OCA repository without one version's branch stopped the creation of the workspace after its first clones.

## What changes

- `addons_path` and `odools.toml` name every directory with modules under `addons-custom`, and what is under
  `addons-custom/odoo<major>` is for that version only.
- Two actions: *Add a client's repository* and *Add OCA repositories*.
- *Refresh shared repos* clones and links what is missing.
- A missing branch is said, and the version goes without it. Any other failure stops the plan. Migrations share it.

## Impact

- `odoo_dwg/models.py`, `system.py`, `planners.py`, `workflows/workspace.py`, `templates.py` (the README).
- A workspace already created gets it with *Refresh generated files*.
- `tools/verify_client_repositories.py` runs the plans against git repositories made for it.
