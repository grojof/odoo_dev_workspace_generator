"""The contacts of a second company that belong to the first, shared before the 15.0 step.

Up to 12.0 a new contact belonged to the company of whoever created it (``res.partner.company_id`` had that
default), and creating a company creates its contact: a second company's own contact belonged to the first
one. From 13.0 on the field has no default, and a company's contact belongs to none. Its warehouses' addresses
are the same case.

13.0 also made a warehouse check that its address is of its company, on every write. OpenUpgrade 15.0 writes on
every warehouse (``stock/15.0.1.1/post-migration.py``, ``_create_default_return_type_for_all_warehouses``), so
the step stopped with "Incompatible companies on records", on any database born in 12.0 or before with two
companies and Inventory.

Before that step those contacts are given to no company, as Odoo creates them now. A contact of no company is
seen from all of them.

Pure: this module holds SQL; the migration driver runs it with ``psql``.
"""

from __future__ import annotations

#: The step whose scripts write on every warehouse.
STEP = "15.0"


def applies(source_major: int, target_major: int) -> bool:
    return source_major < 15 <= target_major


def share_sql() -> str:
    """Share the contacts, and list each one: its id, its name, the company it belonged to, and what it
    is the contact of. For a database with Inventory. One transaction."""
    return """\
BEGIN;
CREATE TEMP TABLE odwg_contacts ON COMMIT DROP AS
  SELECT p.id, p.name, p.company_id, 'company ' || c.name AS contact_of
    FROM res_company c JOIN res_partner p ON p.id = c.partner_id
   WHERE p.company_id <> c.id
  UNION ALL
  SELECT p.id, p.name, p.company_id, 'warehouse ' || w.name
    FROM stock_warehouse w JOIN res_partner p ON p.id = w.partner_id
   WHERE p.company_id <> w.company_id;
UPDATE res_partner SET company_id = NULL WHERE id IN (SELECT id FROM odwg_contacts);
SELECT o.id, regexp_replace(o.name, '[\\t\\n\\r]+', ' ', 'g'), regexp_replace(c.name, '[\\t\\n\\r]+', ' ', 'g'),
       regexp_replace(string_agg(o.contact_of, ', ' ORDER BY o.contact_of), '[\\t\\n\\r]+', ' ', 'g')
  FROM odwg_contacts o JOIN res_company c ON c.id = o.company_id
 GROUP BY o.id, o.name, c.name ORDER BY o.id;
COMMIT;
"""
