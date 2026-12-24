# Libraries of the add-ons

## Why

A workspace cloned the OCA repositories and installed Odoo's requirements only. Of 14 much used OCA repositories
looked at in 18.0, 13 have a `requirements.txt`, generated from what their modules declare. Installing one of those
modules ends in an error that names one library; after installing it by hand, the next.

A client's module has the same problem with libraries and with modules: Odoo names the first one missing.

## What changes

- Each venv gets the libraries of its repositories' `requirements.txt`, after Odoo's.
- *Check what the client's modules need* names every module and library missing, per version, at once.

## Impact

- `odoo_dwg/templates.py`, `planners.py`, `preflight.py`, `workflows/workspace.py`.
- A venv takes longer to build and more disk: it gets the libraries of every module of those repositories, not only
  of those that will be installed, because the workspace cannot know them.
- `tools/verify_addon_libraries.py` runs it with a real virtualenv and pip.
