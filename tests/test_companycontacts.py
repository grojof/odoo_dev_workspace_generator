"""The contacts of a second company that belong to the first: shared before the 15.0 step."""

from __future__ import annotations

import pytest

from odoo_dwg import templates
from odoo_dwg.models import MigrationEnv


def _driver(source: str, target: str) -> str:
    return templates.render_run_migration_sh(MigrationEnv(source=source, target=target))


@pytest.mark.parametrize("source,target,there", [
    ("12.0", "18.0", True), ("14.0", "15.0", True), ("12.0", "14.0", False), ("15.0", "16.0", False)])
def test_only_a_chain_that_crosses_15_shares_them(source, target, there):
    assert ("<<'ODWG_CONTACTS'" in _driver(source, target)) is there


def test_they_are_shared_after_the_pre_hook_and_before_openupgrade_runs():
    sh = _driver("12.0", "16.0")
    step = sh.index('echo "[step] upgrading to 15.0')
    order = [sh.index(marker, step) for marker in (
        'step_hook "15.0" pre', "<<'ODWG_CONTACTS'", 'mark "15.0" repair company-contacts', "--update all",
        'checkpoint "15.0"')]
    assert order == sorted(order) and sh.count("<<'ODWG_CONTACTS'") == 1
