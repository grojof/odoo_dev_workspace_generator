"""Tax grids (tax tags), refreshed from the chart template after a chain that crosses 17.0.

From 17.0 a localisation's tax report generates signed tags (``+mod303[01]``, ``-mod303[01]``; unsigned
again from 19.0) and its tax templates reference them; a database migrated from an older version still has
the tags of its first chart on every tax repartition line and on every journal item. The native step that
retags existing taxes is the chart template's reload (``l10n_es`` does it in
``migrations/5.4/end-migrate.py``), and OpenUpgrade 17.0 turns it off
(``openupgrade_framework/odoo_patch/odoo/modules/migration.py``); its own script then tries to delete the
old tags, which foreign keys refuse. New invoices in 18 would carry the old grids, which no 18 report reads.

At the target step, the target's own Odoo:

1. sets the tags of the repartition lines of every tax whose template is unchanged: the reload's own rule
   (``_pre_reload_data``: same amount, computation and lines), applied here because in 17.0 that method also
   renames the taxes it would replace. The reload pairs a tax's lines with its template's by position, and
   a chart of an older version may hold them in another order: here they are paired by document, type and
   factor, then by account. A tax with no template, a changed one, or lines that do not pair is left and
   listed;
2. recomputes the tax tags of the journal items of open periods (``lockdates.py``) as Odoo sets them:
   - of an invoice or credit note: a tax line's from its repartition line, a base line's from the base
     repartition lines of its taxes for the document's type. A group of taxes stands for its children, and
     a tax due on payment sets none (``account_tax.py``, ``_add_accounting_data_to_base_line_tax_details``);
   - of the entry Odoo posts when such an invoice is paid: the same, from its taxes due on payment
     (``account_partial_reconcile.py``, ``_prepare_cash_basis_base_line_vals``).

   Journal items of any other plain entry, whose type Odoo derives from more than the move, are left and
   counted. A closed period's items keep their tags, as OCA's ``account_chart_update`` leaves them: its
   taxes are declared;
3. archives the tax tags that were in use before, that nothing uses any more and no tax report generates.

No amount moves: every journal item's amounts are fingerprinted before and after, and any difference
rolls it all back.

Pure: this module holds the shell script; the migration driver runs it.
"""

from __future__ import annotations

from .lockdates import after_lock

#: The version whose tax reports generate the signed tags.
FROM_STEP = 17


def applies(source_major: int, target_major: int) -> bool:
    return source_major < FROM_STEP <= target_major


#: The moves whose journal items are recomputed, whether each is a credit note, and which of its taxes
#: set tags: an invoice's, those due on invoice; its payment's cash-basis entry, those due on payment.
#: Before 14.0 that entry names only the reconciliation it comes from, so its invoice is the one side
#: of it that is an invoice.
MOVES_SQL = f"""
CREATE TEMP TABLE odwg_grid_move AS
  SELECT m.id, m.move_type IN ('out_refund', 'in_refund') AS refund, 'on_invoice' AS exigibility,
         {after_lock("m")} AS open
  FROM account_move m WHERE m.move_type <> 'entry'
  UNION ALL
  SELECT m.id, o.move_type IN ('out_refund', 'in_refund'), 'on_payment', {after_lock("m")}
  FROM account_move m LEFT JOIN account_partial_reconcile p ON p.id = m.tax_cash_basis_rec_id
  JOIN account_move o ON o.move_type <> 'entry' AND o.id = coalesce(m.tax_cash_basis_origin_move_id, (
    SELECT min(i.id) FROM account_move_line s JOIN account_move i ON i.id = s.move_id
    WHERE s.id IN (p.debit_move_id, p.credit_move_id) AND i.move_type <> 'entry'
    HAVING count(DISTINCT i.id) = 1))
  WHERE m.move_type = 'entry'
    AND (m.tax_cash_basis_origin_move_id IS NOT NULL OR m.tax_cash_basis_rec_id IS NOT NULL);
"""

