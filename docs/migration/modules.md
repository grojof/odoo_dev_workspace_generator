---
type: how-to
title: "Modules without code, or with new names"
description: "Decide what happens to each module that does not carry over: dropped, replaced, retired before the chain, or carried to a new name."
tags: [migration, modules, decisions, oca]
audience: [developer]
updated: 2026-12-25
---

# Modules without code, or with new names

Every module installed in the client's database needs code at **every** step of the chain. OpenUpgrade handles Odoo's own
that were renamed or merged. This page is for the others:

| The module | Do |
|---|---|
| is OCA's, and OCA has it at every step | Name its repository when you generate the environment ([OCA repositories](environment.md#oca-repositories)) |
| was Odoo's, and is OCA's now | [Add that repository, or drop it](#modules-that-were-odoos-and-no-longer-are) |
| has no code at some step | [Record a decision](#a-module-with-no-code-anywhere-decisionsjson), or [retire it before the chain](#retiring-a-module-before-the-chain) |
| is the client's | Port it with the same name, or [carry it to a new one](#the-clients-own-modules-under-new-names) |

The chain also **installs modules the source never had**: dependencies that an upgraded module now declares, and modules
that Odoo installs by itself when others are there. The preflight lists them as *Installed by the chain (13.0)*, and checks
them at every later step. A dependency that is nowhere is a **MISSING** row, with the OCA repository to add when it is known
(`account_statement_base (16.0): OCA has it in account-reconcile`).

## Modules that were Odoo's and no longer are

Odoo stops shipping some modules along the chain. None of them stops it, and coverage names them:

- `no longer Odoo's`: OpenUpgrade renames it to a module in another repository, and names the repository. Any
  12.0 or 13.0 database with Accounting usually has one: `account_bank_statement_import`, which is in
  `OCA/bank-statement-import` from 14.0 on. If the client uses it, add that repository to every step before
  you migrate. If not, leave it.
- `Odoo dropped it`: it has no new name. OpenUpgrade moves the data of some into another module.

What is still installed without code at the end is named by the client-modules stage. Odoo writes "Some modules
have inconsistent states" at every update until you decide it, with the name the stage gives:

```bash
odoo-dwg migrate decide account_statement_import_file --source 12.0 --target 18.0 --decision dropped \
  --reason "the client does not import bank statements" --write
./run_migration.sh data/source.dump --redo-modules
```

## A module with no code anywhere: `decisions.json`

The preflight and the driver stop when an installed module has no code at a step and OpenUpgrade names no successor for it.
Only you can answer what to do. It happens: OCA ported `website_sale_product_attribute_filter_category` to 14.0, 15.0, 17.0
and 18.0, but **not** to 16.0 or 19.0.

Record the answer. Without `--write` the command only prints the entry; with it, it saves it in the environment's
`decisions.json`:

```bash
odoo-dwg migrate decide website_sale_product_attribute_filter_category --source 12.0 --target 19.0 \
  --decision dropped --reason "OCA has not ported it to 16.0 or 19.0" --write
```

| `--decision` | Means |
|---|---|
| `dropped` | the client does without it: it is uninstalled |
| `replaced` | another module does its work: name it with `--to` |
| `renamed` | its code is in a module with another name: name it with `--to` |
| `kept`, `deferred` | leave it as it is, and go on |

What each one does at the end of the chain is in [the client's own modules](#the-clients-own-modules-under-new-names).

The file looks like this. For an **official or OCA** module the decision is the same for every client that migrates between
the same two versions, so you can carry it from one to another:

```json
{
  "decisions": [
    {
      "module": "website_sale_product_attribute_filter_category",
      "source": "12.0", "target": "19.0",
      "decision": "dropped",
      "reason": "OCA has not ported it to 16.0 or 19.0 (present in 14, 15, 17, 18)",
      "evidence": {"checked": "2026-09-20"}
    }
  ]
}
```

The driver reads that file, and **Preflight check** asks for it. A decision counts under any name the module has along the
chain. Each one applied is said, with its reason:

```
[coverage] website_sale_product_attribute_filter_category: dropped for 16.0 — as you recorded (OCA has not
ported it to 16.0 or 19.0)
```

**A decision does not win over the code.** When OCA ports the module, or OpenUpgrade names a successor, the preflight says
that the decision is **stale** and does not apply it. A file that cannot be read decides nothing.

### When a step skips a module that has code

A step can end well and leave behind a module that has code, because a dependency failed to load.
Odoo only writes it in the log (`Some modules have inconsistent states`). The driver fails that step, names
the modules and writes no checkpoint.

## Retiring a module before the chain

Some modules installed in the source have no code at a later step of the chain and are not worth
porting: a feature nobody uses, an option Odoo dropped. The intake's uninstall rehearsal
(**Migration → Take in a client copy → Rehearse uninstalling modules on a copy**) uninstalls them on a
throwaway clone and names every difference that made. Once you have read it, record two things, and the
driver does the real uninstall on every run:

```bash
odoo-dwg migrate decide stock_barcodes --source 12.0 --target 18.0 --decision dropped --before-chain \
  --reason "no code at 17.0 or 18.0; unused" --write
odoo-dwg migrate accept-loss res_groups_users_rel --source 12.0 --target 18.0 \
  --reason "the users of the module's own option group" --write
```

- `--before-chain` works with `dropped` and `replaced`. Without it, `dropped` means the client-modules stage
  uninstalls the module at the target.
- It needs the client's Odoo built: [*Build the client's source*](intake.md#build-the-clients-source-and-open-a-copy).
- `accept-loss` takes a table, or `table.column`. It records a loss the rehearsal named as data that you accept, with your
  reason, in the same `decisions.json`, under `accepted_losses`.

Check first whether the module exists again at the target, and whether the client uses it. A module
with only a gap in the chain, such as a check that refuses to post an invoice without a VAT number, leaves
before the chain and comes back at the target: decide it `replaced` by itself, and the client-modules
stage installs it again. Its settings in core fields are still there; the retirement's comparison names
any setting it kept in its own columns.

```bash
odoo-dwg migrate decide account_invoice_tax_required --source 12.0 --target 18.0 --decision replaced \
  --to account_invoice_tax_required --before-chain \
  --reason "no code at 17.0; in force: no posted line without a tax" --write
```

On a fresh run, right after restoring the source dump, the driver:
1. reads the decisions and refuses to start when an installed module depends on a retired one and is not
   retired itself, since Odoo would take it along (`[retire] … depends on it and is installed`);
2. neutralises the database, as the rehearsal did, then records every table's exact row count, every
   column, and the values of each column the retired modules' fields hold;
3. uninstalls them with the source version's own Odoo (`odoo-bin shell`, no HTTP service, no cron
   thread), running the same script the rehearsal does, and checks they are gone;
4. compares, with the rehearsal's own rules: the registry (metadata), a wizard's tables, the modules' own
   records (module data), what held nothing (empty), a stored related column (recomputed). Anything else a
   table or column lost is **data lost**. A data loss that `accepted_losses` names is **accepted**, with its
   reason; a table's name does not accept its columns.

Any data lost that is not accepted, any module removed beyond the retired ones, or a retired module still
installed, stops the run before the source checkpoint. Every difference goes to
`logs/00_source-retired.tsv`: kind, counts before and after, rows the modules owned, and the reason. The
snapshots stay in `logs/00_source-retire/`, and the step record says `retire` and `retired` with the
modules. The preflight, the kept taxes and declarations and the source checkpoint all come after, so they
describe the source the chain starts from. A resumed run starts from that checkpoint and does not retire
again.

The rehearsal was run on a copy, and the dump on cutover day is newer. The guard checks the real uninstall
against the kinds of loss you accepted, not against the rehearsal's counts: a newer dump with more rows in
an accepted table still goes through, and a new kind of loss stops it.

## The client's own modules under new names

A client's own modules reach the target one of two ways, and you choose per module:

- **Adapted in place**: same name, its target-version code in `addons/odoo<major>/custom`. The target step
  migrates it with its own scripts. Nothing more to do.
- **Refactored while porting**: new names (often under a prefix you use for that client), several old
  modules folded into one, some replaced by an OCA or standard module, some retired. Record each fate as
  a decision for the source → target pair:

| Decision | `--to` | At the target |
|---|---|---|
| `renamed` | one module, or several for a split | the old module's record and identifiers become the (first) new module's; several renamed to one are merged into it; then the new module is updated, so its `migrations/<version>/` scripts run on the old data. For a split, the other modules named are installed in the same run |
| `replaced` | one or more | the replacements are installed, then the old module is uninstalled |
| `dropped` | — | uninstalled, if still installed |
| `kept`, `deferred` | — | left as they are; named if still installed with no code |

After the target step the driver runs a **client-modules stage** from those decisions, read when it runs
(no regeneration after editing them):

1. `hooks/<target>-modules-pre.sql`, when present;
2. the renames, with OpenUpgrade's own `update_module_names` (merging);
3. one plain Odoo run (no OpenUpgrade framework): `-u` the renamed modules, `-i` the replacements;
4. the uninstalls, last: an old module can be the only owner of a table its replacement adopts. The stage
   refuses an uninstall that would take along a module no decision drops or replaces;
5. `hooks/<target>-modules-post.sql`, neutralise, and a checkpoint `<target>-modules`.

Before touching the database it refuses a `to` module that is not in the target's sources, has an
unreadable manifest, is not installable, or has a version of another series. It uninstalls nothing unless
what it updated and installed is installed. With nothing to carry it says so and writes no checkpoint. A
stage that stopped half-way leaves a marker, and the next run restores the target checkpoint before
anything else.

Check the plan first, against the migrated database if you have one:

```bash
odoo-dwg migrate modules --source 12.0 --target 18.0 --database migration_12_to_18
```

While porting, repeat only this stage from the target checkpoint, without the chain:

```bash
./run_migration.sh data/source.dump --redo-modules
```

Renaming a field is the new module's job, in its own `migrations/<version>/pre-migration.py`
(`openupgrade.rename_fields`, which also carries saved filters and export templates). To split one old
module into several, name them all in `--to`, the part that owns its data first:

```bash
odoo-dwg migrate decide acme_custom --source 12.0 --target 18.0 --decision renamed \
  --to acme_stock_inventory acme_report acme_mrp --write
```

The first is renamed from it and runs its migration scripts; the others are installed new, and a new
install runs none. Whatever the old module owned that belongs to them is the first module's to hand over
in its own pre-migration (moving the `ir_model_data` rows to the part's name), or theirs to rebuild.
