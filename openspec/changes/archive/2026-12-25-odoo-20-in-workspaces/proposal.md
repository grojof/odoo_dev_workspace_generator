# Odoo 20.0 in workspaces

## Why

Odoo 20.0 is out, with an OCB branch, and a workspace refused it.

Adding the version was not enough. In 20.0 `payment_provider` has `is_live` instead of `state`. The rule for payment
providers did not find its column, counted as not applicable, and a neutralised copy was called clean with its
providers live. The menu already accepted any database by name, so this could happen before this change.

## What changes

- Workspaces accept 20.0. Its bounds come from `odoo/release.py` and the documentation of 20.0.
- Migration chains still end at 19.0: OpenUpgrade 20.0 has not done `base`, `account` or `stock`.
- The catalogue covers 20.0's payment providers.
- The check never calls clean a database newer than the catalogue.

## Impact

- `odoo_dwg/models.py`, `neutralise.py`.
- The other rules were compared on two real databases, 19.0 and 20.0, with the modules they cover: of 46, 33 find their
  table and columns in both, and only the payment one is lost in 20.0. The rest are for older versions or for OCA.
