# Negative stock, and the analytic lines of grouped invoices

## Why

- **Negative stock at average cost.** On a receipt, Odoo replaces the cost the missing units left at with their real
  one. It finds them by the outgoing layers that still owe a quantity. OpenUpgrade 13.0 creates those layers owing
  nothing, and the alignment empties every layer. Measured on a real 18.0: -5 units at 10, then 10 received at 12, gives
  a cost of 14.00 and a value of 70.00; Odoo without a migration gives 12.00 and 60.00.
- **Analytic lines.** 12.0 groups invoice items by account, taxes, product and analytic account
  (`inv_line_characteristic_hashcode`). The repair works on account and taxes, so a group can have several items, and
  the analytic lines of all of them went to the largest line.
- **Tax grids.** A line that takes its own taxes back kept the grids of the taxes it loses. The refresh of the grids
  corrects it only for targets from 17.0 and in open periods.

## What changes

- The newest deliveries owe the missing units. Where their cost is not the product's, the product is listed.
- Each reference moves to the line most like its item.
- The line takes the grids of the item whose amount it takes.

## Impact

- `odoo_dwg/valuation.py`, `odoo_dwg/ungroup.py`.
