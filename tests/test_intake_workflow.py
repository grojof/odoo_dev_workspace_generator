"""The intake steps from the menu, with PostgreSQL and git stood in for."""

from __future__ import annotations

import json
import zipfile

import pytest

from odoo_dwg import findings as fl
from odoo_dwg import intake as it
from odoo_dwg import planners
from odoo_dwg.models import MigrationEnv
from odoo_dwg.workflows import common
from odoo_dwg.workflows import intake as wi

COMMIT = "c" * 40


@pytest.fixture
def env(tmp_path, monkeypatch) -> MigrationEnv:
    monkeypatch.setattr(MigrationEnv, "base_dir", str(tmp_path))
    env = MigrationEnv(source="12.0", target="18.0")
    env.intake = it.IntakeRecord("ACME_original", archive_root="client-src/acme")
    return env


@pytest.fixture
def written(monkeypatch) -> list:
    """What the recording plan would write, applied for real so the test can read it."""
    plans: list = []

    def apply(commands, *read):
        plans.append(commands)
        return False
    monkeypatch.setattr(wi, "apply_if_confirmed", apply)
    return plans


def _answers(monkeypatch, *values: str) -> None:
    queue = list(values)
    monkeypatch.setattr(wi, "ask_text", lambda *a, **k: queue.pop(0))


def _files(plan) -> dict[str, str]:
    """``{path: content}`` of every ``write_text_file_command`` in a plan."""
    out = {}
    for command in plan:
        header, _, rest = command.command.partition("\n")
        if "<<'" not in header:
            continue
        end = header.rsplit("<<'", 1)[1].rstrip("'")
        lines = rest.split("\n")
        target = command.command.rsplit("mv -f ", 1)[1].split(" ", 1)[1].strip().strip("'")
        out[target] = "\n".join(lines[: lines.index(end)]) + "\n"
    return out


def _archive(root) -> None:
    for d, module, manifest in [("core/odoo/addons", "base", "__manifest__.py"),
                                ("core/addons", "sale", "__manifest__.py"),
                                ("custom", "acme_sale", "__manifest__.py"),
                                ("oca", "partner_registry", "__openerp__.py")]:
        (root / d / module).mkdir(parents=True)
        (root / d / module / manifest).write_text("{}\n")


def test_classifying_the_archive_records_the_clients_dirs_and_what_is_off(env, monkeypatch,
                                                                          written, tmp_path):
    root = env.root / "client-src" / "acme"
    _archive(root)
    conf = tmp_path / "odoo.conf"
    conf.write_text("[options]\naddons_path = /srv/src/core/odoo/addons,/srv/src/custom,"
                    "/srv/src/oca,\n  /srv/src/acme_l10n.es,/srv/src/core/addons\n")
    _answers(monkeypatch, str(conf), "ACME")
    monkeypatch.setattr(wi, "psql_rows", lambda *a, **k: [["base"], ["acme_sale"],
                                                           ["partner_registry"], ["lost"], ["web_responsive"]])
    monkeypatch.setattr(wi, "repo_state", lambda path: {
        "remote": "https://github.com/acme/custom.git", "dirty": "acme_sale/models.py"}
        if str(path).endswith("custom") else {"dirty": "x.py"} if str(path).endswith("acme_l10n.es") else {})
    (root / "acme_l10n.es" / "acme_x").mkdir(parents=True)
    (root / "acme_l10n.es" / "acme_x" / "__manifest__.py").write_text("{}")
    # OCA's, in the client's own repository.
    (root / "custom" / "web_responsive").mkdir()
    (root / "custom" / "web_responsive" / "__manifest__.py").write_text("{'website': 'https://github.com/OCA/web'}")
    wi.classify_archive(env)
    files = _files(written[0])
    record = it.parse_intake(files[str(env.intake_file)])
    assert record.addons_dirs == ("custom", "oca", "acme_l10n.es") and record.core_dir == "core"
    ledger = fl.parse_ledger(files[str(env.findings_ledger)])
    ids = {f.id for f in ledger.findings}
    assert {"intake-archive", "intake-installed-without-code", "intake-uncommitted-custom",
            "intake-uncommitted-acme-l10n-es"} <= ids
    missing = next(f for f in ledger.findings if f.id == "intake-installed-without-code")
    assert missing.evidence == {"modules": ["lost"]}  # the legacy manifest was found
    assert all(f.audience == "internal" for f in ledger.findings)
    installed = files[str(env.findings_data_dir / "intake-installed.tsv")]
    assert "partner_registry\toca" in installed
    copied = next(f for f in ledger.findings if f.id == "intake-oca-copied")
    assert copied.evidence == {"modules": {"web_responsive": "web"}}
    env.findings_data_dir.mkdir(parents=True)
    (env.findings_data_dir / "intake-installed.tsv").write_text(installed)
    (env.findings_data_dir / "intake-repos.tsv").write_text(files[str(env.findings_data_dir / "intake-repos.tsv")])
    origins = wi._installed_origins(env, record)
    assert origins["web_responsive"] == ("oca", "web") and origins["acme_sale"][0] == "custom"


