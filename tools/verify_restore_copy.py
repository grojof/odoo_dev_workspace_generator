#!/usr/bin/env python3
"""Restore a client's backup into a workspace, for real, in every format it can come in.

On a PostgreSQL cluster of its own, with an invented database: the plan of ``planners.plan_restore_copy`` runs as the
tool would run it. What is looked for:

- the copy is neutralised, whole and visible at the end, whatever its format;
- Odoo cannot see it before that, nor if a step fails;
- a cut backup leaves no database;
- a backup that carries a command for the shell does not run it, nor writes outside its filestore.

    python3 tools/verify_restore_copy.py
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from verify_mail_capture import Cluster, _bindir  # noqa: E402
from verify_neutralisation import SCHEMAS  # noqa: E402

from odoo_dwg import backup, neutralise, planners  # noqa: E402
from odoo_dwg.intake import classify, parse_psql_errors  # noqa: E402
from odoo_dwg.models import Command, WorkspaceConfig  # noqa: E402
from odoo_dwg.system import run  # noqa: E402

#: What Odoo asks PostgreSQL for the databases it lists (18.0 ``odoo/service/db.py`` ``list_dbs``).
SEEN = ("SELECT count(*) FROM pg_database WHERE datdba = (SELECT usesysid FROM pg_user WHERE usename = current_user) "
        "AND NOT datistemplate AND datallowconn AND datname = '{}'")

#: What the mail capture needs, with a server that would deliver.
MAIL = """
        CREATE TABLE ir_mail_server (id serial PRIMARY KEY, name varchar NOT NULL, smtp_host varchar,
          smtp_port integer, smtp_encryption varchar NOT NULL, smtp_authentication varchar NOT NULL,
          smtp_user varchar, smtp_pass varchar, from_filter varchar, sequence integer, active boolean);
        INSERT INTO ir_mail_server (name, smtp_host, smtp_port, smtp_encryption, smtp_authentication, active)
          VALUES ('Client SMTP', 'smtp.client.example', 587, 'starttls', 'login', true);
