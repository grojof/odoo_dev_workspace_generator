## RENAMED Requirements

- FROM: `### Requirement: Stock valuation layers are aligned to on-hand quantity and cost after the target step`
- TO: `### Requirement: Stock valuation layers are aligned to on-hand quantity and cost after the 18.0 step`

## MODIFIED Requirements

### Requirement: Stock valuation layers are aligned to on-hand quantity and cost after the 18.0 step

For a source up to 12.0 and a target from 18.0, the 18.0 step SHALL, after its other repairs and before
its checkpoint, run 18.0's Odoo to add one valuation layer per storable product with periodic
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
every product left, in `logs/18.0-valuation-aligned.tsv`. A later target SHALL NOT repeat it: 19.0 has no
layers, and OpenUpgrade 19.0 takes the added one as the product's cost.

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

#### Scenario: A chain to 19.0

- **WHEN** the driver of a 12.0 → 19.0 chain is generated
- **THEN** its 18.0 step aligns the layers and its 19.0 step does not

### Requirement: Source configuration the chain changes is put back at the target step

For a target from 18.0, the driver SHALL keep, at the source restore:
- every operation type's return type;
- the reconciliation rules, with their external ids, from a source up to 14.0;
- each journal's alias name.

After the tax grids and before its checkpoint, the target step SHALL run the target's Odoo to:
- put back each existing operation type's source return type, where that type still exists;
- archive each operation type the chain created that nothing but its warehouse and other created types
  points at;
- compute the default locations of the types that lack them, on the missing field only;
- recreate the source's default invoice-matching rule, when the company has no such rule, with the
  source's values and the field mapping of OpenUpgrade 15.0;
- give each journal's alias its source name.

Where the source had no operation types, it SHALL archive none: the chain installed Inventory, and every type is
new. Where the target has no invoice-matching rules, as 19.0, it SHALL list the source's default rule and create
none.

It SHALL list everything it changed in `logs/<target>-source-configuration.tsv`. When the source checkpoint
holds no kept configuration, it SHALL skip this, say so, and record it.

#### Scenario: Returns redirected by the chain

- **WHEN** a delivery type returned to its own type in the source and the chain pointed it at a new
  "Returns" type
- **THEN** it returns to its source type again, and the unused "Returns" type is archived

#### Scenario: A resumed run from an older checkpoint

- **WHEN** the source checkpoint does not hold the kept configuration
- **THEN** the step warns, records the skip, and changes nothing

### Requirement: Pending installs with no code are cancelled after the target step

When the chain crosses 18.0, the target step SHALL, last before its checkpoint, run the target's Odoo to
cancel the pending install of every module in state "to install" whose code Odoo cannot find on the
step's addons path, with the values Odoo 18.0 gives a cancelled install. It SHALL leave a pending install whose code exists. It SHALL list both in
`logs/<target>-module-states.tsv`.

#### Scenario: An auto-install module whose code is gone

- **WHEN** the chain leaves an auto-install module "to install" and no addons path holds it
- **THEN** its install is cancelled and listed, and the client-modules stage does not meet it

## ADDED Requirements

### Requirement: A repair of a module that is not installed is left out

Before a repair that reads the tables of Accounting or Inventory, the driver SHALL look for the table it reads, and
SHALL leave the repair out, with no line in the step record, when the database does not have it. When it cannot
look, it SHALL stop.

#### Scenario: A database without Accounting

- **WHEN** a chain to 18.0 runs on a database with neither Accounting nor Inventory
- **THEN** it ends, and the step record has no payments, tax or valuation repair

### Requirement: Facturae's administrative centres take 18.0's names before the 18.0 step

For a chain that crosses 18.0, after the step's pre hook and before OpenUpgrade, the driver SHALL rename the model
`l10n_es_edi_facturae_adm_centers.ac_role_type`, its table and the partners' relation to the names Odoo 18.0 gives
them, in one transaction, when the database has them. It SHALL leave it to OpenUpgrade when the checkout has a pre
script for `l10n_es_edi_facturae` at 18.0.

It SHALL count the rows of 17.0's electronic-invoicing certificate tables, and say, for each table that has some,
that OpenUpgrade does not carry them and that they must be loaded again.

#### Scenario: A Spanish 17.0 database

- **WHEN** a 17.0 database with `l10n_es_edi_facturae_adm_centers` goes through the 18.0 step
- **THEN** the step ends, and each partner keeps its role in the administrative centre