def test_identifying_an_ocb_core_records_its_commit(env, monkeypatch, written):
    env.intake = it.IntakeRecord("ACME_original", archive_root="client-src/acme", core_dir="core")
    for flavour in ("odoo", "ocb"):
        (env.history_dir / f"{flavour}-12.0").mkdir(parents=True)
    client = {"addons/web/a.py": "2" * 40, "addons/web/x.xml_backup": "9" * 40, "odoo/models.py": "3" * 40}
    monkeypatch.setattr(wi, "tree_blobs", lambda root: client)
    official, ocb = "a" * 40, COMMIT

    def git(repo, *args):
        line = {"odoo-12.0": official, "ocb-12.0": ocb}[repo.name]
        if args[0] == "log":
            return f"{line} 2021-11-03\n"
        if args[:2] == ("ls-tree", "-r"):  # OCB has the client's version, official does not
            blob = "2" * 40 if repo.name == "ocb-12.0" else "1" * 40
            return (f"100644 blob {blob}\taddons/web/a.py\n"
                    f"100644 blob {'3' * 40}\todoo/models.py\n")
        return ""
    monkeypatch.setattr(wi, "git_output", git)
    monkeypatch.setattr(wi, "git_raw_log", lambda repo, paths: "")
    _answers(monkeypatch, "ACME")
    wi.identify_core(env)
    files = _files(written[-1])
    record = it.parse_intake(files[str(env.intake_file)])
    assert record.core == it.Core("ocb", COMMIT)
    core = next(f for f in fl.parse_ledger(files[str(env.findings_ledger)]).findings
                if f.id == "intake-core")
    assert core.severity == "info" and core.evidence["client_only"] == ["addons/web/x.xml_backup"]


def _package(env, monkeypatch, extra: dict[str, str]):
    """A core installed from the package of commit ``e…``, and the history it is looked up in."""
    release = "version_info = (12, 0, 0)\n"
    env.intake = it.IntakeRecord("ACME_original", archive_root="client-src/acme", core_dir="core")
    core = env.root / "client-src/acme/core/odoo"
    core.mkdir(parents=True)
    (core / "release.py").write_text(
        f"{release}\nversion += '-20261224'\n\nrepos_heads = {{'odoo': '{'e' * 40}'}}\n", encoding="utf-8")
    for flavour in ("odoo", "ocb"):
        (env.history_dir / f"{flavour}-12.0").mkdir(parents=True)
    client = {"odoo/release.py": "stamped", "odoo/models.py": "3" * 40, "odoo/addons/base/b.py": "4" * 40,
              "odoo/addons/web/a.py": "2" * 40, **extra}
    monkeypatch.setattr(wi, "tree_blobs", lambda root: dict(client))
    asked = []

    def git(repo, *args):
        if args[0] == "log":
            return "".join(f"{c * 40} 2026-12-2{i}\n" for i, c in enumerate("fed")) \
                if repo.name == "odoo-12.0" else ""
        asked.append(args[2])
        return "".join(f"100644 blob {blob}\t{path}\n" for path, blob in (
            ("addons/web/a.py", "2" * 40), ("odoo/addons/base/b.py", "4" * 40),
            ("odoo/models.py", "3" * 40), ("odoo/release.py", it.git_blob_id(release.encode()))))
    monkeypatch.setattr(wi, "git_output", git)
    monkeypatch.setattr(wi, "git_raw_log", lambda repo, paths: "")
    _answers(monkeypatch, "ACME")
    return asked


