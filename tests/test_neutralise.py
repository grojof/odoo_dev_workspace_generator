"""The neutralisation catalogue and its SQL, as text. Executing it is
tools/verify_neutralisation.py's job: the suite may not touch a database."""

from __future__ import annotations

import re

from odoo_dwg import neutralise as nz


def test_every_rule_says_where_it_comes_from():
    for rule in nz.CATALOGUE:
        assert rule.source.strip(), rule.id
        assert re.fullmatch(r"[a-z0-9-]+", rule.id), rule.id
    assert len({r.id for r in nz.CATALOGUE}) == len(nz.CATALOGUE)


def test_housekeeping_is_matched_by_xmlid_and_says_why_it_is_safe():
    for keep in nz.HOUSEKEEPING:
        module, name = keep.xmlid.split(".")
        assert module and name and keep.reason.strip()
    crons = next(r for r in nz.CATALOGUE if r.id == "crons")
    assert "ir_model_data" in crons.where and "cron_name" not in crons.where  # never by name


def test_a_rule_is_guarded_by_every_column_it_names():
    for rule in nz.CATALOGUE:
        text = " ".join([rule.where, *(e for _, e in rule.sets)])
        named = set(re.findall(r"\bt\.([a-z_0-9]+)", text))
        assert named <= set(rule.columns), (rule.id, named - set(rule.columns))


def test_apply_records_before_it_writes_and_is_guarded_per_rule():
    sql = nz.apply_sql("http://127.0.0.1:8070")
    guarded_inserts = sum(1 for i in nz.INSERTS if i.when)
    assert sql.count("FROM pg_attribute a") == len(nz.CATALOGUE) + guarded_inserts + len(nz.MODULE_COLUMNS)
    assert "information_schema" not in sql and "information_schema" not in nz.columns_sql()
    for rule in nz.CATALOGUE:
        for column, _expr in rule.sets:
            record = sql.index(f"'{rule.id}', '{rule.table}', t.id")
            write = sql.index(f"UPDATE {rule.table} t SET {column} =", record)
            assert record < write, rule.id
    assert "ON CONFLICT DO NOTHING" in sql  # a record is never overwritten
    assert "'http://127.0.0.1:8070'" in sql and ":local_url" not in sql


def test_the_local_url_is_quoted_not_spliced():
    sql = nz.apply_sql("http://x'; DROP TABLE res_users; --")
    assert "'http://x''; DROP TABLE res_users; --'" in sql


def test_the_uuid_is_rolled_once_not_on_every_run():
    uuid = next(r for r in nz.CATALOGUE if r.id == "database-uuid")
    assert uuid.once
    block = nz._rule_block(uuid, nz.DEFAULT_LOCAL_URL)
    write = block.split("UPDATE ir_config_parameter t SET value =")[1].split(";")[0]
    # The write finds the record this run just made; a row recorded by an earlier
    # run (production's uuid, already replaced) is not rolled again.
    assert "n.run = r AND n.applied IS NULL" in write and "NOT EXISTS" not in write


def test_the_check_only_reads():
    existing = {(r.table, c) for r in nz.CATALOGUE for c in r.columns}
    existing |= {(m.table, c) for m in nz.MODULE_COLUMNS for row in m.sets for c in (row[0], row[2])}
    sql = nz.check_sql(nz.applicable(existing))
    assert "'payment-credentials'" in sql and "'pos-terminals'" in sql
    for word in ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "TRUNCATE"):
        assert not re.search(rf"\b{word}\b", sql.upper()), word
    assert "LIMIT" not in sql.upper()  # every armed row counted, a sample only shown


def test_the_statement_fits_in_one_argument():
    # It goes to ``psql -c``: Linux allows 128 KiB per argument (MAX_ARG_STRLEN).
    assert len(nz.apply_sql().encode()) < 120_000 and len(nz.guard_sql().encode()) < 120_000


def test_module_columns_act_only_on_the_columns_a_database_has():
    terminals = next(m for m in nz.MODULE_COLUMNS if m.id == "pos-terminals")
    rule = terminals.as_rule({("pos_payment_method", c) for c in ("adyen_test_mode", "adyen_api_key", "six_terminal_ip")})
    assert rule and [c for c, _ in rule.sets] == ["adyen_test_mode", "six_terminal_ip"]
    # A method without the terminal keeps its value, so it is not counted.
    assert rule.sets[0][1] == "CASE WHEN t.adyen_api_key::text <> '' THEN 'true' ELSE t.adyen_test_mode END"
    # The test mode without the key it depends on says nothing.
    assert terminals.as_rule({("pos_payment_method", "adyen_test_mode")}) is None


