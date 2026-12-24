## MODIFIED Requirements

### Requirement: The client's core is identified from history

The system SHALL identify the Odoo core the client runs:
- **the flavour:** official Odoo, OCA/OCB, or locally patched, with the files patched;
- **the exact commit**, when there is one whose tree matches.

For every core file that differs from official Odoo's branch head, the identification SHALL search the
file's content in the full history of official Odoo and of OCA/OCB at the source version, **merge commits
included**. A file whose content no commit of either ever had is a local patch.

**Odoo's own code** (`odoo/`) SHALL be compared like the add-ons. Where the archive does not hold it, the finding SHALL
say that a change there cannot be seen, with medium severity at least.

**A core installed from one of Odoo's packages** SHALL be compared as the repository has it: the build moves the modules
of `addons/` into `odoo/addons/`, and appends its date to `odoo/release.py`. Where the package names its commit (16.0
and later ones) and the history has it, that commit SHALL be the one compared. Images and archives that the build of a
Debian package rewrites SHALL be counted apart, never as local patches.

A module of the core's directory that the commit does not have SHALL be reported as one, not file by file. The
installed ones among them SHALL be named, because a source built from the repository will not have them.

The identification SHALL NOT use the shallow clones the environment keeps for building, because they have
no history. It SHALL read histories fetched without file contents: trees are enough to compare content
hashes.

#### Scenario: A core that is OCB

- **WHEN** every differing file of the client's core matches a version in OCB's history, and one OCB
  commit's tree matches the client's core
- **THEN** the core is identified as OCB at that commit, recorded in the intake record, and in a finding

#### Scenario: A file changed only by a merge

- **WHEN** a file's content was produced by a merge commit and by no other commit
- **THEN** it is matched, and not reported as a local patch

#### Scenario: A local patch

- **WHEN** a core file's content appears in no commit of either history
- **THEN** it is reported as a local patch, by path, in a finding of high severity

#### Scenario: A change in Odoo's own code

- **WHEN** the client's `odoo/models.py` has a content no commit has
- **THEN** the core is reported as locally patched, naming that file

#### Scenario: A core installed from the Debian package

- **WHEN** the client's core is Odoo's 18.0 `.deb`, with nothing changed
- **THEN** it is identified as official Odoo at the commit the package was built from, with no local patch, and the
  themes the package adds are named as modules that are not in the repository
