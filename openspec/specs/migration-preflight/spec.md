# migration-preflight Specification

## Purpose

Verifies, before a migration runs and again from inside the driver, that the host, the PostgreSQL server, the source dump and the database itself can actually carry the chain — naming exactly what is missing, including which addons directory to fill, rather than failing mid-upgrade.

## Requirements

### Requirement: Source dump integrity check

The preflight SHALL verify the supplied source dump: the file exists and is readable, and
`pg_restore --list` parses it — which also enforces the custom/tar dump format the driver requires. A
plain-SQL dump SHALL be reported as a failure with a message stating the required format.

#### Scenario: Plain SQL dump is rejected with guidance

- **WHEN** the preflight is pointed at a plain-SQL dump file
- **THEN** the dump check fails, stating that a custom-format dump (`pg_dump -Fc`) is required

### Requirement: Database-scope verification

Given a restored working database, the preflight SHALL read the actual source Odoo version from
`ir_module_module` (the `base` module's `latest_version`) and compare it against the declared source
version, and SHALL list the installed modules. A version mismatch SHALL be reported as a failure before
any migration step runs.

#### Scenario: Declared source does not match the database

- **WHEN** the environment was generated for source 13.0 but the restored database's `base` version is 12.0
- **THEN** the preflight reports the mismatch and the driver aborts before step 1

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

### Requirement: Custom modules are flagged for per-version adaptation

Modules found in a step's per-version custom dir SHALL additionally be
flagged with a warning that presence is necessary but not sufficient: each target version requires the
module's code *adapted to that version's breaking changes* and, when data/schema is involved, its own
`migrations/` scripts. The report SHALL reference the staging workflow (see the `migration-staging`
capability) as the prepared path for this work.

#### Scenario: A present custom module still carries the adaptation warning

- **WHEN** module `client_sales` exists in `addons/odoo17/custom` and coverage passes for step 17.0
- **THEN** the report still lists `client_sales` as custom with a note that its 17.0 code must be adapted (e.g. view `attrs` removal) and reviewed

### Requirement: Preflight is reusable from menu and flows

The preflight SHALL be exposed as an independent migration-menu action (host scope always; database scope
when the operator names an existing database), and the same implementation SHALL back that action and the
generate flow. The migration driver runs on a host that may have no interpreter of its own, so its checks
SHALL be *rendered* from the same declared list rather than shared as code; that rendering SHALL be
confined to one place, SHALL cover every check this capability names for the driver's scope, and tests
SHALL assert that it does.

A database named by the operator MUST be a valid PostgreSQL database name before any query is built with
it; otherwise the action SHALL stop naming the value.

#### Scenario: Menu action runs without a database

- **WHEN** the operator runs the preflight from the menu without naming a database
- **THEN** the host-scope checks run and the database-scope checks are reported as skipped, not failed

#### Scenario: An invalid database name is refused

- **WHEN** the operator names `db"; DROP DATABASE x --` as the database to verify
- **THEN** the action stops naming the value, and no query runs

### Requirement: Host readiness for a native chain

The system SHALL provide a read-only migration preflight that verifies the host tools every chain needs:
`uv`, PostgreSQL reachability, the development role, and the environment's per-version addons layout —
absent `addons/odoo<major>/{custom,oca}` directories are a WARN, since a chain whose custom code has
nowhere to sit will fail a step in, not before, the migration. Because every step runs natively, no chain requires
a container runtime and the preflight SHALL NOT check for one. The result SHALL be rendered as a capability
table (check, state, detail) with states OK / WARN / MISSING / INFO, and the check MUST NOT modify the host.

#### Scenario: The same tools are checked for every chain

- **WHEN** the preflight runs for a 14 → 18 chain and for a 12 → 19 chain
- **THEN** both report `uv` and PostgreSQL, and neither reports a container runtime

#### Scenario: A missing interpreter provider is reported

- **WHEN** `uv` is absent from the host
- **THEN** the report marks it MISSING, because no step can be built without it

#### Scenario: A missing addons layout is a warning

- **WHEN** the environment's `addons/odoo<major>/{custom,oca}` directories are not on disk
- **THEN** the report marks the layout WARN and says to generate the environment again

#### Scenario: The check changes nothing

- **WHEN** the preflight runs against a host missing every prerequisite
- **THEN** it reports them and makes no change to the host

### Requirement: Decisions about modules with no successor are recorded, reused and re-checked

Decisions about modules with no successor SHALL be recorded by the operator, reused and re-checked.

When a module resolves nowhere in a step and OpenUpgrade declares no successor for it, the coverage report
names it and stops there. What follows is a decision only the operator can make — the module is dropped, it
is replaced by another one, or somebody ports it — and for an official or OCA module that decision is the
same for every client migrating between the same two versions. Making it once per client is making it again
for no reason.

The system SHALL let the operator record such a decision in a file they own, keyed by the module and the
source → target pair, holding what was decided and why. Coverage, in the preflight and in the driver, SHALL
apply a recorded decision to the module it names, only for its own pair, and SHALL report what is still **undecided** as its own class, distinct from what is
missing.

A decision SHALL NOT be believed over the sources. Each SHALL carry the evidence it was made against, and
coverage SHALL report a decision as **stale** — never apply it — when the sources now say otherwise: an OCA
module decided dead that has since been ported, a module whose successor OpenUpgrade now declares. The
fates of Odoo and OCA modules SHALL always be derived from that step's checkout and `apriori.py` at the time
the question is asked, and SHALL NOT be recorded as facts in this tool or in the operator's file.

The file SHALL be readable and writable by hand, since it is the operator's record and is carried between
clients.

#### Scenario: One file for several chains

- **WHEN** the file drops a module from 12.0 to 19.0, and the chain goes from 12.0 to 18.0
- **THEN** the driver does not apply it, and stops if the module has no code

#### Scenario: A decision made for one client serves the next

- **WHEN** a module dropped with no successor in 12 → 18 was decided for an earlier client, and coverage
  meets it again
- **THEN** the report shows the decision and its reason instead of asking again

#### Scenario: A decision the sources have overtaken

- **WHEN** an OCA module recorded as dead in 18.0 now resolves in that step's sources
- **THEN** coverage reports the decision as stale, naming what changed, and does not apply it

#### Scenario: What is still open is separate from what is missing

- **WHEN** coverage finds a module with no successor and no decision
- **THEN** it is reported as undecided, distinctly from a module whose code is simply not on disk

### Requirement: A rehearsal can be run against a module built to break

The system SHALL be able to rehearse a chain against a module it builds to break.

A chain rehearsed only against the client's own add-ons exercises the classes of change that client happens
to meet. The system SHALL be able to generate a custom add-on of its own for a chain, whose purpose is to
depend on the classes of change the chain contains and to be caught when one of them takes something away.

Each probe SHALL be derived from a record of that chain's own OpenUpgrade sources — an analysis file or
`apriori.py` — and SHALL name the record it came from. The system SHALL NOT invent a subject that the
sources do not state.

Where the chain contains no instance of a class, the system SHALL report that class as uncovered rather
than omit it silently, because a class with no probe is not a class that passed.

The generated module SHALL declare, in a table of its own, each probe's subject, the class of change, the
step the sources predict it at, and the source line it came from, verbatim.

It SHALL NOT synthesize model code referring to the subject. A reference derived wrongly fails on the
source version rather than at the step it is meant to test, and would destroy the rehearsal rather than
measure it. It SHALL declare no menu, no group and no access beyond that
table, and SHALL NOT set `auto_install`.

The system SHALL write the module only inside a migration environment.

#### Scenario: The probes come from the chain being rehearsed

- **WHEN** a tester is generated for a 12 → 16 chain whose analysis files declare `sale.order.line`'s
  `qty_delivered_manual` removed at 16.0
- **THEN** a probe names that field, that model and that step

#### Scenario: A class the chain never exercises

- **WHEN** no step of the chain removes a selection key
- **THEN** the generation reports that class as uncovered, and no probe claims to cover it

### Requirement: What a step took away is answerable per probe

The system SHALL offer an action that reports, for a chosen database, what became of each probe's subject,
by reading the database's own `ir_model`, `ir_model_fields` and `ir_module_module` and the module's table.
It SHALL NOT require Odoo to run, so that a step where the module failed to load can still be reported on.

**A probe SHALL report a loss only where there was something to lose.** A field whose owning model is not
in the database, and a module whose subject *and* declared successor are both absent, were never there:
the probe measured nothing and SHALL say so rather than report the chain behaving.

**A probe SHALL be judged against its own step.** Its claim is about the step that changed the subject, and
the database it is read from may be anywhere in the chain. Where the database is *past* that step, a
missing subject SHALL NOT be reported as a finding, because a later step may have removed it. Where the
database has *not reached* that step, the subject's presence SHALL NOT be reported as a finding, because
nothing has happened to it yet. A subject the sources predicted would go is judged from any later version,
since "gone from its step onward" holds there too.

Each probe SHALL be reported as exactly one state. These are what the operator reads, so they are named
here as they are printed: `intact`; `gone as predicted`; **`gone unannounced`**; **`still there`**;
`not yet reached`; `past its step`; `not observed`; or `absent` where the module's own table is missing
altogether.

Only the two emphasised states are findings. They SHALL be reported first and named as findings: a subject
that disappeared unannounced is the quiet loss the run's logs do not mention, and a subject still present
where a script should have removed it is a script that did not run. The states that measured nothing SHALL
sort last, after everything that was measured, so that they cannot be read as passes.

#### Scenario: A quiet removal is found

- **WHEN** a probe's field is absent from `ir_model_fields` after its own step, its model is present, and no
  analysis record predicted the field would go
- **THEN** it is reported first, as gone unannounced

#### Scenario: A migration script that did not run

- **WHEN** a probe's model is still in `ir_model` after the step whose analysis declared it obsolete
- **THEN** it is reported as still present where the sources predicted it would go

#### Scenario: A subject that was never in this database

- **WHEN** a probe names a field whose model this database does not have, or a module whose successor is
  absent too
- **THEN** it is reported as having measured nothing, and is not counted as the chain behaving

#### Scenario: A database read past the probe's step

- **WHEN** a probe about step 15.0 is read from a database already at 19.0 and its subject is missing
- **THEN** it is not reported as a finding, because a later step may have removed it

#### Scenario: The module did not install

- **WHEN** the module's own table does not exist in the database
- **THEN** the action reports that, rather than reporting every probe as intact

### Requirement: What the chain does to a module is answerable before running it

For each module named, the system SHALL report what the chain declares will happen to it and at which
step: **renamed** to another name, **merged** into another module — absorbed, its records folded into the
successor — or **nothing declared**, which means the module is expected to carry on under its own name.

Renamed and merged SHALL be distinguished. They differ in what becomes of the module's own records, and a
reader told only "the successor is X" cannot tell which happened.

Each answer SHALL name the step whose `apriori.py` declared it. Where a step's `apriori.py` cannot be read,
the system SHALL say so for that step rather than report the module as unchanged, because an unread source
is not a source that declared nothing.

A chain SHALL be able to suggest a set of modules that exercises the different fates, drawn from what is
actually present under the source version's OCA directory: a module absent at the source version cannot be
installed there, and suggesting it would produce a rehearsal that fails for the wrong reason.

#### Scenario: A module absorbed into another

- **WHEN** the operator asks about a module that `apriori.py` merges into `website_sale` at 14.0
- **THEN** it is reported as merged into `website_sale` at 14.0, distinctly from a rename

#### Scenario: A module nothing declares

- **WHEN** no step of the chain declares a fate for the module
- **THEN** it is reported as expected to carry on under its own name

#### Scenario: A step whose sources cannot be read

- **WHEN** a step's `apriori.py` is missing from the clone
- **THEN** that step is reported as unread, and no module is reported unchanged on the strength of it

### Requirement: A module's dependencies must resolve, not only the module

Coverage SHALL check that a resolving module's dependencies resolve too, not only the module.

A module resolving is not the same as a step running. Odoo refuses to upgrade a module whose manifest names
a dependency it cannot find, so coverage answering "everything resolves" was not the same as the step
succeeding.

The system SHALL check, for every module that resolves in a step's sources, that each dependency its
manifest declares also resolves there, and SHALL report the module and the dependencies that do not. The
manifest SHALL be parsed, never executed.

A manifest that cannot be read SHALL name no dependency, rather than fail the check: it is a checkout's
file and may hold anything.

#### Scenario: A dependency in a repository nobody cloned

- **WHEN** a module resolves but its manifest names a module that resolves in no source of that step
- **THEN** both are named, before any step runs

#### Scenario: A manifest that cannot be parsed

- **WHEN** a module's manifest is not readable as a literal
- **THEN** the check reports no dependency for it and does not fail

### Requirement: The preflight and the driver answer coverage the same way

Every action after generation SHALL read back the OCA repositories the chain linked, from each step's
`addons/odoo<major>/oca` directory. Without them, a module a step loads from its repository's directory
reads as missing.

The preflight SHALL check a module's dependencies under the name the step knows it by, after the renames
of earlier steps, as the driver does.

A recorded decision SHALL be reported stale only when no step of the chain needs it. That the module
resolves at another step is expected: the decision is about the steps where it does not.

The preflight SHALL predict the modules each step installs that the source database never had:
- the dependencies an upgraded module declares at that step and nobody installed;
- the `auto_install` modules that follow.

It SHALL follow the rule the step's own OpenUpgrade code applies, read from the checkout. Where
OpenUpgrade selects them (its 13.0 loader, its framework's `update_list` patch), every module whose
requirements are met is installed, and the patch skips localisations. Elsewhere Odoo's rule applies:
every requirement installed or about to be, and at least one about to be. A module restricted to
`countries` is not predicted. Each predicted module SHALL be listed, and checked at every later step with
the author its manifest declares, or Odoo's default when it declares none.

An installed module's dependency that no source of a step provides SHALL be a MISSING row. Where a cached
OCA tree of that version has it, the preflight SHALL name the repository.

#### Scenario: A glue module the chain installs

- **WHEN** a 13.0 step's OpenUpgrade selects an OCA glue module whose requirements the client has, and the
  module has no code at 14.0
- **THEN** the preflight lists it as installed by the chain at 13.0, and reports it missing at 14.0 before
  the run

#### Scenario: A dependency another OCA repository has

- **WHEN** a module installed at 14.0 needs, at 16.0, a module in a repository the chain did not clone
- **THEN** the preflight shows a MISSING dependency row for 16.0 and names the repository

#### Scenario: A module renamed earlier in the chain

- **WHEN** a module renamed at 13.0 depends at 14.0 on a module no source provides
- **THEN** the preflight names that dependency for 14.0, as the driver does

#### Scenario: A module missing at one step only

- **WHEN** a decision is recorded for a module with no code at 15.0 alone
- **THEN** it is applied at 15.0, and is not reported stale at the other steps

#### Scenario: A preflight after generation

- **WHEN** the preflight runs on a chain generated with twenty OCA repositories
- **THEN** it resolves the modules in those repositories without being told them again

### Requirement: A decision can name the module that carries the old one

Besides dropping, keeping or deferring a module, the operator SHALL be able to record that it is
`renamed` to one module, or `replaced` by one or more modules, with those modules named in the decision's
`to`. Coverage SHALL settle a module with such a decision as it settles any other.

A `renamed` decision MAY name several modules, for a module split while porting. The first SHALL take the
old module (its record, identifiers and data, as a single rename does), and the others SHALL be installed
in the same run of the client-modules stage, under the same checks as any module the stage installs.

A `renamed` or `replaced` decision without `to`, or a `to` on any other kind, SHALL be reported as a
problem and SHALL NOT be applied.

A decisions file written before these kinds existed SHALL keep reading as before.

#### Scenario: A module renamed at the target

- **WHEN** a client module that resolves in no step is decided `renamed` to a module present at the target
- **THEN** coverage reports it settled with that decision, and the client-modules stage carries it

#### Scenario: A rename that names no module

- **WHEN** a decision of kind `renamed` has no `to`
- **THEN** it is reported as a problem, and nothing is renamed

#### Scenario: A module split in three

- **WHEN** a module is decided `renamed` to three modules
- **THEN** the stage renames it to the first and installs the other two in the same Odoo run

### Requirement: What the client-modules stage will do is answerable before running it

`odoo-dwg migrate modules --source <version> --target <version>` SHALL print the client-modules stage's plan
from the environment's decisions and the target's sources:
- the renames, with merges shown as such;
- the modules it will update and install;
- the modules it will uninstall;
- what would stop it.

It SHALL be computed by the same logic the driver runs.

With `--database`, it SHALL also read that database:
- to name decided modules that are not installed there;
- to show a rename onto a module already installed as a merge into it.

It SHALL warn about a renamed module whose target code has no migration scripts.

It SHALL write nothing and prompt for nothing. It SHALL exit 0 when the stage can run, 1 when something
would stop it, and 2 when it could not tell.

#### Scenario: Checking a port before a run

- **WHEN** the command is run while one `to` module is missing from the target's sources
- **THEN** it names that module as blocking and exits 1, having written nothing

#### Scenario: A clean plan

- **WHEN** every decided module resolves at the target and the database has each old module installed
- **THEN** it prints the renames, installs and uninstalls, and exits 0

### Requirement: A dropped module can be retired before the chain, and named losses accepted

The operator SHALL be able to retire a dropped module before the chain and accept named losses.

A `dropped` or `replaced` decision MAY carry `"when": "before-chain"`. Any other value of `when`, or `when` on
another kind of decision, SHALL be refused by name. `migrate decide MODULE --decision dropped --before-chain`
SHALL record it, and without `--write` only print the entry; so SHALL `--decision replaced --to …
--before-chain`.

A `replaced` decision retired before the chain MAY name the module itself in `to`: a module that has no code
at a step of the chain, but has at the target, leaves before the chain and is installed again at the target.
Naming itself in `to` SHALL be refused on any other decision.

The decisions file MAY hold an `accepted_losses` list, beside its decisions. Each entry names a table, or a
`table.column`, of the source database, with the source and target versions and the reason. `migrate
accept-loss TABLE[.COLUMN] --reason …` SHALL record one, replacing the entry for the same name and pair, and
without `--write` only print it. A name that is not a table or `table.column` identifier SHALL be refused.

#### Scenario: Retiring a module before the chain

- **WHEN** the operator runs `migrate decide web_diagram --decision dropped --before-chain --write`
- **THEN** the decisions file holds a `dropped` entry for it with `"when": "before-chain"`, and every other
  entry is left as it was

#### Scenario: A loss accepted by name

- **WHEN** the operator runs `migrate accept-loss account_journal.group_method --reason "…" --write`
- **THEN** the decisions file's `accepted_losses` holds that column with its reason

#### Scenario: A module with a gap in the chain, installed again at the target

- **WHEN** the operator runs `migrate decide acme_check --decision replaced --to acme_check --before-chain
  --write`
- **THEN** the decisions file holds a `replaced` entry for it with `"to": ["acme_check"]` and
  `"when": "before-chain"`, and no problem is named

#### Scenario: A module carried to itself without leaving before the chain

- **WHEN** a `replaced` decision names the module itself in `to` and carries no `when`
- **THEN** the decision is refused as carried to itself
