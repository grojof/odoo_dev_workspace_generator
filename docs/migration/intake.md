---
type: how-to
title: "Taking in a client copy"
description: "Restore a client's backup, add-ons and configuration, and audit what they hold before the chain."
tags: [migration, intake, client-copy]
audience: [developer]
updated: 2026-12-25
---

# Taking in a client copy

Ask the client for:

- **a backup of the database**: Odoo's zip, `pg_dump -Fc` or plain SQL;
- **the filestore**, the attached files. Odoo's zip usually has it inside;
- **the add-ons** their server loads, in an archive, with the `.git` directories if they have them;
- **their `odoo.conf`**;
- a web server log, if they keep one: it shows which documents they print.

**Menu → Migration → Take in a client copy** works through them, in this order.
You see and confirm each step before it runs.

| Step | You get |
|---|---|
| [Restore the client's dump](#restore-the-clients-dump) | the **reference**: a database that nobody modifies |
| [Create the read-only role](#create-the-read-only-role) | a role to look at the reference, without its secrets |
| [Unpack and classify the add-ons archive](#unpack-and-classify-the-add-ons-archive) | whose each installed module is: Odoo's, OCA's or the client's |
| [Identify the client's core](#identify-the-clients-core) | official Odoo or OCB, the exact commit, and any file they changed |
| [Unpack the client's filestore](#unpack-the-clients-filestore) | the attachments in place, and which ones are missing |
| [Build the client's source](#build-the-clients-source-and-open-a-copy) | their Odoo, able to run here |
| [Copy the reference to a working database](#build-the-clients-source-and-open-a-copy) | a copy you can open |
| [Survey what the copy can act on](#survey-what-the-copy-can-act-on) | what would reach the outside |
| [Check each installed module along the chain](#check-each-installed-module-along-the-chain) | which modules have no code at some step |
| [Scan the client's own code for network calls](#scan-the-clients-own-code-for-network-calls) | code that calls other services |
| [Rehearse uninstalling modules on a copy](#rehearse-uninstalling-modules-on-a-copy) | what the client loses without a module |
| [Audit the client's own modules](#audit-the-clients-own-modules) | which ones they use |
| [Find bank statement lines imported twice](#find-bank-statement-lines-imported-twice) | the duplicates, and the SQL that removes them (sources up to 13.0) |
| [Find journal codes the target refuses](#find-journal-codes-the-target-refuses) | new codes, and the SQL that sets them |

Then [generate the environment](environment.md) again: it proposes the core and the OCA repositories that the intake found.

**Where it is written.** The environment's `intake.json`, tables in `findings/data/intake-*.tsv`, and one entry per finding in
the [findings ledger](checks-findings.md#recording-what-the-migration-finds). Findings are `internal`: the text for the client
is yours to write.

**When a newer copy arrives**, run the steps again. Findings are brought up to date, except those you decided on or wrote in:
those stay, and the new figures are added as `<finding>-2`. The audit, bank line, journal code and uninstall steps add a new
finding each time: withdraw the old one.

## Restore the client's dump

It makes a new database, the reference, and refuses a name that exists. From a zip it also puts the filestore in place. From a
zip or plain SQL it writes `<reference>.dump` as well, which is what `run_migration.sh` takes.

- With `pg_dump -Fc`, the tables restored are counted against those of the dump. With a zip or plain SQL, which have no list of
  them, it checks that the dump is complete to its last line.
- A zip of another Odoo version is refused. For the other formats, a version that is not the one you said is a high-severity finding.
- Each error is compared with a list of known, harmless ones, such as an aggregate that
  [PostgreSQL 14 changed](https://www.postgresql.org/docs/release/14.0/). Any other is a high-severity finding. All of them are in
  `findings/data/intake-restore.stderr`.
- If the restore does not reach the end, the step fails and removes the database: it would have every table and no rows.

## Create the read-only role

It can read, and nothing else. It does not see passwords, PINs, tokens, keys, saved cards, gift card codes, system parameters or
the content of attachments. **It does see** what someone typed in a free text, such as a password in a note.

Its own password is random, is never shown, and is only in `~/.pgpass`. After updating `odoo_dwg`, run this step again with the
same role: it applies the current permissions and keeps the password.

## Unpack and classify the add-ons archive

Two steps. The first unpacks the archive in `client-src/` and makes it read-only. The second follows the `addons_path` of the
client's `odoo.conf`, and records:

- per repository: its address, its commit, how far it is from the published one, and files changed without a commit;
- per installed module: where it loads from, and whether it is OCA's.

A module is OCA's by its repository or by the `website` of its manifest. **OCA modules copied outside OCA's repositories are
listed apart: compare them with OCA's, because they may have changes.**

Nothing in the archive is run, git filters and hooks included, and the client's servers are never contacted. Passwords in a
repository's address are removed before anything is recorded.

## Identify the client's core

It compares the client's Odoo with the history of official Odoo and of [OCB](https://github.com/OCA/OCB), and finds the commit.
Installations from Odoo's packages (`.deb`, nightly) are known too.

- A file that is in neither history is a **local patch**: someone changed Odoo's code, and the change will be lost unless you
  carry it.
- Files that only the client has, such as a stray `.xml_backup`, are listed apart.
- If the archive has only the add-ons, changes in `odoo/` itself cannot be seen, and the finding says so.
- The packages also bring Odoo's website themes, which the repository does not: the installed ones are named.

## Unpack the client's filestore

Into `data/filestore/<reference>`. It then looks for each file that the attachments name. Missing files are a finding, and a
filestore with none of them is another database's. Not needed after a zip that had it.

## Build the client's source, and open a copy

*Build the client's source* makes their exact Odoo: the core at its commit, their add-ons in their order, and the Python
libraries that the installed modules declare. A library that would need to change the version of one that Odoo asks for stops
the step, by name. A core with local patches is not built: only official Odoo or OCB, unchanged, can be made again here.

*Copy the reference to a working database* (phrase `COPY`) makes the copy to open. The reference itself is never opened:

```bash
~/odoo-migrations/12-to-18/open_for_testing.sh 12.0 acme_copy
```

This script [neutralises the copy before each start](production-copies.md#opening-a-migrated-database-for-testing), and gives
it the client's attachments as hard links, which take no space.

## Survey what the copy can act on

Reads the reference. Everything that would reach the outside becomes a finding: tax integrations in production, scheduled jobs
past their time, queued jobs, mail waiting to be sent, and failed mail that a retry would send. If the role cannot read
something, it says "could not tell", never "clean".

## Check each installed module along the chain

Follows every installed module through each step, renames included, and looks for its code: in the core, in the client's OCA
repositories and, where it is missing, in **every** OCA repository. Gaps, and modules that moved to another repository, are
findings. The client's own modules are listed to port.

What to do with each: [modules without code, or with new names](modules.md).

## Scan the client's own code for network calls

Looks in the modules that are neither Odoo's nor OCA's for libraries and calls that reach other systems (`requests`, `smtplib`,
`ftplib`, sockets, processes, IAP…). "No pattern matched" does not mean "safe".

## Rehearse uninstalling modules on a copy

For modules with no code at some step. OpenUpgrade leaves them to you
([OCA/OpenUpgrade#5336](https://github.com/OCA/OpenUpgrade/issues/5336)), and an uninstall deletes what the module owns and the
modules that depend on it. This step shows what that takes from the client's data.

It needs a **neutralised** working copy, which it does not modify: it uninstalls on another copy (phrase `REHEARSE`) and compares
every table of the two. Each difference is one of:

| Kind | Is |
|---|---|
| module data | records that come with the module, and come back if it is installed again |
| wizard, metadata, empty, recomputed | nothing of the client's |
| grew | a table with more records than before |
| **data lost** | anything else. The finding is then `high` |

If the client accepts it, [retire the module before the chain](modules.md#retiring-a-module-before-the-chain). The other copy
stays, for you to look at.

## Audit the client's own modules

For deciding whether to drop, replace or port each of the client's modules, and any other you name. Per module, it gathers:

- the installed modules that depend on it;
- its models and stored fields, with how many records use them, and how many since a date you give;
- its documents, with how many times each was printed, if you give it a web log (Odoo's or a proxy's);
- whether a module of that name is, at the target, in the OCA repositories that
  [the check along the chain](#check-each-installed-module-along-the-chain) downloaded. An empty cell does not mean that OCA has none;
- if you name a migrated database, what survived.

| Label | Means |
|---|---|
| *in use* | there is activity since your date |
| *in use, undated* | a wizard of its was opened, or records are linked through it, with no date |
| ***prints unknown*** | it has documents, and nothing says whether they are printed. **Ask the client** |
| *not used since* | it holds data, none of it since your date |
| *no data* | nothing it created holds anything |

*Prints unknown* is normal: Odoo keeps no record of printing, and a web log does not name the documents printed from Odoo's own
screens. The label is evidence, not a decision: what the module does is in its code.

## Find bank statement lines imported twice

For sources up to 13.0. A bank line that nobody reconciled has no journal entry there, and OpenUpgrade's 14.0 step gives one to
each ([OCA/OpenUpgrade#3056](https://github.com/OCA/OpenUpgrade/issues/3056)). A statement imported twice then becomes money that
never moved.

It only calls something a duplicate when the bank's own balances prove it: two equal fees on one day are two movements. It
reads the reference and deletes nothing. In `findings/data/` it writes:

| File | Holds |
|---|---|
| `bank-duplicate-lines.tsv` | the duplicates, and the movements **reconciled twice**. Those are already in the books twice: the client's accountant corrects them |
| `bank-duplicate-lines.sql` | removes the duplicates, only while nobody has reconciled them |
| `bank-locked-unreconciled.tsv` | the unreconciled lines of closed periods. Lines whose amount matches something the partner still owes are marked, because they may be money never registered |
| `bank-locked-unreconciled.sql` | leaves those lines behind. **Optional**: only if the client's accountant decides it. The 14.0 step is also much shorter without them |

To apply one, put it in the first step's [hook](running.md#change-data-around-a-step-hooks), `hooks/<first step>-pre.sql`. It then
runs on each copy, the last one included.

## Find journal codes the target refuses

Odoo does not allow two journals of a company with the same code. When there are, the migrated database ends without that
protection, and only the log says so.

It lists those journals, and those whose codes differ only by case or spaces. In each group the journal with most entries keeps
its code, and the others get a new one. In `findings/data/` it writes `journal-codes.tsv` and `journal-codes.sql`, which goes in
the first step's hook too.

- To choose the codes yourself, edit the `proposed` column (1 to 5 letters or digits) and run the step again.
- You can also give a code to any other journal: add a row with the same ten columns, its id in `journal_id` and the new code in
  `proposed`, and run the step again. The numbers of existing entries do not change, but an export of the accountant's
  that selects journals by code needs the table.

## What the chain takes from the intake

- **The attachments.** Before the first step, and each time it resumes, the driver gives its working database the reference's
  files, as hard links. The cutover so gets those added since the rehearsal.
- **The Python libraries of the client's modules.** After generating the environment, the tool lists them per step and offers to
  install them. Before each step the driver checks them, and stops with the module and the library if one is missing
  (`[python] … needs … for 13.0: not installed`).
