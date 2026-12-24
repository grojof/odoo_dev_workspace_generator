# Chains that stopped

## Why

The only chains to 18.0 that ended were from 12.0 to 14.0, with Accounting and Inventory. Six invented 17.0 databases,
migrated for real to 19.0 on 2026-12-24, all stopped:

- **At 19.0**, in the tool's own repairs. 19.0 has no `button_install_cancel` for modules, no invoice-matching rules and no
  valuation layers.
- **From 15.0 on**, reading the reconciliation rules: `match_total_amount` is `allow_payment_tolerance` since 15.0.
- **Without Accounting or Inventory**, in repairs that read their tables.
- **On a Spanish database**, inside OpenUpgrade 18.0: it moves the records of Facturae's administrative centres to the
  merged module, and not their model.

## What changes

- A repair looks for its table first, and is left out when its module is not installed.
- The valuation is aligned at 18.0, the last Odoo with layers, whatever the target.
- The matching rule is kept from sources up to 14.0 only. Nothing deletes it from 13.0 on.
- Facturae's centres take 18.0's names before the step.

## Impact

- `odoo_dwg/templates.py`, `sourceconfig.py`, `valuation.py`, `modulestates.py` and the new `facturae.py`.
