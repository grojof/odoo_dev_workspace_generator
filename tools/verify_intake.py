#!/usr/bin/env python3
"""Execute what taking in a client copy relies on, against throwaway instances.

The unit suite classifies invented text; this produces the real thing:

- a real ``pg_restore`` stderr, with one error of a known class (an aggregate on
  ``array_cat``) and one of no class, read and classified;
- the generated restore plan, run: the reference is created and restored, the
  errors kept in their file;
- the generated reader-role plan, run (with a ``sudo`` that stands in for the
  superuser): the password never in the command, written to ``.pgpass`` mode 600,
  the role able to log in with it, refused secrets and writes;
- a git history with a merge whose resolution is a version no other commit has:
  ``git_raw_log`` finds it, the core is identified, and the exact commit is the
  merge; ``git_blob_id`` agrees with ``git hash-object``;
- delivered repositories, read for their state: one whose configuration names a program at every
  point git would run one, and none runs; one ahead and behind, with Windows line endings, a moved
  submodule, a linked worktree and a shallow clone, whose state is git's own;
- the generated filestore plan, run on an archive with an extra top level.

    python tools/verify_intake.py

Needs PostgreSQL server binaries, ``git`` and ``tar``. No network, no root.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import backup, intake, planners, system  # noqa: E402
from odoo_dwg.models import MigrationEnv  # noqa: E402

SOURCE_DB = """
    CREATE FUNCTION public.array_cat(anyarray, anyarray) RETURNS anyarray
      LANGUAGE sql IMMUTABLE AS 'SELECT $1 || $2';
    CREATE AGGREGATE public.array_concat_agg(anyarray) (SFUNC = public.array_cat, STYPE = anyarray);
    CREATE TYPE public.mood AS ENUM ('ok', 'sad');
    CREATE TABLE public.feelings (id serial PRIMARY KEY, m public.mood);
    CREATE TABLE res_users (id serial PRIMARY KEY, login varchar, password varchar);
    CREATE TABLE ir_config_parameter (id serial PRIMARY KEY, key varchar, value text);
    CREATE TABLE res_partner (id serial PRIMARY KEY, name varchar);
    INSERT INTO res_users (login, password) VALUES ('admin', 'hash');
    INSERT INTO ir_config_parameter (key, value) VALUES ('database.secret', 's3cret');
    INSERT INTO res_partner (name) VALUES ('ACME');
"""

# The audit's fixture: a client module "acme" with a field on partners, a model of its own,
# a wizard opened twice, a dependent, and a document registered under "account".
AUDIT_DB = """
    CREATE TABLE ir_model (id serial, model varchar, transient boolean);
    CREATE TABLE ir_model_data (id serial, module varchar, name varchar, model varchar, res_id int);
    CREATE TABLE ir_model_fields (id serial, model varchar, name varchar, ttype varchar,
                                  store boolean, related varchar, relation_table varchar);
    CREATE TABLE ir_module_module (id serial, name varchar, state varchar);
    CREATE TABLE ir_module_module_dependency (id serial, module_id int, name varchar);
    CREATE TABLE ir_act_report_xml (id serial, report_name varchar, model varchar,
                                    binding_model_id int, print_report_name varchar);
    CREATE TABLE ir_attachment (id serial, name varchar, create_date timestamp);
    CREATE TABLE res_partner (id serial, acme_flag boolean, acme_note varchar,
                              write_date timestamp);
    CREATE TABLE acme_thing (id serial, name varchar, write_date timestamp);
    CREATE SEQUENCE acme_wizard_id_seq;
    SELECT nextval('acme_wizard_id_seq'); SELECT nextval('acme_wizard_id_seq');
    INSERT INTO ir_model (model, transient) VALUES ('acme.thing', false), ('acme.wizard', true);
    INSERT INTO ir_model_data (module, name, model, res_id) VALUES
        ('acme', 'model_acme_thing', 'ir.model', 1), ('acme', 'model_acme_wizard', 'ir.model', 2),
        ('acme', 'f1', 'ir.model.fields', 1), ('acme', 'f2', 'ir.model.fields', 2),
        ('account', 'report_acme_invoice', 'ir.actions.report', 1);
    INSERT INTO ir_model_fields (model, name, ttype, store) VALUES
        ('res.partner', 'acme_flag', 'boolean', true), ('res.partner', 'acme_note', 'char', true);
    INSERT INTO res_partner (acme_flag, acme_note, write_date) VALUES
        (true, 'x', '2026-02-01'), (false, '', '2026-02-01'), (true, NULL, '2023-05-01');
    INSERT INTO acme_thing (name, write_date) VALUES ('a', '2022-01-01');
    INSERT INTO ir_module_module (name, state) VALUES ('acme', 'installed'),
        ('acme_extra', 'installed');
    INSERT INTO ir_module_module_dependency (module_id, name) VALUES (2, 'acme');
    INSERT INTO ir_act_report_xml (report_name, model, binding_model_id, print_report_name)
        VALUES ('acme.invoice', 'account.invoice', 7, $$'ACME invoice - %s' % (object.name)$$);
    INSERT INTO ir_attachment (name, create_date) VALUES
        ('ACME invoice - INV1.pdf', '2026-03-01'), ('ACME invoice - INV0.pdf', '2021-01-01');