def _core_finding(env, written):
    files = _files(written[-1])
    record = it.parse_intake(files[str(env.intake_file)])
    return record.core, next(f for f in fl.parse_ledger(files[str(env.findings_ledger)]).findings
                             if f.id == "intake-core")


def test_a_package_is_the_commit_it_says_and_its_themes_are_named(env, monkeypatch, written):
    asked = _package(env, monkeypatch, {"odoo/addons/theme_x/t.py": "9" * 40})
    env.findings_data_dir.mkdir(parents=True)
    (env.findings_data_dir / "intake-installed.tsv").write_text(
        "module\tloads_from\ntheme_x\tcore/odoo/addons\nweb\tcore/odoo/addons\n", encoding="utf-8")
    wi.identify_core(env)
    core, finding = _core_finding(env, written)
    assert core == it.Core("odoo", "e" * 40) and "d" * 40 not in asked  # nothing searched
    assert finding.evidence["differing"] == [] and finding.evidence["client_only"] == ["addons/theme_x/"]
    assert finding.evidence["package"]["date"] == "2026-12-24"
    # Installed, and not in the repository the source will be built from.
    assert finding.severity == "medium" and finding.evidence["installed_not_in_repository"] == ["theme_x"]


def test_a_change_in_odoo_s_own_code_is_a_local_patch(env, monkeypatch, written):
    _package(env, monkeypatch, {"odoo/models.py": "f" * 40})
    wi.identify_core(env)
    core, finding = _core_finding(env, written)
    assert core is None and finding.severity == "high" and finding.evidence["patched"] == ["odoo/models.py"]


def test_a_finding_already_recorded_is_not_recorded_twice(env, monkeypatch, written, capsys):
    ledger = fl.new_ledger("ACME", "ACME", "12.0", "18.0", "ACME_original")
    finding = wi._finding("intake-restore", "info", "x", "s", {"a": 1}, "q", "a")
    ledger = fl.add_findings(ledger, fl.parse_findings(json.dumps([finding])))
    env.findings_dir.mkdir(parents=True)
    env.findings_ledger.write_text(fl.dump_ledger(ledger))
    wi._record(env, env.intake, [finding], {})
    assert "already in the ledger" in capsys.readouterr().out
    written_ledger = fl.parse_ledger(_files(written[0])[str(env.findings_ledger)])
    assert [f.id for f in written_ledger.findings] == ["intake-restore"]


def test_an_unreadable_intake_is_refused(env):
    env.root.mkdir(parents=True)
    env.intake_file.write_text('{"schema": 1, "reference_database": "x;y"}')
    with pytest.raises(it.IntakeError):
        wi.load_intake(env)


def test_the_exact_commit_between_two_samples_is_found(env, monkeypatch, written):
    """The branch's commits are dense early and sparse late: the true commit sits
    between the best sample and its neighbour, not within days of it."""
    env.intake = it.IntakeRecord("ACME_original", archive_root="client-src/acme", core_dir="core")
    for flavour in ("odoo", "ocb"):
        (env.history_dir / f"{flavour}-12.0").mkdir(parents=True)
    commits = [f"{i:040x}" for i in range(1000)]          # newest first
    exact = commits[5]
    client = {"addons/web/a.py": "e" * 40}
    monkeypatch.setattr(wi, "tree_blobs", lambda root: client)

    def git(repo, *args):
        if args[0] == "log":
            if repo.name != "ocb-12.0":
                return ""
            # Years between the head and the rest; the exact commit is near the head.
            return "".join(f"{c} {'2024-01-01' if i < 3 else '2021-11-03'}\n"
                           for i, c in enumerate(commits))
        if args[:2] == ("ls-tree", "-r"):
            blob = "e" * 40 if args[2] == exact else f"{commits.index(args[2]) % 9}" * 40
            return f"100644 blob {blob}\taddons/web/a.py\n"
        return ""
    monkeypatch.setattr(wi, "git_output", git)
    monkeypatch.setattr(wi, "git_raw_log", lambda repo, paths: "")
    _answers(monkeypatch, "ACME")
    wi.identify_core(env)
    record = it.parse_intake(_files(written[-1])[str(env.intake_file)])
    assert record.core == it.Core("ocb", exact)


