"""The tax grids' refresh: when it applies, what it relies on, where the driver runs it."""

from __future__ import annotations

from odoo_dwg import lockdates, taxgrids, templates
from odoo_dwg.models import MigrationEnv


def test_it_applies_to_a_chain_that_crosses_17():
    assert taxgrids.applies(12, 18) and taxgrids.applies(16, 17)
    assert not taxgrids.applies(17, 18) and not taxgrids.applies(12, 16)


def test_the_script_sets_only_the_tags_of_the_template():
    script = taxgrids.REFRESH
    compile(script, "refresh", "exec")
    assert 'CT._get_chart_template_data(company.chart_template)["account.tax"]' in script
    assert 'line.write({"tag_ids": [(6, 0, tag_ids)]})' in script
    # The reload pairs lines by position, and in 17.0 renames the taxes it would replace; the
    # company's settings are not rewritten from the template either.
    for method in ("_pre_reload_data", "_load_data", "_pre_load_data", "_post_load_data"):
        assert method not in script


class _Line:
    def __init__(self, document_type, repartition_type, factor_percent, account_id=None):
        self.document_type, self.repartition_type = document_type, repartition_type
        self.factor_percent, self.account_id = factor_percent, account_id


class _Template:
    """``ref`` as the chart template's: an external id to its record."""

    def ref(self, xmlid, raise_if_not_found=True):
        return {"a472": "472", "a477": "477"}.get(xmlid)


def _pair(lines, template):
    script = taxgrids.REFRESH
    scope: dict = {}
    exec(script[script.index("def pair("):script.index("before = rows(AMOUNTS)")], scope)
    tax = type("Tax", (), {"repartition_line_ids": lines})()
    pairs = scope["pair"](_Template(), tax, [(0, 0, values) for values in template])
    return pairs if pairs is None else {line: tags for line, tags in pairs}


def _values(factor, tags, account=None):
    return {"document_type": "invoice", "repartition_type": "tax", "factor_percent": factor,
            "account_id": account, "tag_ids": [(6, 0, tags)] if tags else False}


def test_a_taxs_lines_are_paired_by_factor_whatever_their_order():
    minus, plus = _Line("invoice", "tax", -100.0), _Line("invoice", "tax", 100.0)
    assert _pair([minus, plus], [_values(100, [29]), _values(-100, [13])]) == {
        plus: [29], minus: [13]}


def test_lines_of_one_factor_are_told_apart_by_their_account():
    own = [_Line("invoice", "tax", 50.0, "477"), _Line("invoice", "tax", 50.0, "472")]
    template = [_values(50, [1], "a472"), _values(50, [2], "a477")]
    assert _pair(own, template) == {own[1]: [1], own[0]: [2]}
    # One account the client changed: the line left is the template's other one.
    own[0].account_id = "4779"
    assert _pair(own, template) == {own[1]: [1], own[0]: [2]}
    # Both changed: nothing says which is which.
    own[1].account_id = "4729"
    assert _pair(own, template) is None
    # The same tags on both: either will do.
    assert _pair(own, [_values(50, [1], "a472"), _values(50, [1], "a477")]) == {
        own[0]: [1], own[1]: [1]}


def test_lines_that_are_not_the_templates_are_left_and_a_line_with_no_tags_is_emptied():
    line = _Line("invoice", "tax", 100.0)
    assert _pair([line], [_values(60, [1])]) is None
    assert _pair([line], [_values(100, None)]) == {line: []}


def test_journal_items_are_regridded_only_on_invoices_and_nothing_moves():
    script = taxgrids.REFRESH
    assert "THEN 'refund' ELSE 'invoice' END" in script
    assert "g.applicability = 'taxes'" in script
    assert script.index("rows(AMOUNTS)[0][0] != before") < script.index("cr.commit()")
    assert "e.engine = 'tax_tags'" in script and "SET active = false" in script


def _driver(source: str = "12.0", target: str = "18.0") -> str:
    return templates.render_run_migration_sh(MigrationEnv(source=source, target=target))


def test_the_target_step_refreshes_after_the_valuation_and_before_its_checkpoint():
    sh = _driver()
    order = [sh.index(marker) for marker in (
        'mark "18.0" repair stock-valuation', "<<'ODWG_TAXGRIDS'", 'mark "18.0" repair tax-grids',
        'checkpoint "18.0"')]
    assert order == sorted(order)
    assert "ODWG_TAXGRIDS_LIST=" in sh and "18.0-tax-grids.tsv" in sh


def test_a_chain_from_17_does_not_refresh():
    assert "ODWG_TAXGRIDS" not in _driver(source="17.0")


def test_a_closed_periods_journal_items_keep_their_tags():
    script = taxgrids.REFRESH
    assert lockdates.after_lock("m") in script
    assert "of closed periods kept" in script
