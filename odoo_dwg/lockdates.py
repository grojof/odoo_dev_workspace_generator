"""Closed periods, as the repairs that rewrite journal items respect them.

A company closes a period with its lock dates. OpenUpgrade's maintainers advise against changing closed
fiscal years (OCA/OpenUpgrade#3054), and OCA's ``account_chart_update`` retags taxes, never past journal
items. The repairs that rewrite journal items therefore leave every move dated on or before the latest
lock date that covers it:

- ``fiscalyear_lock_date`` (no one posts on or before it), ``tax_lock_date`` (its taxes are declared) and,
  from 18.0, ``hard_lock_date``: every move;
- ``period_lock_date``, up to 17.0: every move. It stops everyone but the advisers, and it is the one a
  client moves at each filing: 12.0 has no tax lock date;
- ``sale_lock_date`` and ``purchase_lock_date``, from 18.0, where OpenUpgrade copies ``period_lock_date``
  to both: the moves of sales and of purchase journals. Any other move is closed by the earlier of the two,
  when both are set.

With none set, no period is closed.

Pure: SQL fragments; the migration driver runs them.
"""

from __future__ import annotations

#: The lock dates only some versions have. The condition reads them unqualified, one query inside
#: these names: where ``res_company`` lacks the column, the name is this one, which is null.
_VERSION_COLUMNS = ("period_lock_date", "sale_lock_date", "purchase_lock_date", "hard_lock_date")


def after_lock(move: str = "m") -> str:
    """A condition true when the move aliased ``move`` is dated after the lock dates that cover it."""
    absent = ", ".join(f"NULL::date AS {column}" for column in _VERSION_COLUMNS)
    return (f"{move}.date > coalesce((SELECT (SELECT greatest(c.fiscalyear_lock_date, c.tax_lock_date, "
            "hard_lock_date, period_lock_date, CASE j.type WHEN 'sale' THEN sale_lock_date "
            "WHEN 'purchase' THEN purchase_lock_date ELSE CASE WHEN sale_lock_date IS NOT NULL "
            "AND purchase_lock_date IS NOT NULL THEN least(sale_lock_date, purchase_lock_date) END END) "
            f"FROM res_company c LEFT JOIN account_journal j ON j.id = {move}.journal_id "
            f"WHERE c.id = {move}.company_id) FROM (SELECT {absent}) absent), '-infinity'::date)")
