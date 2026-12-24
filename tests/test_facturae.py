"""Facturae's administrative centres: renamed before the 18.0 step."""

from __future__ import annotations

from odoo_dwg import facturae, templates
from odoo_dwg.models import MigrationEnv


def _driver(source: str = "17.0", target: str = "18.0") -> str:
    return templates.render_run_migration_sh(MigrationEnv(source=source, target=target))


def test_the_centres_are_renamed_after_the_pre_hook_and_before_openupgrade_runs():
    sh = _driver(target="19.0")
    order = [sh.index(marker) for marker in (
        'step_hook "18.0" pre', "<<'ODWG_FACTURAE'", 'mark "18.0" repair facturae-centres',
        "--update all", 'checkpoint "18.0"')]
    assert order == sorted(order) and sh.count("<<'ODWG_FACTURAE'") == 1


def test_openupgrades_own_script_takes_its_place():
    sh = _driver()
    assert "compgen -G" in sh and "l10n_es_edi_facturae/18.0.*/pre-*.py" in sh


def test_a_chain_that_does_not_cross_18_has_none():
    assert "ODWG_FACTURAE" not in _driver(source="16.0", target="17.0")
    assert "ODWG_FACTURAE" not in _driver(source="18.0", target="19.0")


def test_the_model_its_table_and_the_partners_relation_are_renamed_together():
    sql = facturae.rename_sql()
    assert sql.startswith("BEGIN;") and sql.endswith("COMMIT;\n")
    for table in ("ir_model ", "ir_model_fields", "ir_model_data"):
        assert f"UPDATE {table.strip()} SET model" in sql
    assert "SET relation = 'l10n_es_edi_facturae.ac_role_type'" in sql
    assert "RENAME COLUMN l10n_es_edi_facturae_adm_centers_ac_role_type_id" in sql