_TAXED = """(l.tax_repartition_line_id IS NOT NULL OR EXISTS (
    SELECT 1 FROM account_move_line_account_tax_rel x WHERE x.account_move_line_id = l.id))"""

#: Journal items' tags as Odoo sets them, against those they have.
RECOMPUTE_SQL = f"""
CREATE TEMP TABLE odwg_grid_seen AS
  SELECT account_account_tag_id AS tag FROM account_account_tag_account_tax_repartition_line_rel
  UNION SELECT account_account_tag_id FROM account_account_tag_account_move_line_rel;
CREATE TEMP TABLE odwg_grid_scope AS
  SELECT l.id, v.refund, v.exigibility FROM account_move_line l JOIN odwg_grid_move v ON v.id = l.move_id
  WHERE v.open AND {_TAXED};
CREATE TEMP TABLE odwg_grid_leaf AS
  SELECT t.id AS tax, t.id AS leaf, coalesce(t.tax_exigibility, 'on_invoice') AS exigibility
  FROM account_tax t WHERE t.amount_type <> 'group'
  UNION ALL
  SELECT t.id, c.id, coalesce(c.tax_exigibility, 'on_invoice') FROM account_tax t
  JOIN account_tax_filiation_rel f ON f.parent_tax = t.id JOIN account_tax c ON c.id = f.child_tax
  WHERE t.amount_type = 'group';
CREATE TEMP TABLE odwg_grid_new AS
  SELECT l.id AS aml, r.account_account_tag_id AS tag
  FROM account_move_line l JOIN odwg_grid_scope s ON s.id = l.id
  JOIN account_tax_repartition_line rl ON rl.id = l.tax_repartition_line_id
  JOIN odwg_grid_leaf f ON f.tax = rl.tax_id AND f.exigibility = s.exigibility
  JOIN account_account_tag_account_tax_repartition_line_rel r
    ON r.account_tax_repartition_line_id = rl.id
  UNION
  SELECT s.id, r.account_account_tag_id
  FROM odwg_grid_scope s
  JOIN account_move_line_account_tax_rel x ON x.account_move_line_id = s.id
  JOIN odwg_grid_leaf f ON f.tax = x.account_tax_id AND f.exigibility = s.exigibility
  JOIN account_tax_repartition_line rl ON rl.tax_id = f.leaf AND rl.repartition_type = 'base'
   AND rl.document_type = CASE WHEN s.refund THEN 'refund' ELSE 'invoice' END
  JOIN account_account_tag_account_tax_repartition_line_rel r
    ON r.account_tax_repartition_line_id = rl.id;
CREATE TEMP TABLE odwg_grid_old AS
  SELECT t.account_move_line_id AS aml, t.account_account_tag_id AS tag
  FROM account_account_tag_account_move_line_rel t
  JOIN odwg_grid_scope s ON s.id = t.account_move_line_id
  JOIN account_account_tag g ON g.id = t.account_account_tag_id AND g.applicability = 'taxes';
CREATE TEMP TABLE odwg_grid_lost AS TABLE odwg_grid_old EXCEPT TABLE odwg_grid_new;
CREATE TEMP TABLE odwg_grid_gained AS TABLE odwg_grid_new EXCEPT TABLE odwg_grid_old;
DELETE FROM account_account_tag_account_move_line_rel t USING odwg_grid_lost o
  WHERE t.account_move_line_id = o.aml AND t.account_account_tag_id = o.tag;
INSERT INTO account_account_tag_account_move_line_rel (account_move_line_id, account_account_tag_id)
  SELECT aml, tag FROM odwg_grid_gained ON CONFLICT DO NOTHING;
"""

CHANGED_SQL = """
SELECT count(*) FROM (SELECT aml FROM odwg_grid_lost UNION SELECT aml FROM odwg_grid_gained) d
"""

