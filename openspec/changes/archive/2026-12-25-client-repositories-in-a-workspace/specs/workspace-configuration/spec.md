## MODIFIED Requirements

### Requirement: Composed addons_path

The system SHALL compose each instance's `addons_path`, in precedence order, from the workspace's custom
directories, the per-version symlink of each configured OCA repository under
`addons-oca/odoo<major>/`, and the version's `odoo/addons` in the shared repo cache. The composed value MUST
reference only paths inside the workspace or the shared cache.

Odoo looks one level inside each entry, so the custom directories SHALL be every one that holds a module: those
under `addons-custom/odoo<major>` first, then `addons-custom` itself, which is always there, then the rest of
`addons-custom` down to three levels. What is under another version's `odoo<major>` SHALL be left out. They SHALL
be read from the disk whenever the files that name them are written, and SHALL NOT be kept in the profile or
taken from it.

#### Scenario: A client's repository inside addons-custom

- **WHEN** `addons-custom/odoo18/client` holds modules, and so does its submodule `addons-custom/odoo18/client/OCA/web`
- **THEN** the 18.0 instance's `addons_path` names both before `addons-custom`, and the 17.0 instance's names neither

#### Scenario: addons_path ordering

- **WHEN** the `odoo.conf` for an instance with one OCA repository is rendered
- **THEN** its `addons_path` lists `addons-custom`, then `addons-oca/odoo<major>/<repo>`, then the shared
  `odoo/addons`, in that order

#### Scenario: A workspace without OCA repositories

- **WHEN** the profile configures no OCA repository
- **THEN** the `addons_path` holds the custom directory and the core add-ons only, with no `addons-oca` entry
