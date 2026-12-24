## MODIFIED Requirements

### Requirement: Grouped invoice items become the invoice lines they stand for, after the target step

For a chain whose source is 12.0 or older and whose target is 16.0 or later, the driver SHALL repair the
invoices whose journal items were grouped at the source. It SHALL run right after the target step and its
post hook, and before neutralising and checkpointing.

It SHALL repair only invoices of open periods, or with an amount still open. A paid invoice of a closed period
SHALL keep OpenUpgrade's result, the grouped item as a line of its own, as OpenUpgrade's maintainers advise
(OCA/OpenUpgrade#3054); the repair SHALL say how many it kept that way.

An open period is one after every lock date that covers the move:
- `fiscalyear_lock_date`, `tax_lock_date` and, from 18.0, `hard_lock_date`;
- `period_lock_date`, up to 17.0;
- from 18.0, `sale_lock_date` for a move of a sales journal and `purchase_lock_date` for one of a purchase
  journal; for any other move, the earlier of the two when both are set.

A grouped item is a journal item of an invoice or credit note that:
- OpenUpgrade 13.0 excluded from the invoice tab;
- is typed as a product line;
- has no invoice line of its own.

The repair SHALL work on each group of one move, one account and one set of taxes. A group is repaired when:
- its grouped items and its zero-amount invoice lines add up to the same amount, in the document's
  direction;
- the move is in its company's currency;
- no grouped item of the group is reconciled, partly or fully;
- nothing points at a grouped item that the repair does not know how to move.

A zero-amount invoice line is one OpenUpgrade 13.0 inserted at a zero amount. A source journal item that
OpenUpgrade 13.0 reused as an invoice line (its invoice line marked as matched) is not one. It SHALL keep its
zero, its taxes and every link it has, because a filed declaration's detail may count it; a group that needed
it is left. A zero-amount invoice line SHALL be keyed on its own source invoice line's taxes when these are
known, and SHALL take them. When the move has a single grouped account and its lines add up to it, the lines SHALL
take that account.

In a repaired group:
- each invoice line SHALL take its own amount, in the document's direction, with the grouped item's
  partner;
- the cents of rounding SHALL go to the group's largest line;
- on a reconcilable account, each line SHALL stay open for its amount, as the grouped item was;
- a many-to-many link to a grouped item SHALL be copied to every line of the group, except the line's own
  attributes (its taxes, its tax tags, its analytic accounts), which each line keeps as its own;
- a line that takes back its own taxes SHALL take the tax tags of the grouped item, which has those taxes;
- a known single reference (an analytic line, and an EC sales list record or refund detail) SHALL move to the line of
  the group most like the item it pointed at: the same analytic accounts first, then the same product, then the largest;
- the grouped items SHALL then be deleted.

Other groups SHALL be left as they are, with the reason for each.

The repair SHALL run in one transaction and commit only if all of these hold:
- every changed move is balanced;
- per move, the balance of each account, of each account and partner, and of the lines bearing each tax is
  unchanged, and so is the amount still open per account and partner;
- the invoices' stored amounts are unchanged;
- no link to a deleted item is lost, and no reference to one either: each analytic line and detail is
  still there;
- every record a repaired grouped item was linked to adds up to the same amount over its linked journal
  items (what a declaration box shows when drilled into).

Otherwise it SHALL keep nothing and stop the run, naming the check that failed. It SHALL print the groups
it repaired and left, record the repair in the step record, and write the groups it left, with the reason,
to a file in the environment's logs. It SHALL do nothing when the database has no grouped items or lacks
the columns it reads.

#### Scenario: One account, several analytic accounts

- **WHEN** an invoice has two lines on one account and tax, each with its own analytic account
- **THEN** each analytic line points at the invoice line of its analytic account

#### Scenario: A 12.0 → 18.0 chain

- **WHEN** the driver of a 12.0 → 18.0 chain is generated
- **THEN** its 18.0 block repairs the grouped invoice items after the post hook and before the checkpoint,
  and no other step does

#### Scenario: A chain that does not need it

- **WHEN** the driver of a 13.0 → 18.0 or of a 12.0 → 15.0 chain is generated
- **THEN** no step repairs grouped invoice items

#### Scenario: An invoice with two products grouped into one item

- **WHEN** a posted invoice has two invoice lines at zero amount and one grouped item on their account and
  taxes that carries their sum
- **THEN** each invoice line carries its own amount, the grouped item is gone, and the move, its accounts,
  its partners and its taxes add up as before

#### Scenario: Lines that cancel out

- **WHEN** an invoice has a line and its opposite on one account, under different taxes, grouped into one
  item per tax
- **THEN** each line takes its own signed amount from the item with its taxes, and each tax's base is
  unchanged

#### Scenario: A group that does not add up

- **WHEN** a grouped item's amount differs from the sum of the invoice lines on its account and taxes
- **THEN** that group is left grouped, is named with its reason, and the other groups of the move are
  still repaired

#### Scenario: A source item at zero reused as an invoice line

- **WHEN** a source journal item at zero, counted in a declaration box, was reused by OpenUpgrade 13.0 for an
  invoice line with other taxes, and its group needs it to add up
- **THEN** the item keeps its zero, its taxes and its box, the group is left and named, and the box's detail
  adds up as before

#### Scenario: A check that fails

- **WHEN** any of the checks does not hold after the repair
- **THEN** the database is left as the target step left it and the run stops naming the check

#### Scenario: A resumed run

- **WHEN** a run resumes after the target checkpoint
- **THEN** the repair does not run again, since the checkpoint already holds its result

#### Scenario: A paid invoice of a closed period

- **WHEN** a grouped invoice is dated on or before its company's lock date and nothing of it is open
- **THEN** its grouped item and zero-amount lines stay as OpenUpgrade left them, and the repair counts it

#### Scenario: An invoice of a closed period still open

- **WHEN** a grouped invoice is dated on or before its company's lock date and has an amount open
- **THEN** it is repaired like an invoice of an open period

### Requirement: Stock valuation layers are aligned to on-hand quantity and cost after the target step

For a source up to 12.0 and a target from 18.0, the target step SHALL, after the payments repair and before
its checkpoint, run the target's Odoo to add one valuation layer per storable product with periodic
valuation whose layers' quantity or value differs from its stock on hand, as Odoo values it, at its cost.
The layer SHALL carry that difference, the product's cost and the description "Migration: align to on-hand
quantity and cost". For an average-cost product the layer SHALL hold the remaining quantity and value, and
the earlier layers none.

Where such a product has negative stock, its newest outgoing layers with a stock move SHALL owe the missing quantity, so
that Odoo compensates it on the next receipt. Where those layers do not make it up, or have a cost other than the
product's, they SHALL owe nothing, and the product SHALL be listed to be brought to zero by an adjustment.

It SHALL leave, and list, products with automated valuation, FIFO or lot valuation. It SHALL keep nothing
when a journal entry would be created, a cost would change, or an adjusted product would not end at on-hand
quantity times cost. It SHALL list every product aligned, with its quantity and value before and after, and
every product left, in `logs/<target>-valuation-aligned.tsv`.

#### Scenario: Layers rebuilt with drift

- **WHEN** a product's layers hold more value than its stock on hand times its cost
- **THEN** a labelled layer brings them to that value, and no journal entry is created

#### Scenario: Negative stock

- **WHEN** an average-cost product has -5 units on hand at 10, is aligned, and then receives 10 units at 12
- **THEN** its cost is 12 and its value 60, as in an Odoo that was never migrated

#### Scenario: Automated valuation

- **WHEN** a product's category values it in real time
- **THEN** its layers are left as they are and the product is listed

#### Scenario: A second run

- **WHEN** the alignment runs on a database it already aligned
- **THEN** it adds no layer