def test_every_rule_has_its_own_id():
    ids = [r.id for r in (*nz.CATALOGUE, *nz.MODULE_COLUMNS)]
    assert len(set(ids)) == len(ids)


def test_a_missing_label_is_dropped_not_the_rule():
    # 18.0's iap_account has no stored service_name: the tokens are still disabled.
    iap = next(r for r in nz.CATALOGUE if r.id == "iap")
    assert iap.label and iap.label not in iap.columns
    existing = {("iap_account", c) for c in iap.columns}
    [found] = nz.applicable(existing)
    assert found.id == "iap" and found.label == ""
    assert "t.service_name" not in nz.check_sql([found])
    assert nz.applicable(existing | {("iap_account", iap.label)})[0].label == iap.label


def test_a_long_iap_token_is_replaced_whole():
    iap = next(r for r in nz.CATALOGUE if r.id == "iap")
    [(_column, expr)] = iap.sets
    assert "length(t.account_token) <= 33" in expr and "'dummy_value+disabled'" in expr


def test_what_odoo_deletes_is_made_inert_here():
    rules = {r.id: r for r in nz.CATALOGUE}
    for rid in ("push-devices-17", "push-devices"):
        assert rules[rid].sets == (("endpoint", f"'{nz.PUSH_SINK}'"),)
    assert nz.PUSH_SINK.split("/")[2].endswith(".invalid")  # RFC 6761: never resolves
    for rid in ("web-push-keys", "cloud-storage"):
        assert rules[rid].sets == (("value", "''"),) and "t.value <> ''" in rules[rid].where
    assert "DELETE" not in nz.apply_sql(nz.DEFAULT_LOCAL_URL).split("odwg_neutralisation")[0]


def test_the_edi_demo_parameter_is_set_or_added_only_where_it_is_read():
    rule = next(r for r in nz.CATALOGUE if r.id == "edi-proxy-demo")
    assert rule.sets == (("value", "'true'"),) and "t.value = 'prod'" in rule.where
    ins = next(i for i in nz.INSERTS if i.id == "edi-proxy-demo-insert")
    assert ins.key == nz.EDI_DEMO_PARAM and ins.when == nz.EDI_PARAM_ERA
    block = nz._insert_block(ins)
    # The era test names only catalogs, so a missing table is never planned against.
    assert f"AND ({nz.EDI_PARAM_ERA}) THEN IF NOT EXISTS" in block
    assert "'edi_mode'" in nz.EDI_PARAM_ERA and "to_regclass" in nz.EDI_PARAM_ERA


def test_a_version_the_catalogue_was_not_read_against_is_never_clean():
    assert f"{nz.UNREAD_VERSION} (missing)" in nz.guard_sql()
    assert f"'{nz.UNREAD_VERSION}', '1', 'missing'" in nz.check_sql([nz.CATALOGUE[0]])
    assert nz.severity(nz.UNREAD_VERSION) == "critical"
    from odoo_dwg.models import WORKSPACE_VERSIONS
    assert WORKSPACE_VERSIONS[-1] == f"{nz.NEWEST_MAJOR}.0"


def test_a_missing_edi_demo_parameter_is_reported():
    crons = next(r for r in nz.CATALOGUE if r.id == "crons")
    assert "'edi-proxy-demo', '1', 'missing'" in nz.check_sql([crons])
    assert "edi-proxy-demo (missing)" in nz.guard_sql()


def test_a_missing_peppol_mode_is_production():
    ins = next(i for i in nz.INSERTS if i.id == "peppol-mode-insert")
    assert (ins.key, ins.value) == ("account_peppol.edi.mode", "demo")
    assert "account_peppol_proxy_state" in ins.when  # only where the module is
    crons = next(r for r in nz.CATALOGUE if r.id == "crons")
    assert "'peppol-mode', '1', 'missing'" in nz.check_sql([crons])
    assert "peppol-mode (missing)" in nz.guard_sql()


def test_a_rule_chooses_its_rows_before_it_changes_them():
    rule = next(r for r in nz.CATALOGUE if r.id == "google-calendar-settings")
    block = nz._rule_block(rule, nz.DEFAULT_LOCAL_URL)
    assert block.count(rule.where) == 1  # emptying the token must not hide the row from the next column
    assert block.index(rule.where) < block.index("UPDATE res_users_settings")


