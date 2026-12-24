"""The Python libraries and the modules the add-ons of a workspace need."""

from __future__ import annotations

import subprocess

import pytest

from odoo_dwg import planners, preflight, templates
from odoo_dwg.models import WorkspaceConfig
from odoo_dwg.workflows import workspace


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(WorkspaceConfig, "base_dir", str(tmp_path))
    config = WorkspaceConfig(name="acme", versions=["18.0"], oca_repos=["web"])
    config.normalize_defaults()
    config.addons_custom_dir.mkdir(parents=True)
    return config


def _module(path, **manifest):
    path.mkdir(parents=True)
    (path / "__manifest__.py").write_text(repr(manifest))


def test_a_build_installs_them_after_odoos_and_before_the_venv_is_ready(cfg):
    commands = [c.command for c in planners.plan_build_venv(cfg, "18.0")]
    odoo, addons, ready = (next(i for i, c in enumerate(commands) if text in c) for text in (
        "odoo-18.0/requirements.txt", "install_addon_libraries ", "touch "))
    assert odoo < addons < ready
    script = templates.render_setup_venv_sh(cfg)
    assert script.count("install_addon_libraries() {") == 1
    assert script.index("\ninstall_addon_libraries ") < script.index("\ntouch ")


def test_what_the_modules_need_is_followed_and_what_is_nowhere_is_named(cfg, tmp_path):
    custom, oca, core = tmp_path / "custom", tmp_path / "oca", tmp_path / "core"
    _module(custom / "acme_sale", depends=["sale", "partner_vat", "gone"])
    _module(custom / "acme_more", depends=["acme_sale", "gone"])
    _module(custom / "acme_old", depends=["nothing"], installable=False)
    _module(oca / "partner_vat", depends=["base", "also_gone"])
    _module(oca / "not_needed", depends=["nothing_either"])
    _module(core / "sale", depends=["base"])
    _module(core / "base")
    needed, missing = preflight.modules_needed([custom], [custom, oca, core])
    assert needed == ["acme_more", "acme_sale", "base", "partner_vat", "sale"]
    assert missing == {"also_gone": ["partner_vat"], "gone": ["acme_more", "acme_sale"]}


def _checked(cfg, monkeypatch, stderr="", code=0):
    plans = []
    monkeypatch.setattr(workspace, "run", lambda command: subprocess.CompletedProcess("", code, "", stderr))
    monkeypatch.setattr(workspace, "_apply_if_confirmed", lambda commands: plans.append(commands))
    workspace._check_client_modules(cfg)
    return plans


def test_the_check_names_the_oca_repository_and_offers_the_libraries(cfg, monkeypatch, capsys):
    _module(cfg.addons_custom_dir / "client" / "acme_edi", depends=["base", "partner_vat"])
    _module(cfg.odoo_clone_dir("18.0") / "odoo" / "addons" / "base")
    _module(cfg.oca_clone_dir("partner-contact", "18.0") / "partner_vat")
    assert _checked(cfg, monkeypatch) == [] and "no finished venv" in capsys.readouterr().out
    cfg.venv_ready_marker("18.0").parent.mkdir(parents=True)
    cfg.venv_ready_marker("18.0").touch()
    plans = _checked(cfg, monkeypatch, code=1, stderr=(
        "[python] acme_edi needs OpenSSL for 18.0: not installed\n"
        "[python] acme_edi needs lxml>=9 for 18.0: 5.2.1 installed\n"))
    out = capsys.readouterr().out
    assert "acme_edi needs the module partner_vat" in out and "OCA has it in partner-contact" in out
    assert "lxml>=9: 5.2.1 installed" in out
    # Only what is missing, under the name pip knows, and held to what the venv has.
    ((plan,),) = plans
    assert " pyOpenSSL;" in plan.command and "lxml" not in plan.command and '-c "$held"' in plan.command


def test_the_check_says_when_it_could_not_ask_and_when_all_is_there(cfg, monkeypatch, capsys):
    _checked(cfg, monkeypatch)
    assert "no modules in addons-custom" in capsys.readouterr().out
    _module(cfg.addons_custom_dir / "acme_base")
    cfg.venv_ready_marker("18.0").parent.mkdir(parents=True)
    cfg.venv_ready_marker("18.0").touch()
    _checked(cfg, monkeypatch, code=127, stderr="no such python")
    assert "could not be checked: no such python" in capsys.readouterr().out
    _checked(cfg, monkeypatch)
    assert "is all here" in capsys.readouterr().out