#: Journal items with taxes of the plain entries that are left.
ENTRIES_SQL = f"""
SELECT count(*) FROM account_move_line l JOIN account_move m ON m.id = l.move_id
WHERE m.move_type = 'entry' AND {_TAXED}
  AND NOT EXISTS (SELECT 1 FROM odwg_grid_move v WHERE v.id = m.id)
"""

#: Journal items with taxes that a closed period keeps as they are.
CLOSED_SQL = f"""
SELECT count(*) FROM account_move_line l JOIN odwg_grid_move v ON v.id = l.move_id
WHERE NOT v.open AND {_TAXED}
"""

#: Tax tags in use before that no repartition line or journal item uses, and no tax report generates.
#: ``%s``: how a report's formula names its tags.
ARCHIVE_SQL = """
UPDATE account_account_tag g SET active = false
WHERE g.applicability = 'taxes' AND g.active AND g.id IN (SELECT tag FROM odwg_grid_seen)
  AND NOT EXISTS (SELECT 1 FROM account_account_tag_account_tax_repartition_line_rel r
                  WHERE r.account_account_tag_id = g.id)
  AND NOT EXISTS (SELECT 1 FROM account_account_tag_account_move_line_rel t
                  WHERE t.account_account_tag_id = g.id)
  AND g.name->>'en_US' NOT IN (SELECT %s FROM account_report_expression e WHERE e.engine = 'tax_tags')
RETURNING g.id, g.name->>'en_US'
"""
#: 17.0 and 18.0 generate a tag for each sign of a formula; 19.0 generates one, without it.
SIGNED_NAMES = "unnest(ARRAY['+' || e.formula, '-' || e.formula])"
UNSIGNED_NAMES = "ltrim(e.formula, '-')"

