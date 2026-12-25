"""Taking things out of a workspace. ``tools/verify_delete_workspace.py`` does it with git and PostgreSQL."""

import json
from pathlib import Path

import pytest

from odoo_dwg import planners
from odoo_dwg.models import WorkspaceConfig
from odoo_dwg.workflows import workspace


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(WorkspaceConfig, "base_dir", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    cfg = WorkspaceConfig(name="acme", versions=["18.0"], oca_repos=["web", "server-tools"])
    cfg.normalize_defaults()
    cfg.root.mkdir()
    return cfg


@pytest.fixture
def applied(monkeypatch):
    commands = []
    monkeypatch.setattr(workspace, "apply_commands", commands.extend)
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda plan: commands.extend(plan) or True)
    return commands


def _databases(monkeypatch, *rows, base="18.0.1.3", neutralised="t"):
    monkeypatch.setattr(workspace, "psql_rows", lambda *a: [list(row) for row in rows])
    monkeypatch.setattr(workspace, "psql_scalar", lambda sql, *a: neutralised if "odwg" in sql else base)
    monkeypatch.setattr(workspace, "choose", lambda label, options, **k: options[0])


def test_a_database_goes_with_its_files_after_its_name_is_typed(cfg, applied, monkeypatch, capsys):
    _databases(monkeypatch, ("acme_18", "40 MB", "f", "0"))
    store = workspace._filestore(cfg, "18.0", "acme_18")
    store.mkdir(parents=True)
    asked = []
    # Every command is on screen before the question.
    monkeypatch.setattr(workspace, "confirm_with_phrase",
                        lambda label, phrase: asked.append(phrase) or "dropdb" not in capsys.readouterr().out)
    workspace._delete_database(cfg)
    assert asked == ["acme_18"] and not applied
    monkeypatch.setattr(workspace, "confirm_with_phrase", lambda *a: True)
    workspace._delete_database(cfg)
    assert "dropdb" in applied[0].command and "--force" not in applied[0].command
    assert applied[1].command == f"rm -rf {store}"


@pytest.mark.parametrize("row,base,said", [
    (("acme_18", "40 MB", "f", "2"), "18.0.1.3", "in use by 2"),
    (("payroll", "40 MB", "f", "0"), None, "not a database of Odoo")])
def test_a_database_in_use_or_of_something_else_stays(cfg, applied, monkeypatch, capsys, row, base, said):
    _databases(monkeypatch, row, base=base)
    monkeypatch.setattr(workspace, "confirm_with_phrase", lambda *a: pytest.fail("must not ask"))
    workspace._delete_database(cfg)
    assert not applied and said in capsys.readouterr().out


def test_a_database_never_neutralised_is_warned_about(cfg, applied, monkeypatch, capsys):
    _databases(monkeypatch, ("erp", "9 GB", "f", "0"), neutralised="f")
    monkeypatch.setattr(workspace, "confirm_with_phrase", lambda *a: False)
    workspace._delete_database(cfg)
    assert "never neutralised" in capsys.readouterr().out


def test_a_workspace_with_work_that_is_only_here_is_not_deleted(cfg, applied, monkeypatch, capsys):
    monkeypatch.setattr(workspace, "running_from", lambda path: [])
    monkeypatch.setattr(workspace, "confirm_with_phrase", lambda *a: pytest.fail("must not ask"))
    module = cfg.addons_custom_dir / "odoo18" / "acme_fix"
    module.mkdir(parents=True)
    (module / "__manifest__.py").write_text("{}")
    assert not workspace._delete_workspace(cfg) and not applied
    said = capsys.readouterr().out
    assert "acme_fix" in said and "__manifest__" not in said  # the module, not its files
    monkeypatch.setattr(workspace, "running_from", lambda path: ["12 python odoo-bin"])
    assert not workspace._delete_workspace(cfg) and "12 python odoo-bin" in capsys.readouterr().out


def test_deleting_a_workspace_names_only_what_the_tool_made(cfg):
    commands = [c.command for c in planners.plan_delete_workspace(cfg, [Path("/w/acme/addons-custom/x")])]
    removed = " ".join(commands)
    assert f"rm -rf {cfg.root} " not in removed + " " and f"rm -rf {cfg.addons_custom_dir}" not in removed
    assert ".repos" not in removed
    # Its profile is the last file to go: until then the menu can finish the work.
    assert commands[-2].rstrip().endswith(f"rm -f {cfg.profile_file} {cfg.profile_file}.bak*")


def test_removing_an_oca_repository_writes_the_files_before_the_links_go(cfg, applied, monkeypatch):
    monkeypatch.setattr(workspace, "choose", lambda label, options, **k: "web")
    monkeypatch.setattr(workspace, "_existing_interpreters", lambda cfg: None)
    monkeypatch.setattr(workspace, "_check_client_modules", lambda cfg: None)
    for path, content, _mode in planners.generated_files(cfg):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    workspace._remove_oca_repo(cfg)
    assert cfg.oca_repos == ["server-tools"]
    profile = next(c.command for c in applied if "workspace.json" in c.command and "server-tools" in c.command)
    assert "web" not in json.loads(profile[profile.index("{"):profile.rindex("}") + 1])["oca_repos"]
    assert str(cfg.oca_symlink_dir("web", "18.0")) in applied[-1].command
