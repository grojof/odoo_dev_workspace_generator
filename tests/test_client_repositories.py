"""A client's repository in a workspace: where its modules are found, and how it gets there."""

from __future__ import annotations

import json

import pytest

from odoo_dwg import planners, system, templates
from odoo_dwg.models import GIT_BRANCH_RE, GIT_URL_RE, WorkspaceConfig
from odoo_dwg.workflows import workspace


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(WorkspaceConfig, "base_dir", str(tmp_path))
    config = WorkspaceConfig(name="acme", versions=["17.0", "18.0"], oca_repos=["web"])
    config.normalize_defaults()
    config.addons_custom_dir.mkdir(parents=True)
    return config


def _module(path):
    path.mkdir(parents=True)
    (path / "__manifest__.py").write_text("{}")


def test_every_directory_with_modules_is_found_and_another_versions_is_not(cfg):
    custom = cfg.addons_custom_dir
    for module in ("loose", "client/acme_sale", "client/OCA/partner/partner_x", "odoo18/new/acme_new",
                   "odoo18/direct", "odoo17/old/acme_old", "client/acme_sale/tests/acme_fake",
                   "client/setup/acme_sale", ".git/hooked", "a,b/acme_comma"):
        _module(custom / module)
    (custom / "docs" / "images").mkdir(parents=True)
    assert system.find_custom_addons(custom, 18) == [
        custom / "odoo18", custom / "odoo18" / "new", custom, custom / "client", custom / "client" / "OCA" / "partner"]
    assert system.find_custom_addons(custom, 17) == [
        custom / "odoo17" / "old", custom, custom / "client", custom / "client" / "OCA" / "partner"]
    # An empty workspace keeps the directory, so a module dropped there later is loaded.
    assert system.find_custom_addons(custom / "nothing", 18) == [custom / "nothing"]


def test_the_files_name_what_was_found_and_the_profile_does_not(cfg):
    _module(cfg.addons_custom_dir / "client" / "acme_sale")
    workspace._look_for_addons(cfg)
    client = str(cfg.addons_custom_dir / "client")
    assert f"{cfg.addons_custom_dir},{client}," in templates.render_odoo_conf(cfg, "18.0")
    assert json.dumps(client) in templates.render_odools_toml(cfg)
    assert "custom_addons" not in cfg.to_json() and client not in cfg.to_json()
    # A profile that carries the key, from anyone, cannot name directories.
    assert WorkspaceConfig.from_dict({"name": "acme", "custom_addons": {"18.0": ["/etc"]}}).custom_addons == {}


def test_refreshing_the_shared_repos_clones_and_links_what_is_missing(cfg):
    odoo = {cfg.odoo_clone_dir(v) for v in cfg.versions}
    commands = [c.command for c in planners.plan_refresh_repos(cfg, exists=lambda p: p in odoo)]
    assert sum("pull --ff-only" in c for c in commands) == 2
    assert sum("git clone" in c and "OCA/web.git" in c for c in commands) == 2
    assert sum("ln -sfnT" in c for c in commands) == 2
    # Everything there: only the fast-forwards.
    assert all("pull --ff-only" in c.command for c in planners.plan_refresh_repos(cfg, exists=lambda p: True))


@pytest.mark.parametrize("url,good", [
    ("https://github.com/acme/odoo-addons.git", True), ("git@github.com:acme/odoo-addons.git", True),
    ("ssh://git@git.acme.test:2222/odoo/addons.git", True), ("/srv/git/addons.git", True),
    ("https://user:secret@github.com/acme/addons.git", False), ("https://token@github.com/acme/addons", False),
    ("ext::sh -c id", False), ("--upload-pack=id", False), ("https://x/$(id)", False), ("git@host:a b", False),
    ("https://github.com/acme/addons\n", False),
])
def test_only_plain_git_addresses_are_accepted(url, good):
    assert bool(GIT_URL_RE.fullmatch(url)) is good


@pytest.mark.parametrize("branch,good", [("18.0", True), ("18.0-acme/dev", True), ("main", True),
                                         ("-x", False), ("a..b", False), ("a b", False), ("x.lock", False)])
def test_only_plain_branches_are_accepted(branch, good):
    assert bool(GIT_BRANCH_RE.fullmatch(branch)) is good


def _answers(monkeypatch, *answers):
    left = list(answers)
    monkeypatch.setattr(workspace, "ask_text", lambda *a, **k: left.pop(0))
    plans = []
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda commands: plans.append(commands))
    return plans


def test_adding_a_clients_repository_clones_each_versions_branch_in_its_own_directory(cfg, monkeypatch, capsys):
    plans = _answers(monkeypatch, "git@github.com:acme/odoo-addons.git", "17.0", "18.0-dev")
    monkeypatch.setattr(workspace, "git_branches", lambda url: (["17.0", "18.0-dev", "main"], ""))
    workspace._add_client_repo(cfg)
    joined = "\n".join(c.command for c in plans[0]).replace("\\", "/")
    assert "--branch 17.0 -- git@github.com:acme/odoo-addons.git" in joined and "--branch 18.0-dev --" in joined
    assert "addons-custom/odoo17/odoo-addons" in joined and "addons-custom/odoo18/odoo-addons" in joined
    assert "GIT_TERMINAL_PROMPT=0" in joined and "BatchMode=yes" in joined
    # Not for one of them, and a branch it does not have.
    plans = _answers(monkeypatch, "git@github.com:acme/odoo-addons.git", "-", "18.0")
    workspace._add_client_repo(cfg)
    assert plans == [] and "has no branch 18.0" in capsys.readouterr().out


def test_a_repository_that_cannot_be_read_says_why_and_plans_nothing(cfg, monkeypatch, capsys):
    plans = _answers(monkeypatch, "https://github.com/acme/secret.git")
    monkeypatch.setattr(workspace, "git_branches", lambda url: ([], "terminal prompts disabled"))
    workspace._add_client_repo(cfg)
    out = capsys.readouterr().out
    assert plans == [] and "terminal prompts disabled" in out and "git ls-remote https://github.com/acme" in out


def test_adding_oca_repositories_changes_the_profile_only_when_the_plan_ran(cfg, monkeypatch, capsys):
    plans = _answers(monkeypatch, "server-tools, web")
    workspace._add_oca_repos(cfg)
    joined = "\n".join(c.command for c in plans[0])
    assert "OCA/server-tools.git" in joined and '"server-tools"' in joined and cfg.oca_repos == ["web"]
    # The profile is written after every clone: one that fails is not left in it.
    assert max(i for i, c in enumerate(plans[0]) if "git clone" in c.command) < min(
        i for i, c in enumerate(plans[0]) if "workspace.json" in c.command)
    _answers(monkeypatch, "web")
    workspace._add_oca_repos(cfg)
    assert "already in the workspace" in capsys.readouterr().out
    plans = _answers(monkeypatch, "../etc")
    workspace._add_oca_repos(cfg)
    assert plans == [] and "Invalid OCA repository name" in capsys.readouterr().out
