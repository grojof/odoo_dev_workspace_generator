#!/usr/bin/env python3
"""Recompute journal items' tax grids on a throwaway PostgreSQL.

The unit suite checks how the script pairs a tax's lines with its template's; this runs its SQL,
on invoices that still carry the source chart's tag:

- a tax due on invoice, on an invoice and on a credit note;
- a tax due on payment: none on the invoice, its grids on the payment's cash-basis entry,
  whether that entry names its invoice or, as before 14.0, only the reconciliation;
- a group of taxes: its children's base grids; a tax whose amount bears another tax;
- a plain entry with taxes: left and counted;
- closed periods: sales and purchases locked apart (18.0), every move locked by the date for
  non-advisers (up to 17.0), and an entry closed when both sales and purchases are;
- the count of items changed, a second run that changes none, and the tags archived.

    python tools/verify_tax_grids.py

Needs PostgreSQL server binaries. No network, no root.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import taxgrids  # noqa: E402

COMPANY = {
    "17": "period_lock_date date",
    "18": "sale_lock_date date, purchase_lock_date date, hard_lock_date date",
}

SCHEMA = """
    CREATE TABLE res_company (id integer PRIMARY KEY, fiscalyear_lock_date date, tax_lock_date date, {});
    CREATE TABLE account_journal (id integer PRIMARY KEY, type varchar);
    CREATE TABLE account_move (id integer PRIMARY KEY, move_type varchar, journal_id integer, date date,
      company_id integer DEFAULT 1, tax_cash_basis_rec_id integer, tax_cash_basis_origin_move_id integer);
    CREATE TABLE account_partial_reconcile (id integer PRIMARY KEY, debit_move_id integer,
      credit_move_id integer);
    CREATE TABLE account_tax (id integer PRIMARY KEY, amount_type varchar, tax_exigibility varchar);
    CREATE TABLE account_tax_filiation_rel (parent_tax integer, child_tax integer);
    CREATE TABLE account_tax_repartition_line (id integer PRIMARY KEY, tax_id integer,
      document_type varchar, repartition_type varchar);
    CREATE TABLE account_account_tag (id integer PRIMARY KEY, name jsonb,
      applicability varchar DEFAULT 'taxes', active boolean DEFAULT true);
    CREATE TABLE account_account_tag_account_tax_repartition_line_rel (
      account_tax_repartition_line_id integer, account_account_tag_id integer);
    CREATE TABLE account_move_line (id integer PRIMARY KEY, move_id integer,
      tax_repartition_line_id integer);
    CREATE TABLE account_move_line_account_tax_rel (account_move_line_id integer, account_tax_id integer);
    CREATE TABLE account_account_tag_account_move_line_rel (account_move_line_id integer,
      account_account_tag_id integer, PRIMARY KEY (account_move_line_id, account_account_tag_id));
    CREATE TABLE account_report_expression (engine varchar, formula varchar);
    INSERT INTO res_company (id) VALUES (1);
    INSERT INTO account_journal VALUES (1, 'sale'), (2, 'purchase'), (3, 'general');
