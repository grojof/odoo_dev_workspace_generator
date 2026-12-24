# Design

## The valuation at 18.0

OpenUpgrade 19.0 turns each layer without a stock move into a `product.value` with the layer's unit cost
(`stock_account/19.0.1.1/pre-migration.py`). The layer the alignment adds carries the product's cost, so it becomes the
cost 19.0 has on record. After 19.0 there would be nothing to align.

Measured on one 18.0 database with two products at cost 10 and a drift of 7 in their layers, taken to 19.0: aligned, both
have 10.00 on record; not aligned, 8.60 and 10.88. The value on screen is right either way, since 19.0 uses the
product's cost.

## Archiving nothing where the source had no Inventory

"Created by the chain" means newer than every type of the source. With none, that is every type: a chain that
installs Inventory would have had its own types archived.

## Facturae: a rename before the step, not a script of ours in the upgrade path

The step stops while loading data, so the rename must come first. A script in `--upgrade-path` would run beside
OpenUpgrade's own, the day it has one. The driver looks for that script instead, and leaves it the work.

**Rejected: carrying the certificates.** They are private keys. The operator has the file and the password, and
loading them again is one form.
