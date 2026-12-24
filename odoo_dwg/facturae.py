"""Facturae's administrative centres, renamed before the 18.0 step.

Odoo 18.0 merged ``l10n_es_edi_facturae_adm_centers`` into ``l10n_es_edi_facturae``, and the model of its
roles took the other module's name. OpenUpgrade 18.0 merges the modules, which moves the roles' XML IDs
(``apriori.py``, ``merged_modules``), and has no script for the model: it lists the rename for its analysis
only (``renamed_models``). The step then stops while loading ``l10n_es_edi_facturae.ac_role_type.csv``, with
"found record of different model". Odoo 17.0 installs the three modules by itself on a Spanish database, so
an ordinary one does not reach 18.0.

Before the step, the model, its table and the partners' relation take the names 18.0 gives them. A checkout
of OpenUpgrade that brings its own script does it instead.

The certificates of Spain's electronic invoicing changed model too (``certificate.certificate``), and
OpenUpgrade does not carry them: they are counted, and the operator loads them again.

Pure: this module holds SQL; the migration driver runs it with ``psql``.
"""

from __future__ import annotations

#: The step whose Odoo has the modules merged.
STEP = "18.0"
OLD_MODEL = "l10n_es_edi_facturae_adm_centers.ac_role_type"
NEW_MODEL = "l10n_es_edi_facturae.ac_role_type"
OLD_TABLE = OLD_MODEL.replace(".", "_")
NEW_TABLE = NEW_MODEL.replace(".", "_")
#: OpenUpgrade's own script for it, if it ever has one, under the step's scripts directory.
UPSTREAM_SCRIPTS = "l10n_es_edi_facturae/18.0.*/pre-*.py"
#: 17.0's certificate tables: Facturae's, SII's and Veri*Factu's.
CERTIFICATE_TABLES = ("l10n_es_edi_facturae_certificate", "l10n_es_edi_certificate",
                      "l10n_es_edi_verifactu_certificate")


def applies(source_major: int, target_major: int) -> bool:
    return source_major < 18 <= target_major


def rename_sql() -> str:
    """The rename, for a database that has the old table. One transaction."""
    return f"""\
BEGIN;
ALTER TABLE {OLD_TABLE} RENAME TO {NEW_TABLE};
ALTER SEQUENCE {OLD_TABLE}_id_seq RENAME TO {NEW_TABLE}_id_seq;
ALTER TABLE {OLD_TABLE}_res_partner_rel RENAME TO {NEW_TABLE}_res_partner_rel;
ALTER TABLE {NEW_TABLE}_res_partner_rel RENAME COLUMN {OLD_TABLE}_id TO {NEW_TABLE}_id;
UPDATE ir_model SET model = '{NEW_MODEL}' WHERE model = '{OLD_MODEL}';
UPDATE ir_model_fields SET model = '{NEW_MODEL}' WHERE model = '{OLD_MODEL}';
UPDATE ir_model_fields SET relation = '{NEW_MODEL}' WHERE relation = '{OLD_MODEL}';
UPDATE ir_model_data SET model = '{NEW_MODEL}' WHERE model = '{OLD_MODEL}';
COMMIT;
"""
