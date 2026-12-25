---
type: how-to
title: "Running a migration"
description: "Check the host and the dump, run the chain, follow it, resume it after a failure, and read its report."
tags: [migration, driver, checkpoints, hooks, report]
audience: [developer]
updated: 2026-12-25
---

# Running a migration

You need the [environment](environment.md) generated and, for a client's database, [their copy taken in](intake.md).
Then:

1. **Preflight**, to find what is missing before the chain starts.
2. **`run_migration.sh`**, in a terminal. It works on a copy, never on production.
3. If it stops, fix the cause and run the same command: it goes on from the last finished step.
4. Read the **report**, and what the [repairs](repairs.md) left for you.
5. Repeat until nothing is open. On the day of the cutover, run it once more on the client's last copy.

## Preflight

**Menu → Migration → Preflight check** reads and changes nothing. Generating the environment does
the same checks. The driver does them too, except for the modules that a step installs by itself: it checks those before each step.

| About | Checks |
|---|---|
| The host | `uv`, PostgreSQL and its role, that the dump is whole and in custom format (`pg_dump -Fc`), and that the add-ons directories exist |
| The database | that it is of the version you said, and that **every installed module has code at every step**. Each gap names the module, the step and the directory to fill |

For the database part, name one already restored, such as the intake's reference. If you do not, the driver checks right
after restoring the dump, and stops before the first step if something is missing.

What to do with a module that has no code: [modules without code, or with new names](modules.md).

## Run it

The driver takes a dump in custom format (`pg_dump -Fc`).

**With an intake**, the dump is the client's or, if they sent a zip or plain SQL, the one the intake wrote. The attachments
are already in place:

```bash
cd ~/odoo-migrations/12-to-18
bash run_migration.sh <reference>.dump
```

**Without an intake**, make the dump and copy the attachments yourself, under the name of the working database. Without
them, every attachment of the migrated database points at a file that is not there:

```bash
pg_dump -Fc -h <source-host> -U <source-user> <source-db> -f source-13.0.dump      # on the source host

rsync -a <source>/.local/share/Odoo/filestore/<source-db>/ \
      ~/.local/share/Odoo/filestore/migration_13_to_18/                            # on this one
cd ~/odoo-migrations/13-to-18
bash run_migration.sh /path/to/source-13.0.dump
```

### What it does

It checks the host, restores the dump into its working database, checks it, and runs each step:

```mermaid
flowchart LR
    K{Checkpoint for<br/>this version?} -- no --> P[Checks, your pre hook<br/>and repairs before the step] --> O[OpenUpgrade<br/>step]
    O -- ok --> H[Your post hook] --> R[Repairs<br/>after the step] --> N[Neutralise<br/>again] --> C[(Checkpoint)]
    K -- yes --> Y([Skip to the<br/>next version])
    O -- fails --> X([Any failure stops the run<br/>and names the log. A re-run<br/>resumes from the newest checkpoint])
    classDef step fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef ask fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef guard fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef stop fill:#fee2e2,stroke:#dc2626,color:#7f1d1d
    classDef data fill:#ede9fe,stroke:#7c3aed,color:#4c1d95
    class P,O,H,R,Y step
    class K ask
    class N guard
    class X stop
    class C data
```

- **The working database** is the environment's own: `migration_13_to_18` for 13 → 18. A fresh run deletes it and makes it
  again from the dump. Nothing touches the source.
- **A checkpoint** is a `pg_dump` of that database after a step, with the client's data in it. `checkpoints/` and `logs/`
  can only be read by your user. The driver warns before it starts if the disk may not hold them.
