## MODIFIED Requirements

### Requirement: A client dump is restored into a reference nobody modifies

The system SHALL offer an action that restores a client's backup into a database it names the
reference, and that it SHALL NOT modify afterwards: every copy the operator works on is taken from it. The backup is one
of these, known by its content and not by its name:
- a custom-format dump (`pg_dump -Fc`);
- Odoo's zip, from its database manager, Odoo Online or Odoo.sh;
- plain SQL, compressed or not.

From a zip, the system SHALL also take the attached files into the reference's filestore. From anything but a
custom-format dump, it SHALL write the reference again as one, which is what the driver takes, and say where it is.

A zip whose manifest names another version than the migration's source SHALL be refused. A database whose `base` is of
another version SHALL be a finding of high severity.

The restore SHALL:
- not carry the dump's owners or grants;
- drop nothing that exists: an existing database of that name SHALL be refused;
- verify the tables and views restored against the dump's table of contents: a difference SHALL be a finding of
  high severity. Plain SQL has no table of contents: its last line SHALL say that it is whole;
- run no command that plain SQL gives to `psql`, which could run programs. If it had any, a finding of high severity
  SHALL say so;
- fail when it does not reach the end (stopped, or given a cut dump), and remove the database it had created:
  such a restore leaves every table and no rows.

Every error `pg_restore` reports SHALL be classified against a declared list of known classes. Each class
states why it loses no data, and the source that shows it. An error of no known class SHALL be recorded
as a finding of high severity, never passed over. The first known class is an aggregate built on
`array_cat(anyarray)`: PostgreSQL 14 changed `array_cat` to `anycompatiblearray`, the aggregate stores no
data, and code that uses it recreates it when it runs.

#### Scenario: A dump from PostgreSQL 12 restored on 16

- **WHEN** the dump defines `CREATE AGGREGATE … (SFUNC = array_cat, STYPE = anyarray)`
- **THEN** the restore reports that one error as the known class, with its reason, and records a finding of
  low severity, and every table and view of the table of contents is present

#### Scenario: The zip of Odoo's database manager

- **WHEN** the operator gives a zip with `dump.sql`, `manifest.json` and `filestore/`
- **THEN** the reference has its rows, the filestore its files, and `<reference>.dump` is ready for the driver

#### Scenario: A restore cut short

- **WHEN** `pg_restore` is killed half-way, or the dump is incomplete
- **THEN** the action fails with its last lines, the database is removed, nothing is recorded, and the action can
  be run again with the same name

#### Scenario: An error nobody has seen

- **WHEN** `pg_restore` reports an error matching no known class
- **THEN** the error is recorded as a finding of high severity with its text, and the action says the
  reference may be incomplete

### Requirement: The add-ons archive is classified as delivered

The system SHALL unpack a client's add-ons archive into the environment's `client-src/`, read-only, and
SHALL classify it.

The client's `addons_path` SHALL be read as Odoo reads it: from the section `[options]`, and with the lines the value
goes on in.

**Per directory of the client's `addons_path`:**
- the git remote, branch and commit;
- commits ahead of and behind its upstream;
- files changed and not committed.

**Per module:**
- a module is a directory holding `__manifest__.py` **or** the legacy `__openerp__.py`, which Odoo up to
  12.0 still loads;
- the directory it loads from, which is the first in the client's `addons_path` order;
- duplicates, if the same module appears in more than one directory.

**Per module installed in the reference database:**
- where it loads from, or that its code is present nowhere.

**Per installed module:** the Python packages its manifest declares in
`external_dependencies['python']`. These SHALL be recorded as the source's Python dependencies, as pip
distribution names. The import name maps to the distribution name through a declared table (`OpenSSL`
is `pyOpenSSL`, `dateutil` is `python-dateutil`, …); any other import name is taken as its own
distribution name. Odoo's own `requirements.txt` does not carry them, and without them the client's
modules do not load.

Uncommitted changes, and installed modules without code, SHALL be recorded as findings.

An installed module SHALL count as OCA's when its directory is a clone of an OCA repository, or when its manifest's
`website` is an OCA repository, as OCA requires of its modules. In the second case nothing says whether somebody
changed it: those modules SHALL be a finding of medium severity.

A delivered repository SHALL be read without running any program it names, contacting any remote or writing in
it. Of its configuration, git SHALL see only:
- how its objects and references are stored;
- how its files compare with them (line endings, modes, links, case);
- what its branches follow.

A submodule SHALL count as changed when it is at another commit; its own files are those of another repository.

#### Scenario: OCA's modules copied into the client's repository

- **WHEN** `custom/web_responsive` has `https://github.com/OCA/web` as its website, and `custom` is not a clone of OCA's
- **THEN** the module is followed along the chain as OCA's `web`, and a finding says to compare it with OCA's

#### Scenario: A legacy manifest

- **WHEN** an installed module's directory holds `__openerp__.py` and no `__manifest__.py`
- **THEN** the module is found, and not reported as installed without code

#### Scenario: A module needs a package Odoo's requirements do not list

- **WHEN** an installed module's manifest declares `external_dependencies = {'python': ['OpenSSL', 'zeep']}`
- **THEN** `pyOpenSSL` and `zeep` are recorded as the source's Python dependencies

#### Scenario: A repository whose configuration names programs

- **WHEN** the delivered `.git` sets `core.fsmonitor`, a filter, a signature program, a hook or a remote to fetch
  missing objects from, in itself, in a file it includes or in a submodule
- **THEN** none of them runs, and the repository's state is recorded as usual

#### Scenario: Production runs code the repository does not hold

- **WHEN** a directory of the archive has uncommitted changes to a module's Python and views
- **THEN** the files are listed in a finding, which says to port from the archive, not from the repository
