"""A workspace on OCB, and changing between the two cores."""

from __future__ import annotations

import json

import pytest

from odoo_dwg import planners
from odoo_dwg.models import WorkspaceConfig
from odoo_dwg.workflows import workspace


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(WorkspaceConfig, "base_dir", str(tmp_path))
    config = WorkspaceConfig(name="acme", versions=["18.0", "19.0"], core="ocb")
    config.normalize_defaults()
    config.validate()
    return config


def test_the_quick_profile_asks_for_it(monkeypatch):
    answers = iter(["acme", "18.0", ""])
    monkeypatch.setattr(workspace, "ask_text", lambda *a, **k: next(answers))
    monkeypatch.setattr(workspace, "choose", lambda *a, **k: "OCB")
    assert workspace._quick_profile().core == "ocb"
    monkeypatch.setattr(workspace, "ask_text", lambda *a, **k: "acme")
    monkeypatch.setattr(workspace, "choose", lambda *a, **k: "")
    assert workspace._quick_profile() is None


def test_a_profile_from_before_runs_on_official_odoo():
    old = WorkspaceConfig.from_dict({"name": "acme"})
    assert (old.core, old.core_url) == ("odoo", "https://github.com/odoo/odoo")
    assert old.odoo_clone_dir("18.0").name == "odoo-18.0"


def test_ocb_is_cloned_beside_odoo_and_every_file_names_it(cfg):
    clones = [c.command for c in planners.plan_repo_cache(cfg)]
    assert all("https://github.com/OCA/OCB" in c and "/ocb-1" in c for c in clones) and len(clones) == 2
    for path, content, _mode in planners.generated_files(cfg, {}):
        assert "/odoo-18.0" not in content and "/odoo-19.0" not in content, path
    assert json.loads(cfg.to_json())["core"] == "ocb"


@pytest.mark.parametrize("core", ["OCB", "", None, ["ocb"], "../x"])
def test_another_core_is_refused(core):
    with pytest.raises(ValueError, match="core"):
        WorkspaceConfig(name="acme", core=core).validate()


def test_changing_the_core_clones_it_installs_its_requirements_and_rewrites_the_files(cfg, monkeypatch, capsys):
    cfg.core = "odoo"
    cfg.venv_ready_marker("18.0").parent.mkdir(parents=True)
    cfg.venv_ready_marker("18.0").touch()
    plans = []
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda commands: plans.append(commands))
    workspace._change_core(cfg)
    assert cfg.core == "odoo", "a declined plan changes nothing"
    text = [c.command for c in plans[0]]
    assert sum("git clone" in c for c in text) == 2
    # Only the venv that is there. 19.0's is built with its own action.
    assert [("ocb-18.0/requirements.txt" in c, "ocb-19.0/requirements.txt" in c)
            for c in text if "requirements.txt" in c and "pip" in c and "<<" not in c] == [(True, False)]
    assert any("workspace.json" in c and '"core": "ocb"' in c for c in text)
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda commands: True)
    workspace._change_core(cfg)
    assert cfg.core == "ocb" and "-u all" in capsys.readouterr().out