# --- spec 3b: survey, availability, scan -----------------------------------------------

from odoo_dwg import egress  # noqa: E402
from odoo_dwg import neutralise as nz  # noqa: E402


def _data(env: MigrationEnv, name: str, rows: list[list[str]]) -> None:
    env.findings_data_dir.mkdir(parents=True, exist_ok=True)
    (env.findings_data_dir / name).write_text("\n".join("\t".join(r) for r in rows) + "\n")


def _ledger_of(plans) -> fl.Ledger:
    return fl.parse_ledger(next(v for k, v in _files(plans[-1]).items()
                                if k.endswith("findings.json")))


def test_the_reader_role_of_an_existing_role_hides_the_views_that_read_a_secret(env, monkeypatch, capsys):
    plans: list = []
    monkeypatch.setattr(wi, "apply_if_confirmed", lambda commands, *read: plans.append(commands) or True)
    monkeypatch.setattr(wi, "psql_scalar", lambda *a, **k: "1")
    rows = {it.READER_COLUMNS_SQL: [["res_users", "id"], ["res_users", "password"], ["v_user", "note"]],
            it.READER_VIEWS_SQL: [["v_user", "res_users", "password"]]}
    monkeypatch.setattr(wi, "psql_rows", lambda sql, *a, **k: rows[sql])
    _answers(monkeypatch, "acme_reader", "ACME")
    wi.create_reader(env)
    grants, *more = plans[0]
    assert not more and "CREATE ROLE" not in grants.command  # it exists: only its grants change
    assert 'REVOKE SELECT ON public."v_user" FROM "acme_reader";' in grants.command
    assert "v_user" in capsys.readouterr().out
    hidden = next(v for k, v in _files(plans[-1]).items() if k.endswith("intake-hidden-columns.tsv"))
    assert hidden.splitlines() == ["table\tcolumn", "res_users\tpassword", "v_user\t*"]


def test_the_survey_ranks_what_is_armed_by_the_catalogue(env, monkeypatch, written):
    monkeypatch.setattr(wi, "armed_state", lambda *a: [nz.Armed("sii-oca", 1, "ACME"),
                                                       nz.Armed("crons", 4, "Mail queue")])
    monkeypatch.setattr(wi, "mail_state", lambda *a: egress.MailState())
    monkeypatch.setattr(wi, "psql_scalar", lambda *a, **k: "t")
    rows = {"crons": [["Mail queue", "1 hours", "2026-09-21 11:00", "3"]], "queue": [],
            "mail": [["exception", "15", "2022-01-01", "2026-09-01"]]}
    monkeypatch.setattr(wi, "psql_rows", lambda sql, *a, **k: next(
        v for key, v in rows.items() if it.SURVEY_SQL[key] == sql))
    _answers(monkeypatch, "ACME")
    wi.survey_outbound(env)
    found = {f.id: f for f in _ledger_of(written).findings}
    assert found["intake-armed-sii-oca"].severity == "critical"
    assert found["intake-armed-crons"].severity == "high"
    assert found["intake-crons-overdue"].evidence == {"crons": 1}
    assert found["intake-mail-failed"].evidence["count"] == 15