"""

# Bank statements for the duplicates step. Journal 1: statement 1 and 2 match their files
# and both hold 3 March with the same lines and the same end-of-day balance (157). Two equal
# fees in one day are two movements. Fee 1 is reconciled in both copies; the +50 only in
# statement 1. Statement 3 repeats 4 March but does not match its file, so it proves nothing.
# The lock date is 3 March: line 1 (10 from partner 7) matches partner 7's open 10 and is kept,
# line 3 (a fee) is left behind if the accountant chooses; 8 and 9 are after the lock.
BANK_DB = """
    CREATE TABLE res_company (id int, fiscalyear_lock_date date, period_lock_date date);
    CREATE TABLE account_journal (id int, code varchar);
    CREATE TABLE account_bank_statement (id int, journal_id int, company_id int,
                                         balance_start numeric, balance_end_real numeric);
    CREATE TABLE account_bank_statement_line (id int, statement_id int, journal_id int, date date,
        amount numeric, name varchar, ref varchar, note text, partner_name varchar, partner_id int);
    CREATE TABLE account_account (id int, internal_type varchar);
    CREATE TABLE account_move_line (id serial, statement_line_id int, partner_id int, account_id int,
        reconciled boolean DEFAULT true, amount_residual numeric DEFAULT 0);
    INSERT INTO account_account VALUES (1, 'receivable'), (2, 'liquidity');
    INSERT INTO res_company VALUES (1, '2025-03-03', NULL);
    INSERT INTO account_journal VALUES (1, 'BNK1');
    INSERT INTO account_bank_statement VALUES (1, 1, 1, 100, 157), (2, 1, 1, 110, 162),
                                              (3, 1, 1, 157, 999);
    INSERT INTO account_bank_statement_line VALUES
        (1, 1, 1, '2025-03-01', 10, E'transfer\twith a tab', NULL, E'two\nlines', 'ACME', 7),
        (2, 1, 1, '2025-03-03', -1.50, 'fee', NULL, NULL, NULL, NULL),
        (3, 1, 1, '2025-03-03', -1.50, 'fee', NULL, NULL, NULL, NULL),
        (4, 1, 1, '2025-03-03', 50, 'payment', 'R1', NULL, 'ACME', NULL),
        (5, 2, 1, '2025-03-03', -1.50, 'fee', NULL, NULL, NULL, NULL),
        (6, 2, 1, '2025-03-03', -1.50, 'fee', NULL, NULL, NULL, NULL),
        (7, 2, 1, '2025-03-03', 50, 'payment', 'R1', NULL, 'ACME', NULL),
        (8, 2, 1, '2025-03-04', 5, 'interest', NULL, NULL, NULL, NULL),
        (9, 3, 1, '2025-03-04', 5, 'interest', NULL, NULL, NULL, NULL);
    INSERT INTO account_move_line (statement_line_id) VALUES (2), (4), (5);
    INSERT INTO account_move_line (partner_id, account_id, reconciled, amount_residual)
        VALUES (7, 1, false, 10), (8, 1, false, 1.50);
"""

# Journals for the codes step: 1 and 2 share BANK1 (1 has more entries), 3 and 4 differ by a space.
JOURNAL_DB = """
    CREATE TABLE account_journal (id int, company_id int, code varchar, name varchar, type varchar,
                                  active boolean);
    CREATE TABLE account_move (id serial, journal_id int, date date);
    INSERT INTO account_journal VALUES (1, 1, 'BANK1', 'Bank A', 'bank', true),
        (2, 1, 'BANK1', 'Bank B', 'bank', true), (3, 1, 'CASH', 'Cash A', 'cash', true),
        (4, 1, 'CASH ', 'Cash B', 'cash', true), (5, 2, 'BANK1', 'Other company', 'bank', true);
    INSERT INTO account_move (journal_id, date) VALUES (1, '2025-01-01'), (1, '2025-01-02'),
        (2, '2025-01-03'), (3, '2025-01-04');
