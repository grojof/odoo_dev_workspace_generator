"""Restoring a client's backup into a workspace. ``tools/verify_restore_copy.py`` runs the plan for real."""

import gzip
import json
import zipfile
from pathlib import Path

import pytest

from odoo_dwg import backup, planners
from odoo_dwg.intake import classify, parse_psql_errors
from odoo_dwg.models import WorkspaceConfig
from odoo_dwg.workflows import workspace

SQL = b"--\n-- PostgreSQL database dump\n--\nSELECT 1;\n-- PostgreSQL database dump complete\n"
FILE = "ab/" + "ab" * 20


def _cfg(tmp_path, *versions):
    cfg = WorkspaceConfig(name="acme", versions=list(versions or ("18.0",)))
    cfg.base_dir = str(tmp_path)
    cfg.normalize_defaults()
    return cfg


def _zip(path, **entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name.replace("__", "/").replace("_dot_", "."), content)
    return path


def test_a_backup_is_known_by_its_content_not_its_name(tmp_path):
    for name, content, kind in (("a.zip", b"PGDMP\x01\x0f", backup.CUSTOM), ("b.dump", SQL, backup.SQL),
                                ("c.txt", gzip.compress(SQL), backup.GZIP)):
        (tmp_path / name).write_bytes(content)
        assert backup.read_backup(tmp_path / name) == backup.Backup(kind)
    (tmp_path / "photo.sql").write_bytes(b"\x89PNG")
    assert backup.read_backup(tmp_path / "photo.sql").problem


def test_the_version_is_the_series_also_with_enterprise(tmp_path):
    manifest = json.dumps({"version": "18.0+e", "major_version": "18.0"})
    path = _zip(tmp_path / "o.zip", **{"dump_dot_sql": SQL, "manifest_dot_json": manifest, f"filestore__{FILE}": b"x"})
    assert backup.read_backup(path) == backup.Backup(backup.ZIP, "18.0", True)
    assert backup.read_backup(_zip(tmp_path / "x.zip", readme="x")).problem


def test_a_dump_without_its_last_line_was_cut(tmp_path):
    whole, cut = tmp_path / "whole.sql", tmp_path / "cut.sql"
    whole.write_bytes(SQL)
    cut.write_bytes(SQL[:-20])
    with (tmp_path / "out").open("wb") as out:
        assert backup.stream_sql(whole, out)
        assert not backup.stream_sql(cut, out)


def test_odoo_sees_the_copy_only_in_the_last_step(tmp_path):
    commands = [c.command for c in planners.plan_restore_copy(
        _cfg(tmp_path), "18.0", Path("/x/a b.zip"), backup.ZIP, "acme-18", Path("/x/a b.zip"), tmp_path / "fs")]
    assert 'CREATE DATABASE "acme-18"' in commands[0] and "IS_TEMPLATE true" in commands[0]
    shown = [i for i, c in enumerate(commands) if "IS_TEMPLATE false" in c]
    # The second is the removal of a restore that did not finish.
    assert shown == [1, len(commands) - 1] and "dropdb" in commands[1]
    assert "can still act on the outside" in commands[-1]
    assert commands[-1].index("can still act") < commands[-1].index("IS_TEMPLATE false")
    assert "restrict $KEY" in commands[1] and "'/x/a b.zip'" in commands[1]


def test_the_dumps_own_restrict_is_expected_and_another_command_is_not():
    text = ("psql:<stdin>:5: error: backslash commands are restricted; only \\unrestrict is allowed\n"
            'psql:<stdin>:9: ERROR:  unrecognized configuration parameter "transaction_timeout"\n'
            'psql:<stdin>:30: ERROR:  relation "x" already exists\n')
    errors, refused = parse_psql_errors(text)
    assert refused == 0 and [known is not None for _, known in classify(errors)] == [True, False]
    assert parse_psql_errors(text + text)[1] == 1


@pytest.fixture
def answers(monkeypatch, tmp_path):
    asked = {}
    monkeypatch.setattr(workspace, "ask_text", lambda prompt, *a, **k: next(
        (v for k, v in asked.items() if k in prompt), a[0] if a else ""))
    monkeypatch.setattr(workspace, "psql_scalar", lambda *a: "0")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    return asked


def _planned(monkeypatch):
    seen = []
    monkeypatch.setattr(workspace.planners, "plan_restore_copy", lambda *a: seen.append(a) or [])
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda commands: False)
    return seen


def test_a_backup_of_another_version_is_refused_before_restoring(tmp_path, answers, monkeypatch, capsys):
    manifest = json.dumps({"major_version": "17.0"})
    answers["Backup"] = str(_zip(tmp_path / "o.zip", **{"dump_dot_sql": SQL, "manifest_dot_json": manifest}))
    seen = _planned(monkeypatch)
    workspace._restore_copy(_cfg(tmp_path))
    assert not seen and "Odoo 17.0" in capsys.readouterr().out


def test_the_filestore_goes_where_the_instance_looks_for_it(tmp_path, answers, monkeypatch):
    cfg = _cfg(tmp_path, "17.0", "18.0")
    manifest = json.dumps({"major_version": "18.0"})
    path = _zip(tmp_path / "o.zip", **{"dump_dot_sql": SQL, "manifest_dot_json": manifest, f"filestore__{FILE}": b"x"})
    answers["Backup"] = str(path)
    seen = _planned(monkeypatch)
    workspace._restore_copy(cfg)
    assert seen[0][1] == "18.0" and seen[0][4:] == (
        "acme_18", path, tmp_path / "share" / "Odoo" / "filestore" / "acme_18")
    cfg.config_file("18.0").parent.mkdir(parents=True)
    cfg.config_file("18.0").write_text("[options]\ndata_dir = /srv/odoo data\n")
    assert workspace._filestore(cfg, "18.0", "x") == Path("/srv/odoo data/filestore/x")


def test_a_database_or_a_filestore_that_exists_is_not_replaced(tmp_path, answers, monkeypatch, capsys):
    path = tmp_path / "a.sql"
    path.write_bytes(SQL)
    answers["Backup"] = str(path)
    seen = _planned(monkeypatch)
    (tmp_path / "share" / "Odoo" / "filestore" / "acme_18").mkdir(parents=True)
    workspace._restore_copy(_cfg(tmp_path))
    assert not seen and "not replaced" in capsys.readouterr().out
    monkeypatch.setattr(workspace, "psql_scalar", lambda *a: None)  # PostgreSQL does not answer
    workspace._restore_copy(_cfg(tmp_path))
    assert not seen


def test_installed_modules_without_code_are_named(tmp_path):
    from odoo_dwg.preflight import without_code
    (tmp_path / "sale").mkdir()
    (tmp_path / "sale" / "__manifest__.py").write_text("{'name': 'Sale'}")
    assert without_code(["account_accountant", "sale"], [tmp_path]) == ["account_accountant"]