def test_availability_fetches_all_of_oca_only_for_the_steps_with_gaps(env, monkeypatch, written,
                                                                      tmp_path):
    monkeypatch.setattr(MigrationEnv, "chain", lambda self: ["13.0", "14.0"])
    _data(env, "intake-installed.tsv", [["module", "loads_from"], ["web_kept", "web"],
                                        ["gone", "web"], ["acme_x", "custom"]])
    _data(env, "intake-repos.tsv", [["dir", "remote"], ["web", "https://github.com/OCA/web.git"],
                                    ["custom", "https://github.com/acme/x.git"]])
    trees = env.repos_dir / "oca-trees"
    for name in ("web-13.0", "web-14.0", "web-extra-14.0"):
        (trees / name).mkdir(parents=True)
    contents = {"web-13.0": {"web_kept", "gone"}, "web-14.0": {"web_kept"},
                "web-extra-14.0": {"gone"}}
    monkeypatch.setattr(wi, "tree_modules", lambda tree: contents.get(tree.name, set()))
    monkeypatch.setattr(wi, "scan_manifests", lambda *a, **k: [])
    listed = []
    monkeypatch.setattr(wi, "github_org_repos", lambda org: listed.append(org) or
                        ["web", "web-extra"])
    plans: list = []

    def apply(commands, *read):
        plans.append(commands)
        return True
    monkeypatch.setattr(wi, "apply_if_confirmed", apply)
    _answers(monkeypatch, "ACME")
    wi.check_availability(env)
    assert listed == ["OCA"]  # the client's web had a gap at 14.0: all of OCA was asked
    fetched = " ".join(c.command for p in plans[:-1] for c in p)
    assert "web-extra-13.0" not in fetched  # only the step with the gap is fetched
    ledger = _ledger_of(plans)
    ids = {f.id for f in ledger.findings}
    assert "intake-moved" in ids and "intake-gaps" not in ids  # 'gone' moved to web-extra
    table = _files(plans[-1])[str(env.findings_data_dir / "intake-availability.tsv")]
    assert "gone\toca\tweb\t\tweb\tweb-extra" in table and "acme_x\tcustom" in table


def test_the_scan_reports_hits_and_refuses_with_a_broken_scanner(env, monkeypatch, written,
                                                                 capsys):
    _data(env, "intake-installed.tsv", [["module", "loads_from"], ["acme_x", "custom"]])
    _data(env, "intake-repos.tsv", [["dir", "remote"], ["custom", "https://github.com/acme/x"]])
    base = env.root / "client-src" / "acme" / "custom" / "acme_x"
    (base / "models").mkdir(parents=True)
    (base / "tests").mkdir()
    (base / "models" / "sync.py").write_text("import requests\nrequests.post(url, json=d)\n")
    (base / "tests" / "test_sync.py").write_text("requests.post(fake)\n")
    _answers(monkeypatch, "ACME")
    wi.scan_custom(env)
    ledger = _ledger_of(written)
    hit = next(f for f in ledger.findings if f.id == "intake-network-acme-x")
    assert hit.evidence == {"hits": ["models/sync.py:2 requests"]}  # tests/ skipped
    monkeypatch.setattr(it, "NETWORK_PATTERNS", (("requests", r"nope", "requests.post(x)"),))
    before = len(written)
    wi.scan_custom(env)
    assert len(written) == before and "fails its own control" in capsys.readouterr().out


@pytest.mark.parametrize("present, severity", [(("ab/one", "cd/two"), "info"), (("ab/one",), "high"), ((), None)])
def test_a_filestore_is_compared_with_the_attachments(env, monkeypatch, capsys, present, severity):
    store = env.data_dir / "filestore" / "ACME_original"
    for name in present:
        (store / name).parent.mkdir(parents=True, exist_ok=True)
        (store / name).write_text("x")
    monkeypatch.setattr(wi, "psql_rows", lambda *a, **k: [["ab/one"], ["cd/two"]])
    found, tables = wi._filestore_findings(env, "ACME_original", store)
    if severity is None:
        assert not found and "another database's" in capsys.readouterr().out
        return
    assert [(f["id"], f["severity"]) for f in found] == [("intake-filestore", severity)]
    assert len(tables["intake-files-missing.tsv"]) == 1 + 2 - len(present)


