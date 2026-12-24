## ADDED Requirements

### Requirement: The filestore is the reference's own

The system SHALL unpack a filestore into `data/filestore/<reference>`, never over one that exists, and then compare it
with the files that the reference's attachments name. It SHALL record how many are there. Files missing SHALL be a
finding of high severity, with their names in a table. When none is there, the filestore is another database's: the
step SHALL say so, say what to delete, and record nothing.

#### Scenario: A filestore older than the dump

- **WHEN** 3 of the 900 files that the attachments name are not in the filestore
- **THEN** a finding of high severity says so, and a table names the 3

#### Scenario: Another database's filestore

- **WHEN** no file that the attachments name is in the filestore
- **THEN** the step says that it is another database's

## MODIFIED Requirements

### Requirement: The intake is recorded, and the environment follows it

A migration environment SHALL keep what its intake established in `intake.json` at the environment's root.
The record SHALL hold:
- the reference database and the read-only role;
- the client's add-on directories, in the order of the client's `addons_path`;
- the core the client runs: flavour, repository URL and commit.

Without the record, the environment SHALL behave as it does without an intake. A record the tool cannot
read SHALL be refused with its problems named, never half-used.

A step MAY be run again, on a newer copy. A finding that says the same SHALL be left as it is. One that says
something else SHALL be brought up to date while it is pending and nobody has written in it. If not, what was decided
SHALL stay, and the new content SHALL be added as another finding, `<id>-2` and so on.

If the ledger changed while the step waited for confirmation, the step SHALL write nothing and say so.

#### Scenario: A newer copy, after a decision

- **WHEN** the client decided to purge 9 failed mails, and the survey of a newer copy finds 12
- **THEN** the decision on the 9 stays, and `intake-mail-failed-2` is added, pending

#### Scenario: No intake yet

- **WHEN** an environment has no `intake.json`
- **THEN** the source version is built exactly as before, from official Odoo at the branch head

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

A delivered repository SHALL be read without running any program it names, contacting any remote or writing in
it. Of its configuration, git SHALL see only:
- how its objects and references are stored;
- how its files compare with them (line endings, modes, links, case);
- what its branches follow.

A submodule SHALL count as changed when it is at another commit; its own files are those of another repository.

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

### Requirement: What the copy can act on is surveyed and recorded

The system SHALL offer an intake step that surveys the reference database, **reading only**, and records
as findings everything in it that can act on the outside world.

**Armed rules.** Each neutralisation rule with armed rows SHALL be recorded as one finding, holding:
- the rule;
- how many rows are armed;
- a sample of them;
- the severity the catalogue declares for that rule.

**Tables.** The survey SHALL also record:
- the active crons, with how overdue each one is, and nothing for one whose next call, stored in UTC, is still to
  come. Every cron whose next call is already past fires at the first start;
- queued jobs, by channel and state;
- the outgoing mail queue, by state.

Mail that failed, and that a retry would send, SHALL be a finding of its own when there is any.

The survey SHALL connect as the database's owner: a role that cannot read secret columns cannot answer
it. If the survey cannot read something, it SHALL say "could not tell", never "clean".

#### Scenario: A production copy with crons and a tax integration armed

- **WHEN** the reference has active crons past their next call and a tax integration in production mode
- **THEN** each armed rule is a finding with its count and severity, and the crons are listed with how
  overdue each is

#### Scenario: Mail that failed for years

- **WHEN** the outgoing mail queue holds messages in the exception state
- **THEN** a finding records how many there are and the span of their dates, and says that a retry would
  send them

### Requirement: The client's own modules are audited from their data

The system SHALL offer an intake step that audits every installed module the intake classified as the
client's own, reading the reference only. The operator MAY name other modules. For each module it SHALL
record:
- the installed modules that depend on it;
- each model it created, with its rows and the rows written since a date the operator gives. For a
  transient model, instead, the times it was opened, read from its id sequence;
- each stored field it created, with the rows holding a value and the rows written since the date with a
  value, and the last such write. `false` and the empty string SHALL NOT count as values. A related field
  SHALL be marked recomputed;
- each many2many table it created, with its rows;
- each document (report action) it declares, with:
  - its model;
  - whether it is in the Print menu;
  - whether it is registered under another module's namespace;
  - the attachments named as it names its PDF, in total and since the date;
- whether OCA publishes a module of the same name, from the cached OCA trees.

A module SHALL be labelled from that evidence:
- *no data* when nothing it created holds a value or a row, and no wizard of it was ever opened;
- *prints unknown* when nothing says it is used, it has a document, and the log has downloads that name none;
- *not used since <date>* when it holds data but none was written since the date and no print of its
  documents was counted since it;
- otherwise *in use*.

The label is evidence for the operator's decision, not the decision.

Given a migrated database, the step SHALL also record, for every field and table, whether it exists there
and holds the same number of values.

Given a web access log (Odoo's own or a proxy's), the step SHALL count, per document, the requests to
`/report/<pdf|html>/<document>/` since the date. A print is not recorded anywhere else: Odoo stores no row
for it, and a production log at `log_level = warn` sets `werkzeug:WARNING` and records no request.

Odoo's web client downloads every PDF through `POST /report/download`, with the document's name in the body, which no
log has. The step SHALL count those requests and say how many there are. A document with no other print and no saved
PDF SHALL then be recorded as unknown (`?`), never as zero.

The step SHALL record the table and one finding. If it cannot read the reference, it SHALL say it could
not tell, and record nothing.

#### Scenario: A field used last in 2022

- **WHEN** a module's only field holds a value on one row, last written in 2022, and the date is 2025-01-01
- **THEN** the module is labelled not used since 2025-01-01

#### Scenario: A document printed through the proxy

- **WHEN** the access log holds three `GET /report/pdf/acme_reports.invoice/42` requests since the date
- **THEN** that document's prints are three, and its module is in use

#### Scenario: A document printed from Odoo

- **WHEN** the access log holds 40 `POST /report/download` requests since the date, and none that names the document
- **THEN** its prints are unknown, and a module with nothing else in use is labelled *prints unknown*

#### Scenario: A document under another module's namespace

- **WHEN** a client module declares its report action as `account.report_acme_invoice`
- **THEN** the audit flags it, because updating `account` in the chain can remove or overwrite it
