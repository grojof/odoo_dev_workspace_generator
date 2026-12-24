# Design

## The rule, from Odoo's source

The same in 17.0, 18.0 and 19.0:

- `account_tax.py`, `_add_accounting_data_to_base_line_tax_details` (18.0): a line's taxes are flattened, and only
  those with `tax_exigibility = 'on_invoice'` set tags.
- `account_partial_reconcile.py`, `_prepare_cash_basis_base_line_vals` and `_prepare_cash_basis_tax_line_vals`:
  the payment's entry gets the tags of the taxes `on_payment`.

The cash-basis entries have to be recomputed with the invoices. Taking a tax's grids off the invoice and leaving
the source chart's on its payment would drop the paid part from the report.

A cash-basis entry names its invoice in `tax_cash_basis_origin_move_id`. Entries from before 14.0 name only the
reconciliation, so the invoice is the one side of it that is an invoice. When both sides are, the entry is left.

## Tags written directly

The reload (`_pre_reload_data`, then `_load_data`) pairs lines by position, and in 17.0 its first half also
renames the taxes it would replace. The refresh keeps its rule for an unchanged template and writes only
`tag_ids`.

Lines that share document, type and factor with different tags are told apart by account. When the client changed
those accounts, one line left over is the template's one left over; with more, the tax is left and listed.

- **Rejected: position as the last resort.** A wrong box in a tax return is worse than a listed tax.

## Lock dates that not every version has

One SQL condition serves every target. It reads `sale_lock_date` and the like unqualified, inside a subquery
where those names are null: PostgreSQL takes the company's column where it exists, and the null where it does not.