#: Run by the target's ``odoo-bin shell``. Appends ``kind<TAB>id<TAB>detail`` to
#: ``$ODWG_TAXGRIDS_LIST``.
REFRESH = f"""\
import os
from odoo.tools import float_compare
cr = env.cr
# 19.0 drops the inversion, and the sign in the tags' names with it.
signed = "tax_tag_invert" in env["account.move.line"]._fields
AMOUNTS = ("SELECT md5(string_agg(md5(concat_ws('|', id, account_id, debit, credit, balance, "
           "amount_currency, tax_base_amount, tax_line_id, tax_repartition_line_id%s)), '' "
           "ORDER BY id)) FROM account_move_line" % (", tax_tag_invert" if signed else ""))

def rows(sql, params=None):
    cr.execute(sql, params or [])
    return cr.fetchall()

def rep_tags():
    return {{rid: tuple(sorted(tags or [])) for rid, tags in rows(
        "SELECT l.id, array_agg(r.account_account_tag_id) FROM account_tax_repartition_line l "
        "LEFT JOIN account_account_tag_account_tax_repartition_line_rel r "
        "ON r.account_tax_repartition_line_id = l.id GROUP BY l.id")}}

def pair(CT, tax, template):
    # Each repartition line of the tax with its tags in the template; None when they do not pair.
    def tags(values):
        found = []
        for command in values.get("tag_ids") or []:
            found += command[2] if command[0] == 6 else [command[1]] if command[0] == 4 else []
        return sorted({{CT.ref(t).id if isinstance(t, str) else t for t in found}})
    def grouped(items, key):
        found = {{}}
        for item in items:
            found.setdefault(key(item), []).append(item)
        return found
    own = grouped(tax.repartition_line_ids, lambda l: (
        l.document_type, l.repartition_type, round(l.factor_percent, 4)))
    wanted = grouped([c[2] for c in template if c[0] == 0], lambda v: (
        v["document_type"], v["repartition_type"], round(float(v.get("factor_percent", 100)), 4)))
    if {{k: len(v) for k, v in own.items()}} != {{k: len(v) for k, v in wanted.items()}}:
        return None
    pairs = []
    for key, values in wanted.items():
        lines = list(own[key])
        if len({{tuple(tags(v)) for v in values}}) > 1:
            # Several lines of one factor and different tags: only the account tells them apart.
            rest = []
            for v in values:
                account = v.get("account_id") and CT.ref(v["account_id"], raise_if_not_found=False)
                same = [l for l in lines if account and l.account_id == account]
                if len(same) == 1:
                    lines.remove(same[0])
                    pairs.append((same[0], v))
                else:
                    rest.append(v)
            values = rest
            if len(values) > 1:
                return None
        pairs += zip(lines, values)
    return [(line, tags(v)) for line, v in pairs]

before = rows(AMOUNTS)[0][0]
old_rep = rep_tags()
listed = []
for company in env["res.company"].sudo().search([("chart_template", "!=", False)]):
    CT = env["account.chart.template"].sudo().with_context(
        default_company_id=company.id, allowed_company_ids=[company.id], tracking_disable=True,
        delay_account_group_sync=True, lang="en_US", chart_template_load=True)
    company = CT.env["res.company"].browse(company.id)
    templates = {{}}
    for xmlid, values in CT._get_chart_template_data(company.chart_template)["account.tax"].items():
        tax = CT.ref(xmlid, raise_if_not_found=False)
        # The reload's own rule for a template that has not changed; pair() checks the lines.
        if tax and tax.amount_type == values.get("amount_type", "percent") and float_compare(
                tax.amount, float(values.get("amount") or 0), precision_digits=4) == 0:
            templates[tax.id] = values.get("repartition_line_ids") or []
    for tax in env["account.tax"].sudo().with_context(active_test=False).search(
            [("company_id", "=", company.id)]):
        if tax.id not in templates:
            listed.append(("tax-left", tax.id, "%s: no unchanged template" % tax.name))
            continue
        pairs = pair(CT, tax, templates[tax.id]) if templates[tax.id] else []
        if pairs is None:
            listed.append(("tax-left", tax.id, "%s: its repartition lines are not its template's"
                           % tax.name))
            continue
        for line, tag_ids in pairs:
            line.write({{"tag_ids": [(6, 0, tag_ids)]}})
env.flush_all()
new_rep = rep_tags()
for rid in sorted(new_rep):
    if old_rep.get(rid) != new_rep[rid]:
        listed.append(("repartition", rid, "%s -> %s" % (list(old_rep.get(rid, ())),
                                                         list(new_rep[rid]))))
cr.execute({MOVES_SQL!r})
cr.execute({RECOMPUTE_SQL!r})
changed = rows({CHANGED_SQL!r})[0][0]
entries = rows({ENTRIES_SQL!r})[0][0]
closed = rows({CLOSED_SQL!r})[0][0]
for tag_id, name in rows({ARCHIVE_SQL!r} % ({SIGNED_NAMES!r} if signed else {UNSIGNED_NAMES!r})):
    listed.append(("tag-archived", tag_id, name))
if rows(AMOUNTS)[0][0] != before:
    cr.rollback()
    raise SystemExit("[repair] tax grids: a journal item's amount would change; nothing kept")
with open(os.environ["ODWG_TAXGRIDS_LIST"], "a", encoding="utf-8") as out:
    for kind, rid, detail in listed:
        out.write("%s\\t%s\\t%s\\n" % (kind, rid, detail))
    out.write("journal-items\\t-\\t%d with other tax grids; %d of plain entries left; %d of "
              "closed periods kept\\n" % (changed, entries, closed))
cr.commit()
print("[repair] tax grids: %d repartition line(s) retagged, %d tax(es) left, %d journal item(s) "
      "regridded, %d of plain entries left, %d of closed periods kept, %d tag(s) archived" % (
          sum(1 for k, *_ in listed if k == "repartition"),
          sum(1 for k, *_ in listed if k == "tax-left"), changed, entries, closed,
          sum(1 for k, *_ in listed if k == "tag-archived")))
"""