def test_queued_mail_forgets_the_server_it_named():
    rule = next(r for r in nz.CATALOGUE if r.id == "queued-mail-server")
    assert rule.table == "mail_message" and rule.sets == (("mail_server_id", "NULL"),)
    assert "m.state IN ('outgoing', 'exception')" in rule.where


def test_only_applicable_rules_are_checked():
    existing = {("ir_cron", "id"), ("ir_cron", "active"), ("ir_cron", "cron_name")}
    assert [r.id for r in nz.applicable(existing)] == ["crons"]
    assert nz.check_sql([]).endswith("WHERE false")


def test_armed_rows_are_read_and_bad_rows_skipped():
    rows = [["crons", "7", "Mail queue, Digest"], ["iap", "x", ""], ["short"], ["", "1", ""]]
    assert nz.read_armed(rows) == [nz.Armed("crons", 7, "Mail queue, Digest")]


def test_restore_gives_back_the_first_run_and_names_the_rest():
    sql = nz.restore_sql()
    assert "RAISE EXCEPTION 'no neutralisation is recorded" in sql
    assert "rec.run > first_run" in sql and "left neutralised, not in production" in sql
    assert "jsonb_populate_record" in sql
    assert f"DROP TABLE {nz.RECORD_TABLE}, {nz.RULE_TABLE}, {nz.RUN_TABLE}" in sql
    # A warning, which the quiet apply prints; and never the value in the listing.
    assert "RAISE WARNING '% production value(s) not put back" in sql
    assert "original" not in nz.not_restored_sql()


def test_what_a_restore_could_not_put_back_is_named_without_its_value(monkeypatch, capsys):
    monkeypatch.setattr(common, "psql_scalar", lambda *a: "t")
    monkeypatch.setattr(common, "psql_rows", lambda *a: [
        ["tax-es-sii", "res_company", "sii_test", "column", "1, 2"]])
    common._name_not_restored("acme", "127.0.0.1", 5432, "odoo")
    out = capsys.readouterr().out
    assert "res_company.sii_test #1, 2 (column gone)" in out and nz.NOT_RESTORED_TABLE in out
    monkeypatch.setattr(common, "psql_scalar", lambda *a: "f")
    common._name_not_restored("acme", "127.0.0.1", 5432, "odoo")
    assert "OK" in capsys.readouterr().out


def test_later_rows_are_read():
    rows = [["crons", "ir_cron", "9", "", "active"], ["bad"]]
    assert nz.read_later_rows(rows) == [nz.LaterRow("crons", "ir_cron", "9", "", "active")]


# --- the surface -------------------------------------------------------------------

import pytest  # noqa: E402

from odoo_dwg import cli, egress, planners  # noqa: E402
from odoo_dwg.workflows import checks, common  # noqa: E402


def test_neutralise_captures_mail_first_and_restore_gives_it_back_last():
    plan = planners.plan_neutralise("acme_copy", "127.0.0.1", 5432, "odoo", "http://127.0.0.1:8069")
    assert egress.CAPTURE_RECORD_TABLE in plan[0].command
    assert nz.RUN_TABLE in plan[1].command
    back = planners.plan_restore_production("acme_copy", "127.0.0.1", 5432, "odoo")
    assert "no neutralisation is recorded" in back[0].command
    assert "no mail capture is recorded" in back[1].command
    assert all("-d acme_copy" in c.command and "ON_ERROR_STOP=1" in c.command
               for c in plan + back)


def test_nothing_in_the_codebase_restores_production_but_the_operator_action():
    from pathlib import Path
    # A restore that any flow reaches on its own — a driver step, the end of a
    # chain, a start script — would re-arm production on a development host.
    calls = re.compile(r"\b(plan_restore_production|neutralise\.restore_sql)\(")
    package = Path(common.__file__).resolve().parents[1]
    callers = sorted(str(p.relative_to(package)) for p in package.rglob("*.py")
                     if calls.search(p.read_text()))
    assert callers == ["planners.py", "workflows/common.py"]


def _state(*servers: tuple[str, bool]) -> egress.MailState:
    return egress.MailState(servers=tuple(
        egress.MailServer(str(i), "s", host, "25", active) for i, (host, active) in
        enumerate(servers)))


