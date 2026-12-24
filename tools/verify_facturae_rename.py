#!/usr/bin/env python3
"""Run the rename of Facturae's administrative centres (``odoo_dwg/facturae.py``) on PostgreSQL.

The table names are 17.0's and 18.0's, as their own Odoo creates them. What it cannot show is that the
18.0 step then ends: only a real chain does.

    python tools/verify_facturae_rename.py

Host-only: needs PostgreSQL's server binaries, no network, nothing outside its temp directory.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import facturae  # noqa: E402

FIXTURE = f"""
    CREATE TABLE res_partner (id serial PRIMARY KEY);
    CREATE TABLE {facturae.OLD_TABLE} (id serial PRIMARY KEY, code varchar);
    CREATE TABLE {facturae.OLD_TABLE}_res_partner_rel (
      res_partner_id integer NOT NULL REFERENCES res_partner ON DELETE CASCADE,
      {facturae.OLD_TABLE}_id integer NOT NULL REFERENCES {facturae.OLD_TABLE} ON DELETE CASCADE,
      PRIMARY KEY (res_partner_id, {facturae.OLD_TABLE}_id));
    CREATE TABLE ir_model (id serial PRIMARY KEY, model varchar);
    CREATE TABLE ir_model_fields (id serial PRIMARY KEY, model varchar, name varchar, relation varchar);
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module varchar, name varchar, model varchar,
      res_id integer);
    INSERT INTO res_partner DEFAULT VALUES;
    INSERT INTO {facturae.OLD_TABLE} (code) VALUES ('01'), ('02');
    INSERT INTO {facturae.OLD_TABLE}_res_partner_rel VALUES (1, 2);
    INSERT INTO ir_model (model) VALUES ('{facturae.OLD_MODEL}'), ('res.partner');
    INSERT INTO ir_model_fields (model, name, relation) VALUES
      ('{facturae.OLD_MODEL}', 'code', NULL),
      ('res.partner', 'l10n_es_edi_facturae_ac_role_type_ids', '{facturae.OLD_MODEL}');
    INSERT INTO ir_model_data (module, name, model, res_id) VALUES
      ('l10n_es_edi_facturae_adm_centers', 'ac_role_type_02', '{facturae.OLD_MODEL}', 2);
"""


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

    with tempfile.TemporaryDirectory(prefix="odwg-facturae-") as tmp:
        cluster = Cluster(Path(tmp), bindir)
        cluster.start()
        try:
            cluster.sql("CREATE DATABASE probe")
            for what, script in (("the fixture", FIXTURE), ("the rename", facturae.rename_sql())):
                ran = cluster.sql(script, "probe")
                check(f"{what} runs", ran.returncode == 0, ran.stderr.strip())
            check("a partner keeps its role in the new relation",
                  cluster.value(f"SELECT t.code FROM {facturae.NEW_TABLE}_res_partner_rel r "
                                f"JOIN {facturae.NEW_TABLE} t ON t.id = r.{facturae.NEW_TABLE}_id",
                                "probe") == "02")
            check("the new table numbers its rows on",
                  cluster.value(f"INSERT INTO {facturae.NEW_TABLE} (code) VALUES ('03') RETURNING id",
                                "probe").split()[0] == "3")
            left = " UNION ALL ".join(
                f"SELECT count(*) AS n FROM {table} WHERE {column} = '{facturae.OLD_MODEL}'"
                for table, column in (("ir_model", "model"), ("ir_model_fields", "model"),
                                      ("ir_model_fields", "relation"), ("ir_model_data", "model")))
            check("nothing names the old model",
                  cluster.value(f"SELECT sum(n) FROM ({left}) x", "probe") == "0")
            check("the role's XML ID is of the new model, for OpenUpgrade to move",
                  cluster.value("SELECT model FROM ir_model_data", "probe") == facturae.NEW_MODEL)
        finally:
            cluster.stop()

    if failures:
        print("\n".join(["", *failures]), file=sys.stderr)
        return 1
    print("The administrative centres take 18.0's names.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