"""


def _apply(commands: list[Command]) -> tuple[bool, str]:
    for command in commands:
        result = run(command.command)
        if result.returncode != 0:
            return False, f"{command.description}\n{result.stdout}{result.stderr}"
    return True, ""


def main() -> int:
    bindir = _bindir()
    if bindir is None:
        print("PostgreSQL is not installed.")
        return 2
    failures: list[str] = []

    def check(label: str, ok: bool, detail: object = "") -> None:
        print(f"  {'ok  ' if ok else 'BAD '} {label}")
        if not ok:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory(prefix="odwg-copy-") as tmp:
        root = Path(tmp)
        cluster = Cluster(root, bindir)
        cluster.start()
        try:
            cfg = WorkspaceConfig(name="acme", versions=["18.0"], db_host=str(cluster.sock),
                                  db_port=cluster.port, db_user="postgres")
            cfg.base_dir = str(root / "ws")
            cfg.normalize_defaults()
            cluster.sql("CREATE DATABASE client")
            if (made := cluster.sql(SCHEMAS["18.0-era"] + MAIL, "client")).returncode != 0:
                raise SystemExit(f"fixture failed: {made.stderr.strip()}")
            pg = ["-h", str(cluster.sock), "-p", str(cluster.port), "-U", "postgres"]
            sql = subprocess.run([bindir / "pg_dump", *pg, "client"], capture_output=True, check=True).stdout
            custom = root / "client.dump"
            subprocess.run([bindir / "pg_dump", *pg, "-Fc", "-f", custom, "client"], check=True)

            image = b"an attached file"
            name = hashlib.sha1(image).hexdigest()
            stored = f"{name[:2]}/{name}"
            manifest = json.dumps({"odoo_dump": "1", "version": "18.0+e", "major_version": "18.0"})

            def zipped(path: Path, entries: dict[str, bytes | str]) -> Path:
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                    for entry, content in entries.items():
                        archive.writestr(entry, content)
                return path

            odoo = zipped(root / "odoo.zip", {"dump.sql": sql, "manifest.json": manifest, f"filestore/{stored}": image,
                                              f"filestore/checklist/{stored}": b"", "filestore/../../escaped": b"x"})
            hosted = zipped(root / "hosted.zip", {"b/dump.sql.gz": gzip.compress(sql),
                                                  f"b/home/odoo/data/filestore/client/{stored}": image})
            plain, packed = root / "client.sql", root / "client.sql.gz"
            plain.write_bytes(sql)
            packed.write_bytes(gzip.compress(sql))
            files = root / "filestore.tar.gz"
            with tarfile.open(files, "w:gz") as archive:
                for entry in (f"client/{stored}", "../../escaped"):
                    info = tarfile.TarInfo(entry)
                    info.size = len(image)
                    archive.addfile(info, io.BytesIO(image))

            def plan(path: Path, database: str, archive: Path | None = None) -> list[Command]:
                copy = backup.read_backup(path)
                return planners.plan_restore_copy(cfg, "18.0", path, copy.kind, database, archive or (
                    path if copy.files else None), root / "data" / "filestore" / database)

            def visible(database: str) -> bool:
                return cluster.value(SEEN.format(database), "postgres") == "1"

            def exists(database: str) -> bool:
                return cluster.value(f"SELECT count(*) FROM pg_database WHERE datname = '{database}'", "postgres") == "1"

            for label, path, kind, archive in (
                    ("pg_dump -Fc", custom, backup.CUSTOM, files), ("Odoo's zip", odoo, backup.ZIP, None),
                    ("a zip with other directories", hosted, backup.ZIP, None), ("plain SQL", plain, backup.SQL, None),
                    ("compressed SQL", packed, backup.GZIP, files)):
                database = f"acme-{kind}.{len(label)}"
                copy = backup.read_backup(path)
                check(f"{label}: known for what it is", copy.kind == kind and not copy.problem, copy)
                commands = plan(path, database, archive)
                ok, said = _apply(commands[:-1])
                check(f"{label}: restored and neutralised, and Odoo does not see it yet",
                      ok and exists(database) and not visible(database), said)
                ok, said = _apply(commands[-1:])
                check(f"{label}: Odoo sees it once nothing can act", ok and visible(database), said)
                check(f"{label}: the client's rows are there", cluster.value(
                    "SELECT count(*) FROM payment_provider", database) == "2"
                    and cluster.value("SELECT count(*) FROM ir_cron WHERE active", database) == "2")
                if archive or copy.files:
                    store = root / "data" / "filestore" / database
                    found = [str(p.relative_to(store)) for p in store.rglob("*") if p.is_file()]
                    check(f"{label}: its attached files, and nothing else", found == [stored]
                          and (store / stored).read_bytes() == image, found)
                errors, refused = parse_psql_errors(planners.restore_copy_stderr(cfg, database).read_text())
                check(f"{label}: no error to explain", not refused and all(k for _, k in classify(errors)), errors)
            check("the version comes from the manifest", backup.read_backup(odoo).version == "18.0")
            check("nothing is written outside the filestore", not list(root.rglob("escaped")))

            # Cut backups. A plain dump that was cut has no error of its own: only its last line is missing.
            half = zipped(root / "half.zip", {"dump.sql": sql[:len(sql) // 2], "manifest.json": manifest})
            short = root / "short.sql.gz"
            short.write_bytes(packed.read_bytes()[:-200])
            torn = root / "torn.dump"
            torn.write_bytes(custom.read_bytes()[:-2000])
            for path in (half, short, torn):
                ok, said = _apply(plan(path, "cut"))
                check(f"a cut backup ({path.name}) stops, and leaves no database", not ok and not exists("cut")
                      and "did not finish" in said, said)

            # A plain dump is a script for psql, whose \\! runs a command of the shell.
            mark = root / "ran"
            hostile = root / "hostile.sql"
            hostile.write_bytes(sql.replace(b"\nSET ", f"\n\\! touch {mark}\nSET ".encode(), 1))
            ok, said = _apply(plan(hostile, "hostile"))
            _errors, refused = parse_psql_errors(planners.restore_copy_stderr(cfg, "hostile").read_text())
            check("a command of the shell inside the backup does not run, and is told", ok and not mark.exists()
                  and refused == 1, (said, refused))

            # A setting the catalogue does not turn off: the last step finds it, and Odoo never sees the copy.
            commands = plan(custom, "armed")
            ok, said = _apply(commands[:-1])
            cluster.value("UPDATE ir_cron SET active = true; SELECT 1", "armed")
            passed, said = _apply(commands[-1:])
            check("a copy that can still act is not shown, and the reason is", ok and not passed
                  and not visible("armed") and "crons" in said, said)
            check("and it can be neutralised again and shown", _apply(commands[-3:])[0] and visible("armed"))

            taken = root / "data" / "filestore" / "taken"
            taken.mkdir(parents=True)
            (taken / "mine").write_text("x")
            ok, said = _apply(plan(odoo, "taken"))
            check("a filestore that exists is not replaced", not ok and (taken / "mine").exists()
                  and not visible("taken"), said)
            check("the record gives production back", cluster.sql(neutralise.restore_sql(), "armed").returncode == 0)
        finally:
            cluster.stop()

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nA client's copy is restored whole, and Odoo sees it only when nothing in it can act.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