"""

# Tax 1 is due on invoice and 2 on payment; 3 is a group of 4 and 5, 5 due on payment; 6 bears 1.
# Each repartition line's tag has its id: <tax><1 invoice, 2 refund><1 base, 2 tax>. The group's own
# lines have tags no journal item may get.
FIXTURE = """
    INSERT INTO account_tax VALUES (1, 'percent', 'on_invoice'), (2, 'percent', 'on_payment'),
      (3, 'group', 'on_invoice'), (4, 'percent', NULL), (5, 'percent', 'on_payment'),
      (6, 'percent', 'on_invoice');
    INSERT INTO account_tax_filiation_rel VALUES (3, 4), (3, 5);
    INSERT INTO account_tax_repartition_line SELECT t * 100 + d * 10 + r, t,
        CASE d WHEN 1 THEN 'invoice' ELSE 'refund' END, CASE r WHEN 1 THEN 'base' ELSE 'tax' END
      FROM generate_series(1, 6) t, generate_series(1, 2) d, generate_series(1, 2) r;
    INSERT INTO account_account_tag SELECT id, jsonb_build_object('en_US', '+box' || id)
      FROM account_tax_repartition_line;
    INSERT INTO account_account_tag_account_tax_repartition_line_rel
      SELECT id, id FROM account_tax_repartition_line;
    -- 1: the source chart's. 2: a module's own, never used. 3: a product's.
    INSERT INTO account_account_tag (id, name, applicability) VALUES (1, '{"en_US": "old"}', 'taxes'),
      (2, '{"en_US": "unused"}', 'taxes'), (3, '{"en_US": "product"}', 'products');
    INSERT INTO account_move (id, move_type, journal_id, date) VALUES
      (10, 'out_invoice', 1, '2026-06-01'), (11, 'out_refund', 1, '2026-06-01'),
      (12, 'out_invoice', 1, '2026-06-01'), (13, 'out_refund', 1, '2026-06-01'),
      (14, 'in_invoice', 2, '2026-06-01'), (15, 'in_refund', 2, '2026-06-01'),
      (16, 'entry', 3, '2026-06-01'), (17, 'in_invoice', 2, '2026-06-01');
    INSERT INTO account_move_line VALUES (100, 10, NULL), (101, 10, 112), (102, 10, NULL),
      (110, 11, NULL), (111, 11, 122), (120, 12, NULL), (121, 12, 212), (130, 13, NULL), (131, 13, 222),
      (140, 14, NULL), (141, 14, 412), (142, 14, 512), (150, 15, NULL), (160, 16, NULL), (161, 16, 112),
      (170, 17, NULL), (171, 17, 612);
    INSERT INTO account_move_line_account_tax_rel VALUES (100, 1), (110, 1), (120, 2), (130, 2),
      (140, 3), (150, 3), (160, 1), (170, 6), (170, 1), (171, 1);
    -- The payments of 12, by its invoice, and of 13, only by the reconciliation.
    INSERT INTO account_partial_reconcile VALUES (1, 121, 999), (2, 999, 131), (3, 998, 999);
    INSERT INTO account_move VALUES (20, 'entry', 3, '2026-06-20', 1, 1, 12),
      (21, 'entry', 3, '2026-06-20', 1, 2, NULL), (22, 'entry', 3, '2026-06-20', 1, 3, NULL),
      (30, 'entry', 3, '2026-06-20', 1, NULL, NULL);
    INSERT INTO account_move_line VALUES (200, 20, NULL), (201, 20, 212), (202, 20, NULL),
      (210, 21, NULL), (211, 21, 222), (220, 22, 212), (998, 30, NULL), (999, 30, NULL);
    INSERT INTO account_move_line_account_tax_rel VALUES (200, 2), (210, 2);
    INSERT INTO account_account_tag_account_move_line_rel SELECT id, 1 FROM account_move_line l
      WHERE tax_repartition_line_id IS NOT NULL OR EXISTS (SELECT 1 FROM account_move_line_account_tax_rel
        WHERE account_move_line_id = l.id);
    INSERT INTO account_account_tag_account_move_line_rel VALUES (100, 3);
    INSERT INTO account_report_expression VALUES ('tax_tags', 'box111'), ('tax_tags', 'box999');
