#!/usr/bin/env python3
"""Run the sharing of the companies' contacts (``odoo_dwg/companycontacts.py``) on PostgreSQL.

What it cannot show is that the 15.0 step then ends: only a real chain does.

    python tools/verify_company_contacts.py

Host-only: needs PostgreSQL's server binaries, no network, nothing outside its temp directory.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import companycontacts  # noqa: E402

# Company 2 was created by a user of company 1, and so were its contact (2) and its warehouse's address (3).
FIXTURE = """
    CREATE TABLE res_company (id integer PRIMARY KEY, name varchar, partner_id integer);
    CREATE TABLE res_partner (id integer PRIMARY KEY, name varchar, company_id integer);
    CREATE TABLE stock_warehouse (id integer PRIMARY KEY, name varchar, company_id integer, partner_id integer);
    INSERT INTO res_company VALUES (1, 'First', 1), (2, 'Second', 2), (3, 'Third', 6);
    INSERT INTO res_partner VALUES (1, 'First', 1), (2, 'Second', 1), (3, E'Dock\tstreet', 1), (4, 'A customer', 1),
      (5, 'Shared', NULL), (6, 'Third', NULL), (7, 'Of the second', 2);
    INSERT INTO stock_warehouse VALUES (1, 'WH1', 1, 1), (2, 'WH2', 2, 2), (3, 'Docks', 2, 3), (4, 'WH3', 3, 5),
      (5, 'WH4', 2, 7), (6, 'No address', 2, NULL);
"""
LISTED = ["2\tSecond\tFirst\tcompany Second, warehouse WH2", "3\tDock street\tFirst\twarehouse Docks"]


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

    with tempfile.TemporaryDirectory(prefix="odwg-contacts-") as tmp:
        cluster = Cluster(Path(tmp), bindir)
        cluster.start()
        try:
            cluster.sql("CREATE DATABASE probe")
            ran = cluster.sql(FIXTURE, "probe")
            check("the fixture runs", ran.returncode == 0, ran.stderr.strip())
            listed = cluster.value(companycontacts.share_sql(), "probe")
            check("each contact is listed once, with whose it was and what it is of",
                  [line for line in listed.splitlines() if "\t" in line] == LISTED, listed)
            owners = cluster.value(
                "SELECT string_agg(id || ':' || coalesce(company_id::text, '-'), ' ' ORDER BY id) FROM res_partner",
                "probe")
            check("only those two change", owners == "1:1 2:- 3:- 4:1 5:- 6:- 7:2", owners)
            again = cluster.value(companycontacts.share_sql(), "probe")
            check("a second run lists nothing", "\t" not in again, again)
        finally:
            cluster.stop()

    if failures:
        print("\n".join(["", *failures]), file=sys.stderr)
        return 1
    print("The companies' contacts are shared.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
