---
type: reference
title: "What the driver repairs"
description: "What OpenUpgrade and some OCA modules leave wrong, what the migration driver does about each, and what is left for you."
tags: [migration, driver, repairs, accounting, stock]
audience: [developer]
updated: 2026-12-25
---

# What the driver repairs

Some steps end well and leave the database wrong: a tax counted twice, an invoice with an extra line, a product at another
cost. The driver repairs what this project has met and understood. You do not start any of it.

- Each repair runs only in the chains and with the modules it is for.
- Those that rewrite accounting or stock check their own result: if an amount changed that should not, nothing is kept and
  the run stops.
- It lists what it changed, and what it left, in a file of the environment's `logs/`.

| When | What it repairs | In chains | List in `logs/` | Left for you |
|---|---|---|---|---|
| Before 15.0 | [Contacts of several companies](#before-150-the-contacts-of-several-companies) | through 15.0 | `15.0-company-contacts.tsv` | Every company sees those contacts from then on |
| Before 18.0 | [Facturae's administrative centres](#before-180-facturae-and-the-electronic-invoicing-certificates) | through 18.0 | — | **Load the electronic-invoicing certificates again** |
| After 13.0 | [Taxes added to journal items](#after-130-taxes-added-to-journal-items) | from 12.0 | `13.0-taxes-taken-back.tsv` | — |
| After 13.0 | [Reverse-charge taxes without accounts](#after-130-reverse-charge-taxes-without-accounts) | from 12.0 | `13.0-group-tax-accounts.tsv` | OCA's `account_chart_update`, once, at the end |
| At 14.0 | [Statement lines stored as reconciled](#at-140-statement-lines-stored-as-reconciled) | from 12.0 or 13.0 | — | Nothing: it only checks |
| After 14.0 | [The SII certificate file](#after-140-the-sii-certificate-file) | from 12.0 or 13.0 | — | Obtain the keys again with its password |
| After 18.0 | [Stock valuation](#after-180-stock-valuation) | from 12.0, through 18.0 | `18.0-valuation-aligned.tsv` | Products listed as `adjust`, and those with automated valuation, FIFO or lots |
| At the target | [Filed tax declarations](#at-the-target-filed-tax-declarations) | all | `<target>-declaration-boxes-put-back.tsv` | — |
| At the target | [Grouped invoice items](#at-the-target-grouped-invoice-items) | from 12.0 to 16.0 or later | `<target>-grouped-invoice-items-left.tsv` | Invoices of closed periods keep the extra line |
| At the target | [Payments](#at-the-target-payments) | through 18.0 | `<target>-payments-repaired.tsv` | Those listed as `duplicate-kept` or `no-journal` |
| At the target | [Tax grids](#at-the-target-tax-grids) | through 17.0 | `<target>-tax-grids.tsv` | Taxes that differ from their template |
| At the target | [Warehouse, reconciliation and mail alias configuration](#at-the-target-configuration-the-chain-changes) | through 18.0 | `<target>-source-configuration.tsv` | — |
| At the target | [Rows that point at menus](#at-the-target-hidden-menus-and-other-rows-that-point-at-menus) | all | `<target>-menu-references.tsv` | Menus with no successor |
| At the target | [Saved filters and exports](#at-the-target-saved-filters-and-exports) | from 12.0 | `<target>-saved-paths.tsv`, `<step>-saved-filters.tsv` | What `migrate audit` still reports: users save it again |
| At the target | [Pending installs with no code](#at-the-target-pending-installs-with-no-code) | through 18.0 | `<target>-module-states.tsv` | Pending installs that do have code |

"Through 18.0" means that the chain runs that step: 17.0 → 19.0 does, 18.0 → 19.0 does not. In `steps.tsv` each one is a
`repair` line.

**A run resumed from old checkpoints.** Some repairs need something copied from the source at the first restore. If the
source checkpoint was made before the repair existed, the repair is skipped, the driver says so, and the event ends in
`-skipped`. Only a run from the source dump has it.

A closed period, for the repairs that respect it, is one on or before any lock date of the company that covers the entry:

| Lock date | Entries it covers |
|---|---|
| `fiscalyear_lock_date`, `tax_lock_date`, `hard_lock_date` (from 18.0) | all |
| `period_lock_date` (up to 17.0) | all |
| `sale_lock_date`, `purchase_lock_date` (from 18.0) | those of its journals; any other entry, when both dates are set, up to the earlier |

## Before 15.0: the contacts of several companies

Up to 12.0, the contact of a new company belonged to the company of whoever created it. From 13.0 on it belongs to
none, and a warehouse refuses an address of another company. OpenUpgrade 15.0 writes on every warehouse, so a
database with two companies and Inventory stopped there with "Incompatible companies on records".

Before the step, if the contact of a company or of its warehouse belongs to another company, the driver leaves it without
one, as Odoo creates them now, and lists them in `logs/15.0-company-contacts.tsv` (`repair company-contacts` in the step
record). **Every company sees those contacts from then on.** The other contacts keep their company.

## Before 18.0: Facturae, and the electronic-invoicing certificates

Odoo 17.0 installs Facturae by itself on a Spanish database, in three modules. 18.0 has one, and OpenUpgrade 18.0
moves the records of the administrative centres without their model: the step stops with "found record of different
model". The driver renames the model, its table and the partners' roles before the step (`repair facturae-centres`
in the step record). If OpenUpgrade gets a script for it, the driver leaves it to that script.

**Load your electronic-invoicing certificates again in 18.0.** Facturae, SII and Veri\*Factu keep them in another
model there, and OpenUpgrade does not carry them. The step says how many there are (`[warn]`).

## After 13.0: taxes added to journal items

OpenUpgrade 13.0 (`migration_invoice_moves`) builds each invoice line from the journal item the 12.0
invoice had posted, where it can match one. It then gives every reused item its invoice line's taxes with
`INSERT … ON CONFLICT DO NOTHING`, so it *adds* them to the taxes the item already bore and takes none
away. An item grouped in the source, or a payable line matched to an invoice line, can end up bearing two
sets. Its amount does not change, but it now counts in the base of every tax it bears. The OCA AEAT
declarations select lines by their taxes, so a VAT or withholding return recomputed after 13.0 is wrong
for those periods. On the first client this changed a few VAT return and withholding periods, one of them
not filed yet.

What the item bore exists only in the source. For a source up to 12.0:
1. **At the source restore**, before the source checkpoint, the driver copies the source's
   `account_move_line_account_tax_rel` and its highest journal-item id into tables of its own. It records
   `keep source-move-line-taxes`.
2. **Right after the 13.0 step** and its post hook, while tax ids are still the source's, it takes back
   from each reused item (one that existed in the source and that OpenUpgrade linked to an invoice line)
   every tax that the item did not bear in the source and that its invoice line did.

The repair changes no amount, account or balance: it only removes those rows of the relation. Taxes
changed for any other reason stay, such as tax-group children the new model no longer puts on items. Each
tax taken back is listed in `logs/13.0-taxes-taken-back.tsv`, the step record gets `repair
move-line-taxes`, and the tool's tables are dropped.

A run resumed from a source checkpoint taken before this repair existed has nothing to compare with. It
records `repair move-line-taxes-skipped` and says so: only a run from the source dump repairs it.

## After 13.0: reverse-charge taxes without accounts

Up to 12.0 a localisation can model a reverse charge or an intra-community purchase as a group tax with
two children, and the accounts are the children's: `l10n_es` does, with 472 on one child and 477 on the
other. OpenUpgrade 13.0 (`l10n_es` 13.0.4.0) turns each group into one tax, creates its repartition lines
and takes their account from the group, which holds none.

The journal items that existed keep their accounts. A bill posted after the migration puts both tax
amounts on the expense account of its line: nothing fails and the amounts are right, so no data check
sees it. OCA's `account_chart_update` fills the template's accounts when run at 13.0; a chain that goes
on without it keeps the lines without account, and at 18.0 the wizard stops on a tax already used. The
fix is merged upstream (OCA/OpenUpgrade#6047, 2026-10-01); a checkout without it is still repaired.
OpenUpgrade's maintainers still advise running `account_chart_update` once the migration is done: at the
target, not at each step, since every later step changes the taxes again.

For a source up to 12.0, right after the 13.0 step the driver gives each tax repartition line without
account, of a tax with children, the account of its child's repartition line: same document, same
repartition type, same sign, as OpenUpgrade matches the journal items. It keeps the database's own
accounts, which may not be the template's. A line that has an account is left, so once OpenUpgrade sets
them the repair writes nothing. Each line written is listed in `logs/13.0-group-tax-accounts.tsv`, and
the step record gets `repair group-tax-accounts`.

## At 14.0: statement lines stored as reconciled

For a source up to 13.0, OpenUpgrade's 14.0 account post-migration gives every bank statement line
without an entry one, through the ORM (`fill_statement_lines_with_no_move`). It then computes the lines'
`is_reconciled` and `amount_residual` in raw SQL (`fill_account_bank_statement_line_reconciliation`).
There used to be no flush in between: the ORM still held the values it computed while each move had no
suspense line yet (`is_reconciled = True`), and a later flush wrote them over the SQL result. A line
still waiting in the suspense account then read as reconciled, and the reconciliation screen hid it.

[OCA/OpenUpgrade#6005](https://github.com/OCA/OpenUpgrade/pull/6005) flushes the lines before the SQL.
It was merged into 14.0 on 2026-09-25, so the driver no longer repairs anything here:
- **Before the 14.0 step** it checks that the checkout's `account/14.0.1.1/post-migration.py` holds that
  flush. It stops before the step when the checkout predates it, with the command that updates it
  (`git -C <checkout> pull --ff-only`, or regenerating the environment).
- **After the step and its post hook** it counts the lines stored as reconciled whose entry still has a
  line on the suspense account, with the same selection `migrate audit` uses. None records
  `check statement-lines-is-reconciled` in `logs/steps.tsv`. Any stops the step before its checkpoint,
  with the count: with the fix, that would be a defect nobody knows about yet.

## After 14.0: the SII certificate file

Up to 13.0, `l10n_es_aeat_sii` keeps the AEAT certificate (the `.p12`) in a column of its own table. The
14.0 migration of `l10n_es_aeat_sii_oca` creates one `l10n.es.aeat.certificate` per old record, but it
moves attachments only, so the file never reaches the new model. Right after the 14.0 step, the driver carries
each file from the old table, through OpenUpgrade's legacy link, when the new certificate has none, and
records `repair sii-certificate-file` whether or not there was a file to carry (its output says how many). The keys are files on the old server's disk: on the new server,
open each certificate and obtain the keys again with its password.

## After 18.0: stock valuation

Up to 12.0 there are no valuation layers: a product is worth its stock on hand times its cost.
OpenUpgrade 13.0 builds the layers by replaying moves and price history, and two flaws of that replay
leave value away from quantity times cost:
- in 12.0 a receipt's averaged cost reaches the price history a moment before the move, so the replay
  counts it once as a revaluation and once as the receipt;
- a receipt that brings negative stock back to zero keeps its value on no quantity.

The layers' quantity can also differ from the stock on hand where the source's quants and moves already
disagreed. Odoo 18 values products from their layers, so its valuation screens show neither the source's
figure nor the stock there is, and its average cost would take the drift in.

For a target from 18.0, the 18.0 step's own Odoo adds, before its checkpoint,
one layer per storable product that differs. The layer is labelled "Migration: align to on-hand quantity
and cost", and its quantity and value bring the product to the stock Odoo values (internal locations, and
transit ones with a company; not stock another owner holds), at the product's cost.
- Average-cost products get their remaining quantity and value on that layer, as emptying and refilling
  the stock does.
- For those with **negative stock**, the last deliveries owe the missing units again, as Odoo leaves them, so the next
  receipt sets the same cost as without a migration. If those deliveries left at another cost, the list has the
  product as `adjust`: bring it to zero with an inventory adjustment before its next receipt.
- Only periodic valuation is aligned. Automated-valuation, FIFO and lot-valued products are left and
  listed.
- Nothing is kept if a journal entry would appear, a cost would change, or a product would not end
  aligned.
- The list is `logs/18.0-valuation-aligned.tsv`.
- On the way to 19.0 it also runs at 18.0: 19.0 has no layers, and OpenUpgrade takes this one as the product's
  cost.

The source valued internal locations only; Odoo 18 also values a transit location with a company. A quant
in transit therefore makes the 18 figure differ from the source's by exactly its value.

## At the target: filed tax declarations

The OCA AEAT modules store each filed declaration's boxes (`l10n_es_aeat_tax_line`) linked to the journal
items that make them up, and each box points at the map line it was computed with, with a cascading
foreign key. When a later version of a module stops shipping an old map, Odoo deletes that map's records at
the module update, and every filed declaration of those periods loses its boxes. OCA's 303 module dropped
its July 2021 to December 2022 map in 17.0, and one of that map's boxes in 13.0. Nothing fails.

So the driver copies, at the source restore, every box, its links, and the maps and map lines they use
(`keep filed-declarations` in the step record). At the target, after the post hook and before the
grouped-items repair, it puts back whatever the chain deleted, with the same ids. It checks that every box
the source held is there with its filed amount, or keeps nothing and stops. It lists what it put back in
`logs/<target>-declaration-boxes-put-back.tsv` (`repair filed-declarations`). Computing such a period
again needs the old map's taxes, which the module no longer has; what was filed is what the boxes hold. A run resumed from a
checkpoint without that copy puts nothing back, and records `repair filed-declarations-skipped`.

## At the target: grouped invoice items

Up to 12.0, an invoice can be posted with its journal items grouped: one per account and taxes instead of
one per invoice line (the journal's *Group invoice lines*, or a module doing the same). OpenUpgrade 13.0
(`migration_invoice_moves`) keeps such an item with the amount, marks it `exclude_from_invoice_tab`, and
inserts the invoice lines it stands for with a zero balance. 13.0 to 15.0 hide the item. OpenUpgrade 16.0
(`_account_move_fast_fill_display_type`) types it `product` without reading that flag. From 16.0 on,
every such invoice shows an extra "/" line with its whole amount, while its real lines carry none.

Accounts and tax-based declarations stay right. The invoice analysis does not: every such sale and
purchase lands under "no product", quantities count twice, and margins by product are wrong. Every
reprint and every credit note carries the extra line. Resetting one such invoice to draft makes Odoo
itself move the amounts back to the lines.

For a chain from 12.0 or older to 16.0 or later, the driver does that for the invoices of open periods,
and for any invoice still open. It runs right after the target step and its post hook, before the
checkpoint, in one SQL transaction, one group at a time: one move, one account and one set of taxes.

A paid invoice of a closed period keeps OpenUpgrade's result, the extra line with the
whole amount, and is counted. The repair would not change its balances or its taxes, but it would
change the journal detail of a year already closed and declared, and OpenUpgrade's maintainers advise
against changing closed fiscal years (OCA/OpenUpgrade#3054). An invoice still open is repaired wherever
it is dated, since a payment or a credit note on it needs its lines.
- **An amount only moves inside a group**, so no account's, partner's or tax's sum can change. A VAT
  return or EC sales list filed from the source recomputes the same. On the first client's database every
  filed one was recalculated before and after, identical.
- **Each line takes its own amount** in the document's direction, and the cents of rounding go to the
  largest line. On a reconcilable account the lines stay open, as the grouped item was.
- **A line OpenUpgrade 13.0 gave the union of its group's taxes** takes back its own, read from the
  source's `account_invoice_line_tax`.
- **A source journal item at zero that OpenUpgrade 13.0 reused as an invoice line** (its invoice line
  marked `aml_matched`) keeps its zero, taxes and links: a filed declaration box may count it. A group
  that needed it is left.
- **What pointed at the grouped item moves.** A many-to-many link is copied to the lines. An analytic line
  and an EC sales list detail move to the line most like it: the one with its analytic accounts, then with its product, then
  the largest.

Before committing, the repair checks, per move:
- balances per account and partner, per tax, and the move's balance;
- the invoices' stored amounts;
- that no link or reference was lost;
- that every record a repaired grouped item was linked to (a declaration box, a VAT book line) adds up
  to the same over its journal items: what an auditor sees when drilling into a box.

If any check fails, nothing is kept and the run stops, naming the check.

A group is left as it is, and listed with its reason in `logs/<target>-grouped-invoice-items-left.tsv`,
when:
- its amounts do not add up;
- the invoice is in a foreign currency;
- the grouped item is already reconciled, partly or fully;
- a grouped item has no invoice line, or an invoice line no grouped item;
- its grouped items have different partners;
- something else points at the grouped item (a reconciliation, say).

In the step record it is `repair grouped-invoice-items`. A resumed run finds it in the checkpoint.
Analysing the first client's database, the left groups were invoices the source itself held
inconsistently: lines at zero with a journal entry edited by hand, or entry taxes that differ from the
lines'.

## At the target: payments

Three things are wrong with a migrated database's payments, and no step repairs them:
- OCA `account_payment_order` 14.0 creates one payment per bank payment line, joining the journal items
  that carry the line. When an operator's own entry repeats a line's reference (an expense or a reversal
  of a remittance), the line gets one payment per entry. Every payment list then counts the extra ones,
  though no journal item points at them.
- OpenUpgrade 18.0 fills a payment's journal from its entry only when the entry's journal is a bank, cash
  or credit one. A payment order posted through a miscellaneous journal leaves its payments with none,
  though Odoo 18 requires one.
- OpenUpgrade 18.0 marks a payment `paid` only when its entry's `payment_state` is, which a payment's
  entry never is in 17. Every posted payment stays "In process". The payment-order payments also keep
  empty reconciliation flags.

When the chain crosses 18.0, the target step repairs them after the grouped items and before its
checkpoint, and lists everything in `logs/<target>-payments-repaired.tsv`:
1. **Duplicates**, in SQL. A bank payment line with several payments keeps the one on its order's own
   entry. The others are removed only when nothing points at them but their own links: their own entry,
   and payment lines the kept payment also has. Anything else keeps them, listed as `duplicate-kept` with
   the reason.
2. **Journals**, in SQL. A payment with no journal gets its order's journal, when that journal is a bank,
   cash or credit one with exactly one method line for the payment's method. An ORM write would rewrite
   the payment's entry, so this is SQL, and the entry keeps its journal and name. Payments left without
   a journal are listed as `no-journal`.
3. **States**, with the target's own Odoo. Every posted payment's state and reconciliation flags, then
   every posted invoice's payment status, are recomputed with Odoo's methods, and nothing is written
   through the ORM. A payment's state reads its invoices' status, and an invoice's reads its payments', so
   the recompute repeats until neither changes. Every journal item and entry is fingerprinted before and
   after; any difference rolls it all back and stops the step.

An invoice settled only by credit notes, or a credit note settled only by journal entries, is "Reversed"
in 18, where 12 had no such status: the recompute gives it that status, and lists it.

## At the target: tax grids

In 17.0 and 18.0 a localisation's tax report generates signed tax tags (`+mod303[01]`, `-mod303[01]`), and its
tax templates reference them (19.0 goes back to unsigned ones). A database migrated from an older version keeps its first chart's unsigned
tags on every tax repartition line and journal item.
- The native step that retags existing taxes is the chart template's reload (`l10n_es` runs it in
  `migrations/5.4/end-migrate.py`).
- OpenUpgrade 17.0 turns it off. Its own script then tries to delete the old tags, which foreign keys
  refuse.
- New invoices would carry grids no 18 report reads. Journal items may also carry every box of their tax,
  a union OpenUpgrade 13.0 left.

When the chain crosses 17.0, the target step runs the target's own Odoo after the valuation alignment:
1. **The tags of each tax, from its template.** For a tax whose template is unchanged (amount type, amount
   and repartition lines), only its repartition lines' tags are set. The lines are paired by document, type
   and factor, and by account if that is not enough. Any other tax is left and listed with its reason.
2. **The grids of every journal item of an open period**, by the rule Odoo applies when it posts:
   - a tax line takes its repartition line's tags;
   - a base line takes its taxes' base repartition tags for the document's type (credit note or invoice). A
     group of taxes stands for its children;
   - a tax due on payment sets none on the invoice: its grids go on the cash-basis entry of the payment;
   - lines of other plain entries, whose type depends on more than the move, are left and counted.

   A closed period's items keep their grids, as OCA's `account_chart_update` leaves them: their taxes are
   declared. They are counted.
3. **Old tags archived.** Tax tags that were in use, that nothing uses any more and that no tax report
   generates are archived, not deleted.

Nothing is kept if a journal item's amounts, taxes or sign would change. The list is
`logs/<target>-tax-grids.tsv`. The OCA AEAT declarations select journal items by tax, not by grid, so
their figures do not change. The grids serve reports that read tags, and the documents posted from now on.

## At the target: configuration the chain changes

OpenUpgrade changes some configuration on the way that the operator never asked to change:
- **Return types.** 15.0 gives each warehouse a "Returns" operation type and points its delivery type's
  returns at it, and its receipt type's at the delivery type. It overwrites what was there, so a warehouse
  whose customer returns went to its own type loses that flow.
- **Operation types created active.** 18.0 creates the multi-step reception types (storage, quality
  control, cross-dock) active on every active warehouse, where Odoo creates them archived for a one-step
  warehouse. It fills the default locations 18 requires only on active types.
- **The invoice-matching rule.** 13.0 deletes Odoo's default reconciliation rule. 19.0 has no such rules, so there
  it is only listed.
- **Journal mail aliases.** 13.0 recreates each journal's alias under the journal's name instead of its
  own.

For a target from 18.0, the driver keeps the source's return types, reconciliation rules and alias names
at the source restore (`keep source-configuration` in the step record). After the tax grids, the target's
Odoo:
- puts back each type's source return type;
- archives the types the chain created that nothing uses (a created type something already uses stays
  active, and is listed);
- computes the missing default locations with Odoo's own rule, only where they are missing;
- recreates the deleted default rule with the source's values, including whether it validated
  automatically, with the renames and the tolerance inversion OpenUpgrade 15.0 applies;
- gives each journal alias its source name.

The list is `logs/<target>-source-configuration.tsv`. A resumed run whose source checkpoint predates
this skips it, says so, and records `repair source-configuration-skipped`.

## At the target: hidden menus and other rows that point at menus

A module outside Odoo's core can reference menus through a many2many table. For example, a module that
hides menus from some users or groups stores one row per user or group and menu. When OpenUpgrade deletes
a menu Odoo replaced, PostgreSQL deletes those rows with it, and nothing says so. For example:
- 13.0 deletes the four invoice menus of `account`;
- 16.0 deletes `sale.menu_report_product_all`.

At the source restore, the driver keeps every row of each two-column table that references `ir_ui_menu`,
with the menu's external id (`keep menu-references` in the step record). `ir_ui_menu_group_rel` is left
out, because each module update rewrites it from the module's data. After the source configuration, the
target step puts back every kept row that is missing:
- on the same menu, found by its external id, even if the chain created it again under a new id;
- on its successor, for the menus the chain replaced. `odoo_dwg/menurefs.py` declares each successor
  with its evidence: the OpenUpgrade analysis, and both menus opening the same documents.

A row whose menu has no successor, whose user or group is gone, or whose table is gone is listed and not
inserted. The Purchase app's vendor bills menu (13.0) is declared without a successor, because the
Invoicing app's is another app's menu. The list is `logs/<target>-menu-references.tsv`. A resumed run
whose source checkpoint predates this skips it, says so, and records `repair menu-references-skipped`.

Hiding a menu is not access control. A user can still open what the hidden menu opens through a link or
another menu. Rights come from groups and record rules.

## At the target: saved filters and exports

Saved filters and export lists cross the chain as records, but the field names inside them are not
rewritten when Odoo rebuilds a model or a renamed field sits inside a path. `migrate audit` finds them.
For a source up to 12.0, the target step rewrites those whose field has a successor, after the menu
references. `odoo_dwg/savedpaths.py` declares each successor with where the chain moved the field's
data. For example:
- the invoice fields moved from `account.invoice` to `account.move` (`date_invoice` to
  `invoice_date`, `number` to `name`);
- `move_lines` became `move_ids`, and `qty_done` became `quantity`;
- the partner flags became ranks;
- the journal's two default accounts became one;
- account types became a selection, with their values.

Paths are followed through the target's relations, in domains, groupings, orders, sorts and export
columns. A domain is parsed, never evaluated.

What cannot be rewritten stays as it is:
- a filter with a leaf, grouping or sort that has no successor is left whole;
- an export column with no successor is dropped, and a column that ends up equal to another is kept
  once;
- a model that is gone leaves its filters and exports untouched.

Everything is listed in `logs/<target>-saved-paths.tsv`. Run `migrate audit` afterwards: what it
still reports is what users save again.

OpenUpgrade also archives, at every step, each active filter whose domain or grouping stops loading,
and nothing reactivates it: a filter the rewrite repaired would stay hidden. So the driver keeps which
filters were active at the source restore, and after the rewrite, and again at the end of the
client-modules stage:
1. a filter saved on a window action the chain deleted moves to the target's action for the same
   documents (Odoo 12's invoice actions, one per invoice type, to the move actions for that type);
2. the filters the chain archived are reactivated;
3. OpenUpgrade's own check (`disable_invalid_filters`) runs again, so one still invalid is archived by
   the same rule.

Each filter moved, reactivated or left is listed in `logs/<step>-saved-filters.tsv`. A filter archived
in the source stays archived.

When the run completes, the driver drops its kept tables (`odwg_kept_*`) from the working database. The
checkpoints keep them, so a resumed run and `--redo-modules` still find them.

A field with the same name and another meaning is not seen: an invoice's `name` was its description in
12.0 and is its number from 13.0, and its `state` no longer says paid. Check exports made on invoices by
hand.

## At the target: pending installs with no code

OpenUpgrade 18.0 patches `update_list` to mark "to install" every auto-install module whose recorded
dependencies are installed, even when its code no longer exists. Dependencies merged or renamed along
the chain make old auto-install modules look satisfied. Odoo skips them and reports "Some modules have
inconsistent states" at every later module operation.

When the chain crosses 18.0, the target step runs the target's Odoo last before its checkpoint:
- each pending install whose code Odoo cannot find (`get_module_path`) is cancelled, as the Apps screen of 18.0
  does;
- a pending install whose code exists is left for you to install or cancel.

Both are listed in `logs/<target>-module-states.tsv`. Modules left "to upgrade" with no code are the
client's own, waiting for their port, or were Odoo's; `decisions.json` and the client-modules stage deal with
those.
