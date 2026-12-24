"""Closed periods, as the repairs that rewrite journal items respect them.

What the condition selects is checked on PostgreSQL by ``tools/verify_tax_grids.py``."""

from __future__ import annotations

from odoo_dwg import lockdates


def test_a_move_is_after_the_latest_lock_date_that_covers_it():
    condition = lockdates.after_lock("mv")
    assert condition.startswith("mv.date > coalesce(")
    assert "greatest(c.fiscalyear_lock_date, c.tax_lock_date, hard_lock_date, period_lock_date" in condition
    assert "c.id = mv.company_id" in condition and "j.id = mv.journal_id" in condition
    # No lock date: every period is open.
    assert condition.endswith("'-infinity'::date)")


def test_a_lock_date_some_version_lacks_is_never_read_as_a_company_column():
    condition = lockdates.after_lock()
    for column in ("period_lock_date", "sale_lock_date", "purchase_lock_date", "hard_lock_date"):
        assert f"NULL::date AS {column}" in condition and f"c.{column}" not in condition
