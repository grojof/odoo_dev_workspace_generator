## MODIFIED Requirements

### Requirement: Per-version uv virtualenv with repaired requirements

For each version in the chain the system SHALL create a virtualenv with `uv` using the matched interpreter and
install that version's `requirements.txt` with a per-version `overrides-<ver>.txt` applied via
`uv pip install --overrides` (lifting pins that no longer install for the matched interpreter — e.g. the
16.0/17.0 branches' `gevent==21.8.0` for Python 3.10 exactly, lifted to the branches' own 3.11 pins), plus
`psycopg2-binary` and `openupgradelib`. The library SHALL come from the head of its own repository, as OpenUpgrade
installs it, because the scripts call functions no published release has yet.

`PyPDF2` SHALL be installed by `pip`, at the version and for the interpreters that version's `requirements.txt`
says, before `uv` installs the rest: 1.26.0 is only published in a tar format `uv` refuses since 0.13.

Where a version's dependencies cannot be *built* by a current toolchain, the system SHALL also write a
per-version `constraints-<ver>.txt` and apply it with `uv pip install --build-constraints`, constraining the
build environment rather than the installed set — the 13.0 branch needs `setuptools<58` because
`vatnumber==1.2` still uses `use_2to3`, which setuptools 58 removed. A version needing no such repair SHALL
NOT get a constraints file.

For versions whose Odoo code imports `pkg_resources` at startup (Odoo ≤ 16), the venv SHALL also install a
`setuptools` release that still provides it.

A completed venv SHALL be stamped with a ready marker; generation SHALL skip on the marker (not on the venv
directory) so an interrupted build is redone, not silently skipped. A ready venv whose `pyvenv.cfg` names
another interpreter than the step now resolves to SHALL be rebuilt, so a newly pinned interpreter takes
effect; when `pyvenv.cfg` cannot be read, the ready venv is kept.

The marker SHALL name where `openupgradelib` came from. A ready venv whose marker names another origin, or whose
OpenUpgrade checkout is about to be cloned, SHALL get the library again, and nothing else.

#### Scenario: An environment created before the library came from its repository

- **WHEN** the environment is generated again, and its 18.0 venv is ready with an empty marker
- **THEN** the plan installs `openupgradelib` from its repository in that venv, and does not rebuild it

#### Scenario: A modern step's venv is built with the matched interpreter

- **WHEN** the environment is generated for a step running Odoo 14
- **THEN** the plan builds the venv with `uv venv --python 3.8` and installs requirements plus the overrides and `openupgradelib`

#### Scenario: A step whose Odoo pins a package uv cannot read

- **WHEN** the environment is generated for a step running on Python 3.8 or 3.10
- **THEN** the plan installs that version's own `PyPDF2` pin with `pip`, and then its requirements with `uv`

#### Scenario: A half-built venv is rebuilt on the next generation

- **WHEN** a previous generation was interrupted after creating a venv but before its installs finished
- **THEN** the next generation rebuilds that venv (its ready marker is absent) instead of skipping it

#### Scenario: A pkg_resources-era step pins setuptools

- **WHEN** the environment is generated for a step running Odoo 16
- **THEN** that venv's install includes a `setuptools` constrained to a release that still ships
  `pkg_resources`, so the step's `odoo-bin` starts instead of failing on import

#### Scenario: A step that does not need it is left alone

- **WHEN** the environment is generated for a step running Odoo 18
- **THEN** no `setuptools` constraint is added, because that branch does not import `pkg_resources`

#### Scenario: The 13.0 step carries build constraints

- **WHEN** the environment is generated for a chain that includes the Odoo 13 step
- **THEN** a `constraints-13.0.txt` is written pinning `setuptools<58`, and the requirements install applies
  it with `--build-constraints`, so the branch's `use_2to3` dependency builds instead of failing

#### Scenario: A newly pinned interpreter rebuilds a ready venv

- **WHEN** a step's venv was built on 3.10 and the operator now pins that step to 3.12
- **THEN** the next generation rebuilds that venv with 3.12 instead of skipping it on its ready marker
