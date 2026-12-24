# Company contacts before 15.0

## Why

Rehearsing a whole chain from Odoo 12.0's own demo data, the 15.0 step stopped:

    odoo.exceptions.UserError: Incompatible companies on records:
    - 'My Company, Chicago' belongs to company 'My Company, Chicago' and 'Address' (partner_id: 'My Company,
      Chicago') belongs to another company.

- Up to 12.0, `res.partner.company_id` has a default, the user's company, and `res.company.create` creates the
  company's contact. So the contact of a second company belongs to the first. From 13.0 on there is no default.
- From 13.0 on, `stock.warehouse` checks its address against its company on every write (`_check_company_auto`).
- OpenUpgrade 15.0 writes on every warehouse (`_create_default_return_type_for_all_warehouses`).

It takes any database born in 12.0 or before with two companies and Inventory, and OpenUpgrade has no script for it.

## What changes

- Before the 15.0 step, the contacts of a company, and the addresses of its warehouses, that belong to another
  company are given to none, and listed.

## Alternatives

- To give each contact to its own company: Odoo creates them without one, and the other companies would stop seeing
  a contact they may trade with.
- At the 13.0 step: a client may arrive from 13.0 or 14.0 with such a contact, and nothing before 15.0 needs it.

## Impact

- New `odoo_dwg/companycontacts.py`; `odoo_dwg/templates.py`.
- A chain that stopped there goes on from its 14.0 checkpoint after generating the environment again.
