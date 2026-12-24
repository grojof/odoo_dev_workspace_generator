# Set tax grids as Odoo posts them

## Why

The refresh of the tax grids changed grids that were right. Measured on 2026-12-24 on invoices that Odoo 18.0
itself posted, one per tax of each chart, where a correct refresh changes nothing:

| Chart | What it did |
|---|---|
| Spain | 6 journal items lost boxes, those of the group of taxes for imports (DUA) |
| India | 72 items lost their base grids: its CGST and SGST taxes are groups |
| Mexico | 42 items of unpaid invoices gained the DIOT grids of taxes due on payment |
| Any | 26 tags no tax had used yet were archived |

It also:
- reported 0 items regridded in the Spanish case;
- took boxes from the wrong repartition line when a tax holds its lines in another order than its template:
  with the -100 % line first, 53 Spanish items changed;
- failed on 19.0, whose journal items have no `tax_tag_invert`;
- took as open the periods a client closes for sales, for purchases, for everyone (18.0) or for non-advisers
  (up to 17.0). The repair of grouped invoice items shared that condition.

## What changes

- Journal items get the grids Odoo sets: a group stands for its children, and a tax due on payment sets them on
  the payment's cash-basis entry and not on the invoice.
- Repartition lines are paired with the template's by what they are, not by position.
- Only tags that were in use and are not any more are archived.
- Every lock date counts, on the moves it covers.
- `tools/verify_tax_grids.py` runs the SQL on a throwaway PostgreSQL.

## Non-goals

- Plain entries other than cash-basis ones: their type depends on more than the move.
- The grids of closed periods.

## Impact

- `odoo_dwg/{taxgrids,lockdates}.py`, and `ungroup.py` through the second.