@pytest.mark.parametrize("armed, mail, expected", [
    ([], _state(), 0),                                          # no server: config fallback, a note
    ([], _state((egress.MAILPIT_SMTP_HOST, True)), 0),
    ([nz.Armed("crons", 3, "Mail queue")], _state(), 1),
    ([], _state(("smtp.client.example", True)), 1),
])
def test_the_check_exits_on_whether_anything_can_act(monkeypatch, capsys, armed, mail, expected):
    if mail.servers and mail.servers[0].host == egress.MAILPIT_SMTP_HOST:
        mail = egress.MailState(servers=(egress.MailServer(
            "1", "capture", egress.MAILPIT_SMTP_HOST, str(egress.MAILPIT_SMTP_PORT), True),))
    monkeypatch.setattr(checks, "armed_state", lambda *a: armed)
    monkeypatch.setattr(checks, "mail_state", lambda *a: mail)
    assert cli.main(["neutralise", "check", "--database", "acme_copy", "--lang", "en"]) == expected
    out = capsys.readouterr().out
    if not mail.servers:
        assert "configuration file's smtp_server" in out


def test_the_check_cannot_tell_is_not_clean(monkeypatch):
    monkeypatch.setattr(checks, "armed_state", lambda *a: None)
    monkeypatch.setattr(checks, "mail_state", lambda *a: _state())
    assert cli.main(["neutralise", "check", "--database", "acme_copy", "--lang", "en"]) == 2
    assert cli.main(["neutralise", "check", "--database", "bad;name", "--lang", "en"]) == 2


def test_restore_names_what_stays_off_and_needs_its_phrase(monkeypatch, capsys):
    monkeypatch.setattr(common, "ask_text", lambda *a, **k: "acme_copy")
    monkeypatch.setattr(common, "later_rows", lambda *a: [
        nz.LaterRow("crons", "ir_cron", "9", "sale.new_cron", "active")])
    phrases: list[str] = []
    monkeypatch.setattr(common, "confirm_with_phrase",
                        lambda label, phrase: (phrases.append(phrase), False)[1])
    planned: list = []
    monkeypatch.setattr(common, "apply_if_confirmed", lambda commands: planned.append(commands))
    common.restore_production("127.0.0.1", 5432, "odoo")
    out = capsys.readouterr().out
    assert "ir_cron #9 sale.new_cron" in out and "stay neutralised" in out
    assert phrases == ["RESTORE PRODUCTION"] and planned == []  # refused phrase: nothing planned


def test_neutralise_asks_the_url_and_its_phrase(monkeypatch):
    answers = iter(["acme_copy", "http://127.0.0.1:8070"])
    monkeypatch.setattr(common, "ask_text", lambda *a, **k: next(answers))
    monkeypatch.setattr(common, "confirm_with_phrase", lambda label, phrase: phrase == "NEUTRALISE")
    planned: list = []
    monkeypatch.setattr(common, "apply_if_confirmed", lambda commands: planned.append(commands))
    common.neutralise_database("127.0.0.1", 5432, "odoo")
    assert len(planned) == 1 and "http://127.0.0.1:8070" in planned[0][1].command


def test_generation_writes_the_neutralisation_and_the_guarded_start():
    from odoo_dwg import templates
    from odoo_dwg.models import MigrationEnv
    env = MigrationEnv(source="12.0", target="18.0")
    text = "\n".join(c.command for c in planners.plan_migration_configs(env))
    for name in (templates.NEUTRALISE_FILE, templates.NEUTRAL_CHECK_FILE, "open_for_testing.sh"):
        assert str(env.root / name) in text, name
    opener = templates.render_open_for_testing_sh(env)
    assert "--max-cron-threads=0" in opener and "--http-interface=127.0.0.1" in opener
    assert opener.index(templates.NEUTRAL_CHECK_FILE) < opener.index("exec ")


def test_every_rule_declares_a_severity_as_the_spec_tables_it():
    assert set(nz.SEVERITY) == {r.id for r in (*nz.CATALOGUE, *nz.MODULE_COLUMNS)}
    assert set(nz.SEVERITY.values()) <= {"critical", "high", "medium", "low", "info"}
    for rid in ("sii-oca", "sii-odoo", "ticketbai", "edi-proxy", "payment-provider"):
        assert nz.severity(rid) == "critical", rid
    for rid in ("crons", "queued-jobs", "webhooks", "oauth", "delivery-external"):
        assert nz.severity(rid) == "high", rid
    assert nz.severity("iap") == "medium" and nz.severity("neutralised-flag") == "info"