"""

RECOMPUTED = {
    10: "100:3 100:111 101:112", 11: "110:121 111:122",
    12: "", 13: "", 20: "200:211 201:212", 21: "210:221 211:222",
    14: "140:411 141:412", 15: "150:421",
    16: "160:1 161:1", 22: "220:1",
    17: "170:111 170:611 171:111 171:612",
}
TAGS = ("SELECT coalesce(string_agg(r.account_move_line_id || ':' || r.account_account_tag_id, ' ' ORDER BY "
        "r.account_move_line_id, r.account_account_tag_id), '') FROM account_account_tag_account_move_line_rel r "
        "JOIN account_move_line l ON l.id = r.account_move_line_id WHERE l.move_id = {}")
OLD = {10: "100:1 100:3 101:1", 12: "120:1 121:1", 14: "140:1 141:1 142:1", 20: "200:1 201:1"}


def main() -> int:
    bindir = _bindir()
    if bindir is None:
        print("No PostgreSQL server binaries found under /usr/lib/postgresql.")
        return 1
    failures: list[str] = []

    def check(label: str, condition: bool, detail: str = "") -> None:
        print(f"{'ok  ' if condition else 'FAIL'}  {label}")
        if not condition:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory(prefix="odwg-grids-") as tmp:
        cluster = Cluster(Path(tmp), bindir)
        cluster.start()

        def recompute(db: str, names: str = taxgrids.SIGNED_NAMES) -> list[str]:
            """The statements as the script runs them, in one session: changed, entries, closed, and
            the tags archived."""
            counts = "".join(
                f"SELECT 'n:' || ({sql.strip()});"
                for sql in (taxgrids.CHANGED_SQL, taxgrids.ENTRIES_SQL, taxgrids.CLOSED_SQL))
            done = cluster.sql(taxgrids.MOVES_SQL + taxgrids.RECOMPUTE_SQL + counts
                               + taxgrids.ARCHIVE_SQL % names, db)
            if done.returncode != 0:
                raise SystemExit(f"the statements failed: {done.stderr.strip()}")
            rows = done.stdout.splitlines()
            return [r[2:] for r in rows if r.startswith("n:")] + sorted(
                r.split("\t")[1] for r in rows if "\t" in r)

        def case(db: str, series: str, locks: str = "") -> list[str]:
            parts = [(f"CREATE DATABASE {db}", "postgres")]
            parts += [(part, db) for part in (SCHEMA.format(COMPANY[series]), FIXTURE, locks) if part]
            for part, where in parts:
                if (done := cluster.sql(part, where)).returncode != 0:
                    raise SystemExit(f"fixture failed: {done.stderr.strip()}")
            return recompute(db)

        def kept(db: str, moves: set[int]) -> str:
            """The moves of OLD whose items do not have the tags expected of them."""
            found = {m: cluster.value(TAGS.format(m), db) for m in OLD}
            wrong = {m: tags for m, tags in found.items()
                     if tags != (OLD[m] if m in moves else RECOMPUTED[m])}
            return str(wrong) if wrong else ""

        try:
            for series in COMPANY:
                changed, entries, closed, *archived = case(f"open{series}", series)
                found = {m: cluster.value(TAGS.format(m), f"open{series}") for m in RECOMPUTED}
                wrong = {m: tags for m, tags in found.items() if tags != RECOMPUTED[m]}
                check(f"{series}.0: every item has the grids Odoo sets", not wrong, str(wrong))
                check(f"{series}.0: the items changed, and the plain entries left, are counted",
                      (changed, entries, closed) == ("18", "3", "0"), f"{changed} {entries} {closed}")
                check(f"{series}.0: a tag still in use, and one never used, are not archived",
                      archived == [], str(archived))
                changed, *_ = recompute(f"open{series}")
                check(f"{series}.0: a second run changes nothing", changed == "0", changed)

            _, _, closed, *_ = case("sales", "18", "UPDATE res_company SET sale_lock_date = '2026-06-30'")
            wrong = kept("sales", {10, 12})
            check("18.0: with only sales locked, purchases and payments are recomputed",
                  closed == "8" and not wrong, f"{closed} {wrong}")
            case("sales_purchases", "18", "UPDATE res_company SET sale_lock_date = '2026-06-30', "
                               "purchase_lock_date = '2026-06-10'")
            wrong = kept("sales_purchases", {10, 12, 14})
            check("18.0: an entry is closed by the earlier of the two locks", not wrong, wrong)
            case("hard", "18", "UPDATE res_company SET hard_lock_date = '2026-06-30'")
            wrong = kept("hard", {10, 12, 14, 20})
            check("18.0: the hard lock closes every move", not wrong, wrong)
            case("period", "17", "UPDATE res_company SET period_lock_date = '2026-06-10'")
            wrong = kept("period", {10, 12, 14})
            check("17.0: the lock for non-advisers closes every move up to it", not wrong, wrong)

            # The last items with the source chart's tag go, and a report's own tag is left unused.
            case("archive", "18", "DELETE FROM account_move_line_account_tax_rel WHERE account_move_line_id = 160;"
                 "UPDATE account_move_line SET tax_repartition_line_id = NULL WHERE move_id IN (16, 22);"
                 "DELETE FROM account_account_tag_account_move_line_rel WHERE account_move_line_id IN (160, 161, 220);"
                 "INSERT INTO account_account_tag (id, name) VALUES (4, '{\"en_US\": \"-box999\"}');"
                 "INSERT INTO account_account_tag_account_move_line_rel VALUES (100, 4)")
            state = "SELECT string_agg(id::text, ' ' ORDER BY id) FROM account_account_tag WHERE NOT active"
            check("a tag nothing uses any more is archived, and a report's is not",
                  cluster.value(state, "archive") == "1", cluster.value(state, "archive"))
            # The same tag as 19.0 names it, from a formula that subtracts.
            done = cluster.sql("UPDATE account_account_tag SET name = '{\"en_US\": \"box999\"}' WHERE id = 4;"
                               "UPDATE account_report_expression SET formula = '-box999' WHERE formula = 'box999';"
                               "INSERT INTO account_account_tag_account_move_line_rel VALUES (100, 4)", "archive")
            if done.returncode != 0:
                raise SystemExit(f"fixture failed: {done.stderr.strip()}")
            recompute("archive", taxgrids.UNSIGNED_NAMES)
            check("19.0: a report's tag has no sign, and is not archived either",
                  cluster.value(state, "archive") == "1", cluster.value(state, "archive"))
        finally:
            cluster.stop()

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nJournal items get the tax grids Odoo sets, in open periods only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