"""


def _bash(command: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", command], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def _check_client_repositories(root: Path, check) -> None:
    """``system.repo_state`` on repositories as a client may deliver them."""
    root.mkdir()
    who = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "x",
           "GIT_AUTHOR_EMAIL": "x@example.com", "GIT_COMMITTER_NAME": "x",
           "GIT_COMMITTER_EMAIL": "x@example.com"}

    def g(where: Path, *args: str, stdin: str = "") -> str:
        run = subprocess.run(["git", "-C", str(where), "-c", "protocol.file.allow=always", *args],
                             env=who, input=stdin, capture_output=True, text=True)
        if run.returncode != 0:
            raise SystemExit(f"git {' '.join(args)}: {run.stderr}")
        return run.stdout

    def commit(where: Path, name: str, text: str) -> None:
        (where / name).write_text(text)
        g(where, "add", "-A")
        g(where, "commit", "-q", "-m", name)

    for name in ("origin", "part"):
        g(root, "init", "-q", "-b", "12.0", name)
        commit(root / name, "a.txt", "one\n")

    # Ahead by two and behind by one, with a change, a new file and a submodule at another commit.
    work = root / "work"
    g(root, "clone", "-q", f"file://{root}/origin", "work")
    commit(root / "origin", "b.txt", "later\n")
    g(work, "fetch", "-q")
    g(work, "submodule", "--quiet", "add", f"file://{root}/part", "part")
    commit(work, "c.txt", "mine\n")
    commit(work, "windows.txt", "line\n")
    commit(work / "part", "p.txt", "moved\n")
    (work / "part" / "a.txt").write_text("changed inside the submodule\n")
    (work / "a.txt").write_text("changed\n")
    (work / "new.txt").write_text("new\n")
    # Checked out on Windows, then unpacked here: its line endings are no change for git.
    g(work, "config", "core.autocrlf", "true")
    (work / "windows.txt").unlink()
    g(work, "checkout", "--", "windows.txt")
    os.utime(work / "windows.txt", (0, 0))
    crlf = (work / "windows.txt").read_bytes() == b"line\r\n"
    own = g(work, "--no-optional-locks", "status", "--porcelain", "--ignore-submodules=dirty")
    g(work, "config", "remote.origin.url", "https://bot:s3cret@example.com/acme/work.git")
    index = (work / ".git" / "index").read_bytes()
    state = system.repo_state(work)
    expected = {"remote": "https://example.com/acme/work.git", "branch": "12.0",
                "head": g(work, "rev-parse", "HEAD").strip(),
                "last_commit": g(work, "log", "-1", "--format=%cs").strip(),
                "upstream": "origin/12.0", "ahead": "2", "behind": "1", "dirty": "a.txt;part;new.txt"}
    check("a delivered repository's state is git's own", crlf and state == expected
          and state["dirty"] == ";".join(line[3:] for line in own.splitlines()), state)
    check("reading it writes nothing in it", (work / ".git" / "index").read_bytes() == index)
    g(work, "worktree", "add", "-q", "-b", "side", str(root / "linked"))
    linked = system.repo_state(root / "linked")
    check("a linked worktree is read too", (linked.get("branch"), linked.get("head"), linked.get("dirty"))
          == ("side", expected["head"], ""), linked)
    module = system.repo_state(work / "part")
    check("and a submodule", (module.get("branch"), module.get("dirty")) == ("12.0", "a.txt"), module)
    g(root, "clone", "-q", "--depth", "1", f"file://{root}/origin", "shallow")
    shallow = system.repo_state(root / "shallow")
    check("and a shallow clone", (shallow.get("ahead"), shallow.get("behind"), shallow.get("dirty"))
          == ("0", "0", ""), shallow)

    # Every program git's configuration can name on the way to that state, in the repository, in a
    # file it includes and in its submodule; and a missing object, which git would ask the remote for.
    ran = root / "ran"
    ran.mkdir()

    def program(name: str) -> str:
        path = root / f"run-{name}"
        path.write_text(f"#!/bin/sh\n: > {ran}/{name}\nexit 1\n")
        path.chmod(0o755)
        return str(path)

    (work / ".gitattributes").write_text("*.txt filter=x\n")
    signed = g(work, "cat-file", "commit", "HEAD").replace(
        "\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n iQ==\n -----END PGP SIGNATURE-----\n\n", 1)
    g(work, "update-ref", "HEAD", g(work, "hash-object", "-t", "commit", "-w", "--stdin",
                                    stdin=signed).strip())
    hook = work / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    Path(program("hook")).rename(hook)
    (work / ".git" / "more").write_text(f'[filter "x"]\n\tsmudge = {program("smudge")}\n'
                                        f'\tclean = {program("clean")}\n')
    for key, value in (("core.fsmonitor", program("fsmonitor")), ("log.showSignature", "true"),
                       ("gpg.program", program("gpg")), ("include.path", "more")):
        g(work, "config", key, value)
    g(work / "part", "config", "core.fsmonitor", program("submodule"))
    partial = root / "partial"
    g(root, "clone", "-q", f"file://{root}/origin", "partial")
    missing = g(partial, "rev-parse", "HEAD^{tree}").strip()
    (partial / ".git" / "objects" / missing[:2] / missing[2:]).unlink(missing_ok=True)
    for pack in (partial / ".git" / "objects" / "pack").glob("*"):
        pack.unlink()
    for key, value in (("remote.origin.promisor", "true"), ("extensions.partialClone", "origin"),
                       ("remote.origin.url", "ssh://example.invalid/x"),
                       ("core.sshCommand", program("ssh"))):
        g(partial, "config", key, value)
    for repo in (work, partial):
        for args in (("log", "-1"), ("status",)):
            subprocess.run(["git", "-C", str(repo), *args], env=who, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=20)
    seen = sorted(p.name for p in ran.iterdir())
    check("git run in them as they are does run what they name",
          {"clean", "fsmonitor", "gpg", "ssh", "submodule"} <= set(seen), seen)
    for mark in ran.iterdir():
        mark.unlink()
    state = system.repo_state(work)
    system.repo_state(partial)
    system.repo_state(work / "part")
    check("reading their state runs nothing they name", not list(ran.iterdir()),
          sorted(p.name for p in ran.iterdir()))
    check("and the state is still right", (state["ahead"], state["behind"], state["dirty"])
          == ("2", "1", "a.txt;part;.gitattributes;new.txt"), state)


def main() -> int:
    bindir = _bindir()
    if bindir is None:
        print("No PostgreSQL server binaries found under /usr/lib/postgresql.")
        return 1
    failures: list[str] = []

    def check(label: str, condition: bool, detail: object = "") -> None:
        print(f"{'ok  ' if condition else 'FAIL'}  {label}")
        if not condition:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory(prefix="odwg-intake-") as tmp:
        root = Path(tmp)
        cluster = Cluster(root, bindir)
        cluster.start()
        pg = {"PATH": f"{bindir}:{os.environ['PATH']}", "PGHOST": str(cluster.sock),
              "PGPORT": str(cluster.port), "PGUSER": "postgres"}
        try:
            # --- a real pg_restore stderr -----------------------------------------------
            cluster.sql("CREATE DATABASE src")
            cluster.value(SOURCE_DB + " SELECT 1", "src")
            dump = root / "client.dump"
            _bash(f"pg_dump -Fc -f {dump} src", pg)
            listing = _bash(f"pg_restore -l {dump}", pg).stdout
            # What a PostgreSQL 14+ server cannot recreate, and what a lost type does.
            kept = "\n".join(line for line in listing.splitlines()
                             if " FUNCTION public array_cat" not in line
                             and " TYPE public mood" not in line)
            (root / "toc.list").write_text(kept)
            cluster.sql("CREATE DATABASE partial")
            restored = _bash(f"pg_restore --no-owner --no-acl -L {root / 'toc.list'} "
                             f"-d partial {dump}", pg)
            verdicts = intake.classify(intake.parse_restore_errors(restored.stderr))
            known = [v for v in verdicts if v[1] is not None]
            unknown = [v for v in verdicts if v[1] is None]
            # A lost type is not one error but a cascade: the table, its sequence, its
            # default, its data and its key each fail after it. None of them is known.
            check("a real pg_restore stderr: the aggregate is the known class, the type is not",
                  len(known) == 1 and known[0][1] is not None
                  and known[0][1].id == "array-cat-anyarray-aggregate"
                  and len(unknown) >= 1 and all("mood" in e.message or "feelings" in e.message
                                                for e, _ in unknown),
                  restored.stderr)

            # --- the restore plan, run ----------------------------------------------------
            MigrationEnv.base_dir = str(root / "envs")
            env = MigrationEnv(source="12.0", target="18.0", db_host=str(cluster.sock),
                               db_port=cluster.port, db_user="postgres")
            for command in planners.plan_intake_restore(env, dump, "ACME_original"):
                run = _bash(command.command, pg)
                check(f"restore plan: {command.description}", run.returncode == 0, run.stderr)
            check("the reference holds the client's rows",
                  cluster.value("SELECT count(*) FROM res_partner", "ACME_original") == "1")
            check("the restore's errors are kept for classification",
                  planners.intake_restore_stderr(env).exists())
            check("the tables and views restored are those of the dump's table of contents",
                  cluster.value(intake.RELATIONS_SQL, "ACME_original")
                  == str(intake.relations_in_toc(listing)) == "4", intake.relations_in_toc(listing))
            # Errors it ignores do not stop it: here, a table that is already there.
            create, restore = planners.plan_intake_restore(env, dump, "ACME_errors")[1:]
            _bash(create.command, pg)
            cluster.value("CREATE TABLE res_partner (id int); SELECT 1", "ACME_errors")
            run = _bash(restore.command, pg)
            check("a restore that ends with errors is kept, for each to be classified",
                  run.returncode == 0 and len(intake.parse_restore_errors(
                      planners.intake_restore_stderr(env).read_text())) >= 1, run.stderr)
            # One that does not end leaves the tables and no rows.
            cut = root / "cut.dump"
            cut.write_bytes(dump.read_bytes()[:-200])
            for command in planners.plan_intake_restore(env, cut, "ACME_cut")[1:]:
                run = _bash(command.command, pg)
            check("a restore cut short fails, and removes what it had created",
                  run.returncode != 0 and "ACME_cut is removed" in run.stderr
                  and cluster.sql("SELECT 1", "ACME_cut").returncode != 0, run.stderr)

            # --- Odoo's own zip: the same rows, its files, and a dump for the driver ---------
            packed = root / "client.zip"
            stored = "ab/" + "ab" * 20
            with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("dump.sql", _bash("pg_dump src", pg).stdout)
                archive.writestr("manifest.json", '{"major_version": "12.0"}')
                archive.writestr(f"filestore/{stored}", "attachment")
            copy = backup.read_backup(packed)
            for command in planners.plan_intake_restore(env, packed, "ACME_zip", copy.kind, copy.files):
                run = _bash(command.command, pg)
                check(f"zip plan: {command.description}", run.returncode == 0, run.stderr)
            check("the zip gives the same tables and rows, and its files",
                  cluster.value(intake.RELATIONS_SQL, "ACME_zip") == cluster.value(intake.RELATIONS_SQL, "src")
                  and cluster.value("SELECT count(*) FROM res_partner", "ACME_zip")
                  == cluster.value("SELECT count(*) FROM res_partner", "src")
                  and (env.data_dir / "filestore" / "ACME_zip" / stored).is_file())
            again = planners.driver_dump(env, "ACME_zip")
            check("and a dump in the format the driver takes, with the same tables",
                  intake.relations_in_toc(_bash(f"pg_restore -l {again}", pg).stdout) == intake.relations_in_toc(listing))

            # --- the scheduled jobs past their call ----------------------------------------
            # Odoo stores the call in UTC, whatever the server's zone: here, two hours ahead of it.
            cluster.value("""ALTER DATABASE src SET timezone = 'Etc/GMT-2'""", "postgres")
            cluster.value("""
                CREATE TABLE ir_cron (cron_name varchar, interval_number int, interval_type varchar,
                                      nextcall timestamp, active boolean);
                INSERT INTO ir_cron VALUES
                    ('three days late', 1, 'days', (now() AT TIME ZONE 'UTC') - interval '3 days 1 hour', true),
                    ('an hour late', 1, 'hours', (now() AT TIME ZONE 'UTC') - interval '1 hour', true),
                    ('in one hour', 1, 'hours', (now() AT TIME ZONE 'UTC') + interval '1 hour', true),
                    ('off', 1, 'days', (now() AT TIME ZONE 'UTC') - interval '9 days', false);
                SELECT 1""", "src")
            crons = system.psql_rows(intake.SURVEY_SQL["crons"], "src", str(cluster.sock), cluster.port, "postgres")
            check("only the jobs past their call are overdue, whatever the server's time zone",
                  crons is not None and len(crons) == 3 and
                  [(r[0], r[3]) for r in intake.overdue_crons(crons)] == [("three days late", "3"), ("an hour late", "0")],
                  crons)
            cluster.sql("DROP TABLE ir_cron", "src")

            # --- the reader role, run ----------------------------------------------------
            # Views read with their owner's rights: each of these hands over the password.
            cluster.value("""
                CREATE TABLE res_users_apikeys (id serial, name varchar, index varchar(8), key varchar);
                CREATE VIEW v_renamed AS SELECT id, password AS note FROM res_users;
                CREATE VIEW v_nested AS SELECT upper(note) AS n FROM v_renamed;
                CREATE VIEW v_row AS SELECT u.id, to_jsonb(u) AS all_of_it FROM res_users u;
                CREATE MATERIALIZED VIEW v_stored AS SELECT password AS note FROM res_users;
                CREATE VIEW v_logins AS SELECT id, login FROM res_users;
                SELECT 1""", "ACME_original")
            columns, sources = ([tuple(line.split("\t")) for line in
                                 cluster.value(sql, "ACME_original").splitlines()]
                                for sql in (intake.READER_COLUMNS_SQL, intake.READER_VIEWS_SQL))
            views = intake.exposing_views(columns, sources)
            check("every view that reads a secret is found, and no other",
                  views == ["v_nested", "v_renamed", "v_row", "v_stored"], views)
            grants = intake.reader_role_sql("acme_reader", "ACME_original", columns, views)
            home = root / "home"
            home.mkdir()
            fake = root / "fakebin"
            fake.mkdir()
            (fake / "sudo").write_text('#!/bin/bash\nshift 3\nexec "$@"\n')  # drops -n -u postgres
            (fake / "sudo").chmod(0o755)
            env_run = {**pg, "HOME": str(home), "PATH": f"{fake}:{pg['PATH']}"}
            plan = planners.plan_reader_role(env, "ACME_original", "acme_reader", grants, True)
            check("the role plan carries no password", not any(
                c for c in plan if any(len(w) == 48 for w in c.command.split())))
            for command in plan:
                run = _bash(command.command, env_run)
                check(f"role plan: {command.description}", run.returncode == 0, run.stderr)
            pgpass = home / ".pgpass"
            line = pgpass.read_text().strip() if pgpass.exists() else ""
            check("the password is in .pgpass, mode 600",
                  pgpass.exists() and oct(pgpass.stat().st_mode)[-3:] == "600"
                  and len(line.rsplit(":", 1)[-1]) == 48, line[:20])
            as_reader = {**pg, "HOME": str(home), "PGUSER": "acme_reader",
                         "PGHOST": str(cluster.sock), "PGPASSFILE": str(pgpass)}

            def reader(sql: str) -> subprocess.CompletedProcess[str]:
                return _bash(f"psql -X -w -At -d ACME_original -c \"{sql}\"", as_reader)

            check("the role logs in with the password it was given",
                  reader("SELECT count(*) FROM res_partner").stdout.strip() == "1",
                  reader("SELECT 1").stderr)
            check("it cannot read a password or a system parameter's value",
                  "permission denied" in reader("SELECT password FROM res_users").stderr
                  and "permission denied" in reader("SELECT value FROM ir_config_parameter").stderr)
            check("nor an API key, nor a password through a view", all(
                "permission denied" in reader(sql).stderr for sql in (
                    "SELECT key FROM res_users_apikeys", "SELECT index FROM res_users_apikeys",
                    *(f"SELECT * FROM {view}" for view in views))))
            check("a view that reads no secret is still readable",
                  reader("SELECT count(*) FROM v_logins").returncode == 0,
                  reader("SELECT count(*) FROM v_logins").stderr)
            check("in another database it reads nothing",
                  "permission denied" in cluster.sql(
                      "SET ROLE acme_reader; SELECT * FROM res_partner", "ACME_errors").stderr)
            check("it cannot write, even with read-only switched off",
                  "permission denied" in reader(
                      "SET default_transaction_read_only = off; BEGIN READ WRITE; "
                      "UPDATE res_partner SET name = 'x'; COMMIT").stderr)
            check("it reads where a sequence stands (a wizard's only trace)",
                  reader("SELECT is_called FROM res_partner_id_seq").stdout.strip() == "t",
                  reader("SELECT 1 FROM res_partner_id_seq").stderr)
            check("it cannot advance a sequence",
                  "permission denied" in reader("SELECT nextval('res_partner_id_seq')").stderr)
            again = planners.plan_reader_role(env, "ACME_original", "acme_reader", grants, True)
            _bash(again[0].command, env_run)  # a second creation fails: the role exists
            check("a second run leaves one .pgpass line for the role",
                  pgpass.read_text().count("acme_reader") == 1)

            # --- the uninstall comparison, on two real databases -----------------------------
            cluster.sql("CREATE DATABASE ub")
            cluster.value("""
                CREATE TABLE ir_model (id serial, model varchar, transient boolean);
                CREATE TABLE ir_model_data (id serial, module varchar, model varchar, res_id int);
                CREATE TABLE ir_model_fields (id serial, model varchar, name varchar,
                                              store boolean, related varchar);
                CREATE TABLE ir_module_module (id serial, name varchar, state varchar);
                CREATE TABLE ir_ui_view (id serial, name varchar);
                CREATE TABLE aeat_model_export_config (id serial, name varchar);
                CREATE TABLE invoice_merge (id serial);
                CREATE TABLE purchase_order (id serial, commercial_partner_id int, note_x int,
                                             flag boolean DEFAULT false);
                INSERT INTO ir_model (model, transient) VALUES ('invoice.merge', true);
                INSERT INTO ir_model_data (module, model, res_id) VALUES
                  ('mod_a', 'aeat.model.export.config', 1), ('mod_a', 'aeat.model.export.config', 2);
                INSERT INTO ir_model_fields (model, name, store, related) VALUES
                  ('purchase.order', 'commercial_partner_id', true, 'partner_id.commercial_partner_id');
                INSERT INTO ir_module_module (name, state) VALUES ('base', 'installed'),
                  ('mod_a', 'installed'), ('mod_dep', 'installed'), ('mod_c', 'installed');
                INSERT INTO ir_ui_view (name) SELECT 'v' FROM generate_series(1, 5);
                INSERT INTO aeat_model_export_config (name) VALUES ('a'), ('b'), ('user');
                INSERT INTO invoice_merge DEFAULT VALUES;
                INSERT INTO purchase_order (commercial_partner_id, note_x) VALUES (1, 7), (2, NULL);
                SELECT 1""", "ub")
            cluster.sql("CREATE DATABASE ua TEMPLATE ub")
            cluster.value("""
                DELETE FROM aeat_model_export_config WHERE name IN ('a', 'b');
                DROP TABLE invoice_merge;
                DELETE FROM ir_ui_view WHERE id > 3;
                ALTER TABLE purchase_order DROP COLUMN commercial_partner_id, DROP COLUMN flag;
                UPDATE ir_module_module SET state = 'uninstalled' WHERE name IN ('mod_a', 'mod_dep');
                SELECT 1""", "ua")
            cluster.value("""
                CREATE TABLE ir_module_module_dependency (id serial, module_id int, name varchar);
                INSERT INTO ir_module_module_dependency (module_id, name)
                  SELECT id, 'mod_a' FROM ir_module_module WHERE name = 'mod_dep';
                INSERT INTO ir_module_module (name, state) VALUES ('mod_dep2', 'installed'),
                  ('mod_gone', 'uninstalled');
                INSERT INTO ir_module_module_dependency (module_id, name)
                  SELECT id, 'mod_dep' FROM ir_module_module WHERE name IN ('mod_dep2', 'mod_gone');
                SELECT 1""", "ub")
            deps = system.psql_rows(intake.dependents_sql(["mod_a"]), "ub", str(cluster.sock),
                                    cluster.port, "postgres")
            check("the dependents are found before any uninstall, transitively, installed only",
                  deps == [["mod_dep"], ["mod_dep2"]], deps)
            cluster.value("DELETE FROM ir_module_module WHERE name = 'mod_dep2'; SELECT 1", "ub")
            # A manifest's author spread over lines split a module's row in two, and
            # the driver checked the second line as a module: the query flattens it.
            cluster.value("ALTER TABLE ir_module_module ADD COLUMN author varchar; "
                          "UPDATE ir_module_module SET author = E'Someone,\\n    Odoo Community "
                          "Association (OCA)' WHERE name = 'mod_c'; SELECT 1", "ub")
            from odoo_dwg import templates  # noqa: PLC0415
            driver = templates.render_run_migration_sh(env)
            line = next(x for x in driver.splitlines() if "step_modules=$(psql" in x)
            query = line.split("step_modules=", 1)[1].split(" || die", 1)[0]
            listed = _bash(f'DB=ub; v={query}; printf "%s\\n" "$v"', pg).stdout.splitlines()
            check("the driver's module list has one row per module, whatever an author holds",
                  "mod_c\tSomeone,     Odoo Community Association (OCA)" in listed
                  and all("\t" in row for row in listed if row), listed)
            cluster.value("ALTER TABLE ir_module_module DROP COLUMN author; SELECT 1", "ub")
            from odoo_dwg.workflows import intake as wf_intake  # noqa: PLC0415
            compared = wf_intake._compare_uninstall(env, "ub", "ua", ["mod_a"])
            kinds = {(c.table, c.column): c.kind for c in (compared or ([], []))[0]}
            check("the comparison reads both databases and names every difference",
                  compared is not None and kinds == {
                      ("aeat_model_export_config", ""): "module data",
                      ("invoice_merge", ""): "wizard", ("ir_ui_view", ""): "metadata",
                      ("purchase_order", "commercial_partner_id"): "recomputed",
                      ("purchase_order", "flag"): "empty",  # a false is no value
                      ("ir_module_module", ""): "metadata",
                      ("ir_module_module_dependency", ""): "metadata"}, kinds)
            check("it names the dependent the uninstall took along",
                  compared is not None and compared[1] == ["mod_dep"], compared)
            cluster.value("ALTER TABLE purchase_order DROP COLUMN note_x; "
                          "DELETE FROM aeat_model_export_config; SELECT 1", "ua")
            compared = wf_intake._compare_uninstall(env, "ub", "ua", ["mod_a"])
            lost = {(c.table, c.column): c.before for c in (compared or ([], []))[0]
                    if c.kind == "data lost"}
            check("a dropped column with a value, and a row beyond what was owned, are data lost",
                  lost == {("purchase_order", "note_x"): 1, ("aeat_model_export_config", ""): 3},
                  lost)

            # --- the audit of the client's own modules, on a real database --------------------
            cluster.sql("CREATE DATABASE audit")
            cluster.value(AUDIT_DB + " SELECT 1", "audit")
            from odoo_dwg.workflows import intake as wf_audit  # noqa: PLC0415
            audited = wf_audit._audit_module_rows(env, "audit", ["acme"], "2025-01-01", None) or []
            got = {(r.kind, r.subject): (r.total, r.since, r.last) for r in audited}
            check("the audit counts values (not false, not ''), use since the date, and the last",
                  got.get(("field", "res.partner.acme_flag")) == ("2", "1", "2026-02-01")
                  and got.get(("field", "res.partner.acme_note")) == ("1", "1", "2026-02-01")
                  and got.get(("model", "acme.thing")) == ("1", "0", "2022-01-01"), got)
            check("a wizard's openings come from its sequence; a dependent and a document's "
                  "attachments are found",
                  got.get(("wizard", "acme.wizard"), ("",))[0] == "2"
                  and got.get(("dependent", "acme_extra")) == ("", "", "")
                  and got.get(("document", "acme.invoice")) == ("2", "1", ""), got)
            trap = next((r.note for r in audited if r.kind == "document"), "")
            check("a document registered under another module's namespace is flagged",
                  "registered as account.*" in trap, trap)

            # --- bank statement lines imported twice, on a real database ------------------------
            cluster.sql("CREATE DATABASE bank")
            cluster.value(BANK_DB + " SELECT 1", "bank")
            q = {"host": env.db_host, "port": env.db_port, "user": env.db_user}
            copies = intake.parse_bank_copies(
                system.psql_rows(intake.BANK_DUPLICATES_SQL, "bank", **q) or [])
            got = {(c.kind, c.line, c.kept) for c in copies}
            check("a bank day imported twice: each unreconciled copy is a duplicate of the kept one",
                  {("duplicate", 6, 3), ("duplicate", 7, 4)} <= got, got)
            check("two equal fees in one day stay two movements; a movement reconciled in both "
                  "copies is recorded apart",
                  ("reconciled twice", 5, 2) in got and not any(c.line in (2, 3) for c in copies),
                  got)
            check("a statement that does not match its file proves nothing",
                  not any(c.line in (8, 9) for c in copies) and len(copies) == 3, got)
            stats = system.psql_rows(intake.BANK_LINES_STATS_SQL, "bank", **q)
            check("statements matching their file, unreconciled lines, and those after the lock",
                  stats == [["3", "2", "9", "6", "2"]], stats)
            guarded = intake.bank_duplicates_sql(copies)
            first = cluster.sql(guarded, "bank")
            second = cluster.sql(guarded, "bank")
            left = cluster.value("SELECT string_agg(id::text, ',' ORDER BY id) "
                                 "FROM account_bank_statement_line", "bank")
            locked = intake.parse_locked_lines(
                system.psql_rows(intake.BANK_LOCKED_SQL, "bank", **q) or [],
                {c.line for c in copies if c.kind == "duplicate"})
            check("closed-period lines: a match with an open item is kept, text is on one line",
                  [(x.line, x.kept) for x in locked] == [(1, True), (3, False)]
                  and locked[0].label == "transfer with a tab" and locked[0].note == "two lines",
                  locked)
            check("the guarded SQL deletes the duplicates only, and a second run deletes nothing",
                  "DELETE 2" in first.stdout and "DELETE 0" in second.stdout
                  and left == "1,2,3,4,5,8,9", (first.stdout, second.stdout, left))
            behind = cluster.sql(intake.locked_lines_sql(locked), "bank")
            left = cluster.value("SELECT string_agg(id::text, ',' ORDER BY id) "
                                 "FROM account_bank_statement_line", "bank")
            check("the optional SQL leaves behind the unmatched closed-period line only",
                  "DELETE 1" in behind.stdout and left == "1,2,4,5,8,9", (behind.stdout, left))

            # --- journal codes the target refuses, on a real database -------------------------
            cluster.sql("CREATE DATABASE journals")
            cluster.value(JOURNAL_DB + " SELECT 1", "journals")
            plan, problems = intake.journal_code_plan(
                system.psql_rows(intake.JOURNAL_CODES_SQL, "journals", **q) or [])
            renamed = {j.id: j.proposed for j in plan if j.proposed}
            check("the journal with most entries keeps the code; the others get one",
                  not problems and set(renamed) == {2, 4}, (plan, problems))
            constraint = "ALTER TABLE account_journal ADD CONSTRAINT u UNIQUE (company_id, code)"
            refused = cluster.sql(constraint, "journals").returncode != 0
            first = cluster.sql(intake.journal_codes_sql(plan), "journals")
            second = cluster.sql(intake.journal_codes_sql(plan), "journals")
            check("the constraint is refused before the SQL and added after; a second run changes "
                  "nothing", refused and cluster.sql(constraint, "journals").returncode == 0
                  and first.stdout.count("UPDATE 1") == 2 and second.stdout.count("UPDATE 0") == 2,
                  (first.stdout, second.stdout))
            # The operator's scheme: the keeper and a journal outside any group renamed too.
            cluster.sql("CREATE DATABASE journals2")
            cluster.value(JOURNAL_DB + " SELECT 1", "journals2")
            plan, problems = intake.journal_code_plan(
                system.psql_rows(intake.JOURNAL_CODES_SQL, "journals2", **q) or [],
                {1: "DEMO1", 2: "DEMO2", 5: "OTH01"})
            applied = cluster.sql(intake.journal_codes_sql(plan), "journals2")
            codes = cluster.value("SELECT string_agg(id || '=' || code, ',' ORDER BY id) "
                                  "FROM account_journal", "journals2")
            check("the operator renames the keeper and a journal outside any group",
                  not problems and applied.returncode == 0
                  and codes.startswith("1=DEMO1,2=DEMO2,") and codes.endswith("5=OTH01")
                  and cluster.sql(constraint, "journals2").returncode == 0, (problems, codes))

            # --- the uninstall command, against a stub interpreter ---------------------------
            record = intake.IntakeRecord("ACME_original", "acme_reader", "client-src/acme",
                                         ("custom",), intake.Core("ocb", "a" * 40))
            with_intake = MigrationEnv(source="12.0", target="18.0", db_host=str(cluster.sock),
                                       db_port=cluster.port, db_user="postgres", intake=record)
            stub = with_intake.venv_dir("12.0") / "bin" / "python"
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > {root}/args\n'
                            f"cat > {root}/script.py\n")
            stub.chmod(0o755)
            plan = planners.plan_uninstall_rehearsal(with_intake, "ub", "ub_uninstall",
                                                     ["mod_a", "mod_c"])
            ran = _bash(plan[2].command)
            args = (root / "args").read_text().split("\n") if (root / "args").exists() else []
            script = (root / "script.py").read_text() if (root / "script.py").exists() else ""
            check("odoo-bin shell gets the throwaway database, no HTTP, no cron thread",
                  ran.returncode == 0 and "shell" in args and "ub_uninstall" in args
                  and "--no-http" in args and "--max-cron-threads=0" in args, (ran.stderr, args))
            check("the script reaches its stdin intact",
                  script == planners.uninstall_script(["mod_a", "mod_c"]), script)

            class _Mods(list):
                def mapped(self, _field):
                    return list(self)

                def button_immediate_uninstall(self):
                    calls.append(sorted(self))

            class _Cr:
                def __init__(self, left):
                    self.left = left

                def commit(self):
                    calls.append("commit")

                def execute(self, *_a):
                    pass

                def fetchall(self):
                    return [(n,) for n in self.left]

            def run_script(installed, left):
                shell_env = type("Env", (), {"cr": _Cr(left)})()
                shell_env.__class__.__getitem__ = lambda _s, _m: type(
                    "Model", (), {"search": staticmethod(lambda _d: _Mods(installed))})()
                try:
                    exec(script, {"env": shell_env})  # noqa: S102 — the script under test
                except SystemExit as stop:
                    return str(stop)
                return "ok"

            calls: list = []
            check("the script uninstalls, commits, and confirms",
                  run_script(["mod_a", "mod_c"], []) == "ok"
                  and calls == [["mod_a", "mod_c"], "commit"], calls)
            calls = []
            check("a module that is not installed stops it before any uninstall",
                  "not installed: mod_c" in run_script(["mod_a"], []) and calls == [], calls)
            check("a module still installed after is a failure",
                  "still installed: mod_c" in run_script(["mod_a", "mod_c"], ["mod_c"]))
        finally:
            cluster.stop()

        # --- a history with a merge ------------------------------------------------------
        repo = root / "odoo"
        git = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}

        def g(*args: str, when: str = "2021-01-01T00:00:00") -> None:
            run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                                 env={**os.environ, **git, "GIT_AUTHOR_DATE": when,
                                      "GIT_COMMITTER_DATE": when})
            if run.returncode != 0 and "CONFLICT" not in run.stdout:
                raise SystemExit(f"git {' '.join(args)}: {run.stderr}")

        def put(path: str, text: str) -> None:
            file = repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)

        repo.mkdir()
        g("init", "-q", "-b", "12.0")
        put("addons/web/a.py", "a1\n")
        put("odoo/addons/base/b.py", "b1\n")
        g("add", "-A")
        g("commit", "-q", "-m", "base", when="2021-01-01T00:00:00")
        g("checkout", "-q", "-b", "feature")
        put("odoo/addons/base/b.py", "b-feature\n")
        g("commit", "-q", "-am", "feature", when="2021-02-01T00:00:00")
        g("checkout", "-q", "12.0")
        put("odoo/addons/base/b.py", "b-main\n")
        g("commit", "-q", "-am", "main", when="2021-02-02T00:00:00")
        g("merge", "-q", "--no-ff", "feature", "-m", "merge", when="2021-03-01T00:00:00")
        put("odoo/addons/base/b.py", "b-resolved-by-the-merge\n")
        g("add", "-A")
        g("commit", "-q", "-m", "merge", when="2021-03-01T00:00:00")
        merge = (system.git_output(repo, "rev-parse", "HEAD") or "").strip()
        # The client runs the merge; the branch then moves on.
        client_dir = root / "client-core"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(client_dir), merge],
                       capture_output=True)
        (client_dir / "addons" / "web" / "views.xml_backup").write_text("stray\n")
        # The branch moves on, past both files, so both differ from its head.
        put("addons/web/a.py", "a2\n")
        put("odoo/addons/base/b.py", "b-later\n")
        g("commit", "-q", "-am", "later", when="2021-06-01T00:00:00")

        client = system.tree_blobs(client_dir)
        head = intake.parse_ls_tree(system.git_output(repo, "ls-tree", "-r", "HEAD") or "")
        hashed = (system.git_output(repo, "hash-object", str(client_dir / "addons/web/a.py"))
                  or "").strip()
        check("git_blob_id agrees with git hash-object", client["addons/web/a.py"] == hashed)
        differing = sorted(p for p, b in client.items() if p in head and head[p] != b)
        history = intake.parse_raw_log(system.git_raw_log(repo, differing) or "")
        without_merges = intake.parse_raw_log(system.git_output(
            repo, "log", "--raw", "--no-abbrev", "--no-renames", "--format=@%H %cs", "HEAD",
            "--", *differing) or "")
        check("the version only a merge produced is found with merges, and not without",
              ("odoo/addons/base/b.py", client["odoo/addons/base/b.py"]) in history
              and ("odoo/addons/base/b.py", client["odoo/addons/base/b.py"])
              not in without_merges)
        commits = (system.git_output(repo, "rev-list", "--first-parent", "HEAD") or "").split()
        trees = [(c, intake.parse_ls_tree(system.git_output(repo, "ls-tree", "-r", c) or ""))
                 for c in intake.sample(commits, 150)]
        match = intake.best_commit(client, trees)
        # The client's stray backup file counts once, and nothing else differs.
        check("the closest commit is the merge the client runs",
              match is not None and match.commit == merge and match.differences == 1
              and match.client_only == ("addons/web/views.xml_backup",), match)
        tree = dict(trees)[merge]
        verdict = intake.core_identity(client, "odoo", merge, tree, {"odoo": history})
        check("the core is identified, the stray file set apart",
              verdict.flavour == "odoo" and verdict.patched == () and verdict.differing == ()
              and verdict.client_only == ("addons/web/views.xml_backup",), verdict)
        patched = {**client, "addons/web/a.py": intake.git_blob_id(b"a-patched-locally\n")}
        residual = ["addons/web/a.py"]
        local = intake.core_identity(patched, "odoo", merge, tree, {"odoo": intake.parse_raw_log(
            system.git_raw_log(repo, residual) or "")})
        check("a file no commit ever had is a local patch, by path",
              local.flavour == "patched" and local.patched == ("addons/web/a.py",), local)

        _check_client_repositories(root / "delivered", check)

        # --- modules along the chain, on real OCA-like repositories ----------------------
        org = root / "OCA"
        layout = {  # repo -> version -> modules
            "web": {"13.0": ["web_moved", "web_kept"], "14.0": ["web_kept"]},
            "web-extra": {"14.0": ["web_moved"]},
            "account-invoicing": {"12.0": ["never_ported"]},   # no 13.0 or 14.0 branch
        }
        for repo, versions in layout.items():
            work = root / "work" / repo
            work.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(work)], check=True)
            for version, modules in versions.items():
                subprocess.run(["git", "-C", str(work), "checkout", "-q", "--orphan", version],
                               check=True)
                subprocess.run(["git", "-C", str(work), "rm", "-rqf", "--ignore-unmatch", "."],
                               check=True, capture_output=True)
                for module in modules:
                    (work / module).mkdir(exist_ok=True)
                    (work / module / "__manifest__.py").write_text("{}\n")
                subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
                subprocess.run(["git", "-C", str(work), "commit", "-qm", version], check=True,
                               env={**os.environ, **git})
            subprocess.run(["git", "clone", "-q", "--bare", str(work), str(org / f"{repo}.git")],
                           check=True)
        want = {"web": ["13.0", "14.0"], "web-extra": ["13.0", "14.0"],
                "account-invoicing": ["13.0", "14.0"]}
        for command in planners.plan_oca_trees(env, want, base=f"file://{org}"):
            run = _bash(command.command)
            check(f"tree plan: {command.description}", run.returncode == 0, run.stderr)
        absent = planners.oca_tree_dir(env, "account-invoicing", "13.0")
        check("a branch that does not exist is remembered as absent, not cloned",
              Path(f"{absent}.absent").exists() and not absent.exists())
        found = {v: {} for v in ("13.0", "14.0")}
        for repo in layout:
            for version in found:
                tree = planners.oca_tree_dir(env, repo, version)
                if tree.is_dir():
                    for module in system.tree_modules(tree):
                        found[version].setdefault(module, repo)
        rows = {r.module: r for r in intake.availability(
            {"web_moved": ("oca", "web"), "never_ported": ("oca", "account-invoicing")},
            [], ["13.0", "14.0"], found)}
        check("a module that moved repository is found at every step, and marked moved",
              rows["web_moved"].where == ("web", "web-extra") and rows["web_moved"].moved)
        check("a module no repository ports is a gap at every step",
              rows["never_ported"].gaps == (0, 1))
        broken = planners.plan_oca_trees(env, {"web": ["15.0"]}, base="file:///nonexistent/OCA")
        failed = _bash(broken[0].command)
        check("an unreachable remote stops the step instead of being taken for an absent branch",
              failed.returncode != 0 and not Path(f"{planners.oca_tree_dir(env, 'web', '15.0')}"
                                                  ".absent").exists(), failed.returncode)

        # --- the filestore ---------------------------------------------------------------
        store = root / "fs-src" / "whatever" / "ACME"
        # As Odoo lays it out: the buckets, and checklist/ with as many buckets of
        # its own. Choosing by count once took checklist/ for the filestore.
        for bucket in ("0a", "ff"):
            (store / bucket).mkdir(parents=True)
            (store / bucket / f"{bucket}cafe").write_text("attachment\n")
            (store / "checklist" / bucket).mkdir(parents=True)
            (store / "checklist" / bucket / f"{bucket}cafe").write_text("")
        archive = root / "filestore.tar.gz"
        _bash(f"tar -czf {archive} -C {root / 'fs-src'} whatever")
        for command in planners.plan_unpack_filestore(env, archive, "ACME_original"):
            run = _bash(command.command)
            check(f"filestore plan: {command.description}", run.returncode == 0, run.stderr)
        target = env.data_dir / "filestore" / "ACME_original"
        check("the buckets land in data/filestore/<reference>, checklist inside, scaffolding gone",
              (target / "0a" / "0acafe").exists() and (target / "ff").is_dir()
              and (target / "checklist" / "0a").is_dir()
              and not any(p.name.startswith(".incoming") for p in target.parent.iterdir()))

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nTaking in a client copy does what it says, on real tools.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