def test_a_ledger_changed_while_the_plan_waited_is_not_written_over(env, monkeypatch, tmp_path):
    ledger = tmp_path / "findings.json"
    ledger.write_text("mine")
    applied = []

    def yes(*a):
        ledger.write_text("someone else's")
        return True
    monkeypatch.setattr(common, "ask_bool", yes)
    monkeypatch.setattr(common, "preview_commands", lambda commands: None)
    monkeypatch.setattr(common, "apply_commands", applied.append)
    with pytest.raises(RuntimeError, match="changed after it was read"):
        common.apply_if_confirmed(["x"], tmp_path, (ledger, "mine"))
    assert not applied
    monkeypatch.setattr(common, "ask_bool", lambda *a: True)
    assert common.apply_if_confirmed(["x"], tmp_path, (ledger, "someone else's")) and applied


def _odoo_zip(path, version="12.0"):
    name = "a" * 40
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("dump.sql", "--\n-- PostgreSQL database dump\n--\n")
        archive.writestr("manifest.json", json.dumps({"major_version": version}))
        archive.writestr(f"filestore/{name[:2]}/{name}", b"x")
    return path


def test_odoos_zip_becomes_a_reference_with_its_files_and_a_dump_for_the_driver(env, monkeypatch, tmp_path, capsys):
    plans = []
    stored = env.data_dir / "filestore" / "acme_original" / "aa" / ("a" * 40)

    def apply(commands, *read):
        plans.append(commands)
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_text("x")
        return True
    monkeypatch.setattr(wi, "apply_if_confirmed", apply)
    monkeypatch.setattr(wi, "_database_exists", lambda *a: False)
    monkeypatch.setattr(wi, "psql_scalar", lambda sql, *a: "13.0.1.3" if "latest_version" in sql else "310")
    monkeypatch.setattr(wi, "psql_rows", lambda *a, **k: [["aa/" + "a" * 40]])
    env.findings_data_dir.mkdir(parents=True)
    planners.intake_restore_stderr(env).write_text(
        "psql:<stdin>:9: ERROR:  relation \"x\" does not exist\n"
        "psql:<stdin>:1: error: backslash commands are restricted; only \\\\unrestrict is allowed\n" * 2)
    _answers(monkeypatch, str(_odoo_zip(tmp_path / "acme.v2.zip")), "acme_original", "ACME")
    wi.restore_dump(env)
    restore = " ".join(c.command for c in plans[0])
    assert "pg_restore" not in restore and "restrict" in restore
    assert f"files {tmp_path / 'acme.v2.zip'} {env.data_dir / 'filestore' / 'acme_original'}" in restore
    assert "pg_dump" in plans[0][-1].command and str(env.root / "acme_original.dump") in plans[0][-1].command
    ledger = fl.parse_ledger(_files(plans[1])[str(env.findings_ledger)])
    assert {f.id: f.severity for f in ledger.findings} == {
        "intake-restore": "info", "intake-restore-commands": "high", "intake-version": "high",
        "intake-restore-unknown-1": "high", "intake-restore-unknown-2": "high", "intake-filestore": "info"}
    assert "run_migration.sh" in capsys.readouterr().out


def test_a_zip_of_another_version_is_refused_before_anything_runs(env, monkeypatch, tmp_path, written, capsys):
    _answers(monkeypatch, str(_odoo_zip(tmp_path / "acme.zip", "17.0")))
    wi.restore_dump(env)
    assert not written and "17.0" in capsys.readouterr().out


@pytest.mark.parametrize("website, repo", [
    ("https://github.com/OCA/server-tools", "server-tools"), ("https://github.com/OCA/web/", "web"),
    ("https://github.com/acme/web", ""), ("https://www.acme.example", ""), (None, "")])
def test_oca_modules_name_their_repository(website, repo):
    assert it.manifest_oca_repo(repr({"name": "x", "website": website})) == repo
    assert it.manifest_oca_repo("{broken") == ""