- **One run at a time.** A second run of the same environment is refused. Different chains can run at once.
- After the last step, the [client-modules stage](modules.md#the-clients-own-modules-under-new-names) carries the client's
  modules to their new names.

## If it stops

The last line says why: `[fail]`, or `[preflight-fail]` for a check before the first step.

| It says | Do |
|---|---|
| `step 16.0 failed — see …/logs/16.0.log` | Read that log. It is usually one of the client's modules in `addons/odoo16/custom` that is not adapted to that version |
| a module is not covered | Add its code, or [record a decision](modules.md#a-module-with-no-code-anywhere-decisionsjson) |
| a script met data it did not expect | Correct it with a [hook](#change-data-around-a-step-hooks) |
| the checkpoints are of another dump | Go back to that dump, or delete the whole `checkpoints/` directory to start again |

Then run **the same command**. The driver restores the newest checkpoint, because a failed step can leave the database half
migrated, and goes on from there. If it finds checkpoints without the record of their dump, it stops and prints the command
that accepts them.

## When it finishes

`[done] migration complete` leaves the result in the working database. Open it with the environment's own script, which
[neutralises it again](production-copies.md#opening-a-migrated-database-for-testing) before each start:

```bash
~/odoo-migrations/13-to-18/open_for_testing.sh 18.0 migration_13_to_18
```

To take it to another machine, dump it and copy its filestore directory:

```bash
pg_dump -Fc -h 127.0.0.1 -U odoo migration_13_to_18 -f migrated-18.0.dump
```

Before it goes to production, read [live production migrations](production-copies.md#live-production-migrations).

## Rehearse and cut over on the same code

The clones of Odoo, OpenUpgrade and OCA are shared by all your migrations, so refreshing them for another client changes
them here. After each step the driver keeps the commits it ran in `logs/<version>.code`. If the next run finds others, it
warns before the step, with the commit of then (`<`) and the one of now (`>`):

```
[warn] 18.0: this is not the code of the last run that ended this step (< then, > now):
```

To go back to the rehearsed one:

```bash
git -C <repository> fetch --depth 1 origin <commit> && git -C <repository> checkout <commit>
```

## Follow a run

A long chain takes hours. From another terminal, **Menu → Migration → Follow a running migration** shows where it is:

```
Migration 12.0 → 19.0  (a1b2c3d4e5f6)
+------+-----------+---------+
| Step | State     | Elapsed |
+------+-----------+---------+
| 13.0 | ok        | 8m 07s  |
| 14.0 | ok        | 12m 31s |
| 15.0 | running   | 3m 12s  |
| 16.0 | pending   | —       |
+------+-----------+---------+

15.0 — worth reading so far
| WARNING | odoo.modules.loading  | 412 | sale_x: field removed |
| ERROR   | odoo.modules.registry | 1   | could not load sale_x |

Reached outside its own machine
  reject pypi.org ×3 (00-odwg-003-reject-odoo-external)
```

It only reads: **Ctrl-C stops watching, and the driver goes on**. The same, without the menu:

```bash
tail -f ~/odoo-migrations/12-to-18/logs/steps.tsv      # where the chain is
tail -f ~/odoo-migrations/12-to-18/logs/14.0.log       # what that step is saying
```

## The report

**Menu → Migration → Report on the runs so far** writes `reports/report-<stamp>.md`. `odoo-dwg migrate report` prints it.
It opens with what is still open:

```markdown
## Still open

- **Step 18.0 failed** — exit 1 — see …/logs/18.0.log
- **Step 17.0 passed with 3 error line(s)** — first: could not load sale_x
```

**Read the second kind too**: a step can end well and have logged errors.

Then, for each step, the errors and warnings of its log, each one once with how many times it came, and what the step tried
to reach outside, if the [outbound firewall](../host/egress-control.md) is installed. (Those are the attempts of any `odoo-bin`
at that time: do not run another Odoo during the chain.) A step marked *skip* had been finished
by an earlier run: what is shown for it is from that run, with its date.

## Change data around a step: hooks

A migration script can meet data it does not expect. In one client, the 14.0 step stopped because some bank statement lines
belonged to closed banks, with accounts no longer in use. What to do is your decision, in a file of the environment:

- `hooks/<version>-pre.sql` runs before that step;
- `hooks/<version>-post.sql` runs after it, before its checkpoint.

Each file runs in one transaction, and its first error stops the run. If the change before the step is temporary, undo exactly
that in the post hook: for example, keep in a table of your own which accounts you made usable, and close those again. Record
the decision in the [findings](checks-findings.md#recording-what-the-migration-finds) too.

## What a run leaves in `logs/`

| File | Holds |
|---|---|
| `<version>.log` | Odoo's log of the step |
| `<version>.code` | the commit of each repository the step ran |
| `*.tsv` | what each [repair](repairs.md) changed or left |
| `steps.tsv` | one line per event, of every run. It is never rewritten |

```
2026-09-20T11:32:51+02:00	a1b2c3d4e5f6	-	run-start	12.0 -> 18.0
2026-09-20T11:32:55+02:00	a1b2c3d4e5f6	13.0	start
2026-09-20T11:41:02+02:00	a1b2c3d4e5f6	13.0	ok
2026-09-20T11:41:05+02:00	a1b2c3d4e5f6	14.0	start
2026-09-20T11:49:00+02:00	a1b2c3d4e5f6	14.0	fail	1
```

The columns are when, which source dump, which step (`-` when none was running, `00_source` for the source, `<target>-modules` for the client-modules
stage), what happened, and a detail:

| Event | Detail |
|---|---|
| `run-start`, `run-ok` | the chain, on start |
| `restore` | what was restored: `00_source`, or the checkpoint a run resumes from |
| `retire`, `retired` | the modules uninstalled [before the chain](modules.md#retiring-a-module-before-the-chain) |
| `keep` | what the driver copied from the source, for a repair later |
| `neutralised` | the step after which the database was neutralised again |
| `start`, `ok`, `skip` | — |
| `fail` | Odoo's exit code, or what stopped the run: a hook, a repair, a checkpoint |
| `hook-pre`, `hook-post` | the hook file that ran |
| `check`, `repair` | which one ran |
| `renamed`, `updated`, `installed`, `uninstalled` | the modules of the client-modules stage |
| `cleanup` | the tool's own tables, deleted at the end |

The times are in the form `journalctl` takes. With the outbound firewall, this shows what a step tried to reach:

```bash
journalctl -t opensnitch --since "2026-09-20T11:41:05+02:00" --until "2026-09-20T11:49:00+02:00" | grep odoo-bin
```
