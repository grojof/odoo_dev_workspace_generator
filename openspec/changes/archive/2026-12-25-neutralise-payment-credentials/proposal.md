# Neutralise payment credentials and card terminals

## Why

A neutralised copy could charge a card.

- `pos_stripe` takes the key of the company's Stripe provider without looking at its state. In a real 19.0 database,
  neutralised and called clean, connecting the terminal and charging 10 called Stripe with production's key.
- 12.0's `payment_stripe` has one address, `api.stripe.com`. The "test" environment the rule sets uses the live key.
- The catalogue did not cover any card terminal or cash machine of the point of sale.

Odoo's own neutralisation replaces these keys and settings. It leaves two terminals: Six and Worldline.

A reference made from a neutralised copy has production's values in the record. The read-only role could read them.

## What changes

- Rules for the credentials of payment providers (and acquirers, 12.0-15.0), the terminals of a point of sale and
  Gelato, which prints and charges for the products of an order.
- A restore puts back in `payment_provider` what was recorded in `payment_acquirer`, which 16.0 renames.
- The read-only role does not read the recorded values.

## Impact

- `odoo_dwg/neutralise.py`, `intake.py`; `tools/verify_neutralisation.py` and `verify_neutralise_sources.py`.
- A copy already neutralised is reported as able to act until it is neutralised again.
- The migration driver and the opening script carry the rules inside: they have to be generated again.
