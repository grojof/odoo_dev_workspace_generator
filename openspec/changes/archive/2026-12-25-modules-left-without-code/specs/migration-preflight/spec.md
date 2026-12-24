## MODIFIED Requirements

### Requirement: Per-step addons coverage

For every module installed in the database, the preflight SHALL verify that each step of the chain can find
the module somewhere that step resolves modules from:
- its `addons_path`: the per-version custom and OCA dirs, OpenUpgrade, and the target core;
- the core add-ons `odoo-bin` adds itself.

For a step up to 13.0 those are the OpenUpgrade fork's own `addons` and `odoo/addons`; no separate Odoo
clone exists.

Before reporting a module as missing, the check SHALL consult that step's OpenUpgrade checkout for the
renames and merges it declares (`openupgrade_scripts/apriori.py` from 14.0,
`odoo/addons/openupgrade_records/lib/apriori.py` in a ≤ 13 fork), and SHALL treat a module whose declared successor resolves in that step's
sources as covered.

A module resolves in the first directory of its name, where Odoo stops looking. When that manifest says
`installable: False`, the module SHALL count as resolving nowhere, and the report SHALL name the directory:
Odoo skips it with a warning, ends the step well, and never runs its migration scripts.

A module that resolves nowhere and that OpenUpgrade does not account for SHALL be classified by its recorded
author:

- authored by Odoo, and renamed by OpenUpgrade at this step or an earlier one to a module that step has no
  code for — a module somebody else maintains now. Reported as a **warning** naming the module, its new name,
  the step, and the repository the step's `apriori.py` lists it under. It SHALL NOT block the migration.
- authored by Odoo otherwise — a core module dropped upstream. Reported as a **warning** naming the module and
  the step, and it SHALL NOT block the migration. The report SHALL NOT say that the upgrade removes it: the
  upgrade moves the data of some into another module, and leaves the rest installed without code.
- authored by anyone else — code the step genuinely needs. Reported as **blocking**, naming the module, the
  step, and the exact directory where the operator should place it.

The interactive preflight and the checks embedded in the migration driver SHALL apply the same
classification, so that the two cannot disagree about whether a chain can run.

#### Scenario: A module nobody has ported, left in the repository

- **WHEN** an installed OCA module is in a step's sources with `installable: False`
- **THEN** it is reported as blocking, with its directory and the reason, before any step runs

#### Scenario: A step whose sources are not on disk is named as such

- **WHEN** coverage runs for a step whose OpenUpgrade and Odoo directories do not exist
- **THEN** it reports that the step's sources are not on disk and classifies no module, rather than
  reporting every installed module — `base` included — as dropped or missing

#### Scenario: A custom module missing for one step is pinpointed

- **WHEN** module `client_sales` is installed in the database but absent from every source of step 16.0
- **THEN** the report names `client_sales`, the step, and the `addons/odoo16/custom` directory to fill, and
  the module is in the blocking class

#### Scenario: A module OpenUpgrade renames is covered by its successor

- **WHEN** module `web_editor` is installed and step 19.0's OpenUpgrade checkout declares it renamed to
  `html_editor`, which that step's core provides
- **THEN** the module is reported as covered, not as missing, and nothing asks the operator to place it

#### Scenario: A module OpenUpgrade merges into another is covered

- **WHEN** module `web_kanban_gauge` is installed and step 17.0's OpenUpgrade checkout declares it merged
  into `web`
- **THEN** the module is reported as covered, not as missing

#### Scenario: A core module dropped upstream warns instead of blocking

- **WHEN** an Odoo-authored module is installed, resolves in no source of step 14.0, and that step's
  OpenUpgrade checkout declares neither a rename nor a merge for it
- **THEN** it is reported as a warning naming the module and the step, and the chain is still allowed to run

#### Scenario: A core module that is OCA's from a step on

- **WHEN** `account_bank_statement_import`, authored by Odoo, is installed, 14.0's OpenUpgrade renames it to
  `account_statement_import` under `OCA/bank-statement-import`, and no source has that module
- **THEN** the preflight and the driver warn at 14.0 and at each later step with the new name and
  `OCA/bank-statement-import`, do not say Odoo dropped it, and the chain is still allowed to run

#### Scenario: The driver refuses only on the blocking class

- **WHEN** the driver's embedded checks find warnings but no blocking modules
- **THEN** it prints the warnings with their reason and proceeds to the first step

#### Scenario: The driver aborts when the operator's code is missing

- **WHEN** the driver's embedded checks find a module in the blocking class
- **THEN** it aborts non-zero before any migration step runs — the check reads the restored working
  database, so the restore has happened and no upgrade has — naming the module, the step and the directory
  to fill

#### Scenario: A legacy step finds core modules in the fork

- **WHEN** the chain includes the 13.0 step and the database has `base` and `web` installed
- **THEN** both resolve in the 13.0 fork (`odoo/addons` and `addons`) and neither is reported missing, in the
  interactive preflight and in the driver alike
