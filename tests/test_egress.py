"""Egress control (OpenSnitch) and mail capture (Mailpit): pure builders and plans."""

from __future__ import annotations

import json
import re

from odoo_dwg import egress, planners, system, templates
from odoo_dwg.models import DB_NAME_RE, MigrationEnv, WorkspaceConfig
from odoo_dwg.provisioning import ProvisionFacts, provision_rows

RESOLVERS = ["10.255.255.254"]


def _names(rules: list[dict]) -> list[str]:
    return [egress.rule_filename(rule) for rule in rules]


# --- rules --------------------------------------------------------------------


def test_owned_rules_sort_ahead_of_every_other_rule():
    ours = _names(egress.baseline_rules(RESOLVERS))
    # The package's own, the operator's, and what the UI creates from a prompt.
    others = ["000-allow-localhost.json", "001-allow-my-tool.json",
              "allow-always-simple-usr-bin-python3.12.json", "deny-once-x.json"]
    ordered = sorted(ours + others)
    assert ordered[: len(ours)] == sorted(ours)
    assert all(name.startswith(egress.RULE_PREFIX) for name in ours)


def test_odoo_is_rejected_before_the_infrastructure_allowance():
    names = sorted(_names(egress.baseline_rules(RESOLVERS)))
    odoo = names.index("00-odwg-003-reject-odoo-external.json")
    infra = names.index("00-odwg-020-allow-dev-infrastructure.json")
    localhost = names.index("00-odwg-000-allow-localhost.json")
    assert localhost < odoo < infra


def test_rule_shapes():
    rules = {rule["name"]: rule for rule in egress.baseline_rules(RESOLVERS)}
    odoo = rules["00-odwg-003-reject-odoo-external"]
    assert odoo["action"] == "reject"
    assert odoo["operator"] == {"operand": "process.command", "data": "odoo-bin",
                                "type": "regexp", "list": [], "sensitive": False}
    for rule in rules.values():
        assert rule["precedence"] is True and rule["duration"] == "always"
        json.loads(egress.render_rule(rule))  # valid JSON


def test_infrastructure_hosts_match_what_they_should_and_nothing_else():
    rules = {rule["name"]: rule for rule in egress.baseline_rules(RESOLVERS)}
    pattern = re.compile(rules["00-odwg-020-allow-dev-infrastructure"]["operator"]["data"])
    for host in ("github.com", "cli.github.com", "objects.githubusercontent.com", "pypi.org",
                 "files.pythonhosted.org", "releases.astral.sh", "archive.ubuntu.com",
                 "es.archive.ubuntu.com", "de.archive.ubuntu.com",
                 "registry.npmjs.org"):
        assert pattern.fullmatch(host), host
    for host in ("evilgithub.com", "github.com.evil.io", "smtp.gmail.com", "api.stripe.com",
                 "example.com", "evil.es.archive.ubuntu.com", "archive.ubuntu.com.evil.io"):
        assert not pattern.fullmatch(host), host


def test_resolvers_come_from_resolv_conf_without_loopback():
    text = "# generated\nnameserver 127.0.0.53\nnameserver 10.255.255.254\nnameserver ::1\n" \
           "nameserver 10.255.255.254\nsearch lan\nnameserver 1.1.1.1\n"
    assert egress.parse_resolvers(text) == ["10.255.255.254", "1.1.1.1"]
    rules = {rule["name"]: rule for rule in egress.baseline_rules(["10.255.255.254", "1.1.1.1"])}
    addresses = next(item for item in rules["00-odwg-001-allow-dns-resolvers"]["operator"]["list"]
                     if item["operand"] == "dest.ip")
    dns = re.compile(addresses["data"])
    assert dns.fullmatch("1.1.1.1") and not dns.fullmatch("1.1.1.12")
    # With no non-loopback resolver there is no resolver rule at all.
    assert "00-odwg-001-allow-dns-resolvers" not in {r["name"] for r in egress.baseline_rules([])}


def test_no_rule_names_an_assistant():
    text = json.dumps(egress.baseline_rules(RESOLVERS)).lower()
    for word in ("claude", "anthropic", "copilot", "openai", "cursor"):
        assert word not in text


# --- daemon configuration -----------------------------------------------------


def test_hardening_script_applies_settings_and_keeps_other_keys(tmp_path):
    shipped = {"Server": {"Address": "unix:///tmp/osui.sock"}, "DefaultAction": "allow",
               "ProcMonitorMethod": "ebpf", "LogLevel": 2,
               "FwOptions": {"ConfigPath": "/etc/opensnitchd/system-fw.json", "QueueBypass": True},
               "Internal": {"GCPercent": 100, "FlushConnsOnStart": True}}
    config = tmp_path / "default-config.json"
    config.write_text(json.dumps(shipped))
    script = egress.hardening_script().replace(repr(egress.OPENSNITCH_CONFIG), repr(str(config)))
    exec(compile(script, "hardening", "exec"), {})  # the exact snippet the plan runs
    result = json.loads(config.read_text())
    assert egress.config_deviations(result) == []
    assert result["FwOptions"]["ConfigPath"] == "/etc/opensnitchd/system-fw.json"
    assert result["Internal"]["GCPercent"] == 100
    assert result["Server"]["Address"] == shipped["Server"]["Address"]
    assert result["Server"]["Loggers"] == [{"Name": "syslog", "Format": "rfc5424"}]
    # And the package defaults are exactly the deviations the check reports.
    assert len(egress.config_deviations(shipped)) == 6  # InterceptUnknown is absent here


def test_the_queue_fails_open_only_on_wsl(monkeypatch):
    """A closed WSL distribution leaves its hooks in the network the others share."""
    assert egress.hardened_settings()["FwOptions.QueueBypass"] is False
    on_wsl = egress.hardened_settings(wsl=True)
    assert on_wsl == egress.HARDENED_SETTINGS | {"FwOptions.QueueBypass": True}
    for wsl, written in ((False, '"FwOptions.QueueBypass": false'),
                         (True, '"FwOptions.QueueBypass": true')):
        assert any(written in c.command for c in planners.plan_opensnitch(RESOLVERS, wsl=wsl))
    # The check asks each host for its own value: neither passes for the other.
    config = {"FwOptions": {"QueueBypass": True}}
    assert "FwOptions.QueueBypass: True" in egress.config_deviations(config)
    assert "FwOptions.QueueBypass: True" not in egress.config_deviations(config, wsl=True)
    for release, expected in (("6.6.87.2-microsoft-standard-WSL2\n", True),
                              ("6.8.0-51-generic\n", False), (None, False)):
        monkeypatch.setattr(system, "read_text", lambda path, text=release: text)
        assert system.is_wsl() is expected


# --- plans --------------------------------------------------------------------


def test_opensnitch_plan_verifies_then_installs_stopped_then_configures():
    cmds = [c.command for c in planners.plan_opensnitch(RESOLVERS)]
    joined = "\n".join(cmds)
    for name, sha512 in egress.OPENSNITCH_PACKAGES:
        assert f"echo '{sha512}  /var/cache/odoo_dwg/opensnitch/{name}' | sha512sum -c -" in joined
    install = next(i for i, c in enumerate(cmds) if f"{planners.APT_INSTALL} /var/cache/" in c)
    verifies = [i for i, c in enumerate(cmds) if "sha512sum -c" in c]
    harden = next(i for i, c in enumerate(cmds) if c.startswith("python3 - <<'PYEOF'"))
    start = next(i for i, c in enumerate(cmds) if "systemctl restart opensnitch" in c)
    assert max(verifies) < install < harden < start
    # policy-rc.d keeps the service stopped, refuses to clobber an existing one,
    # and is removed even when the install fails.
    assert "if [ -e /usr/sbin/policy-rc.d ] && ! grep -q 'odoo_dwg:" in cmds[install]
    assert "trap 'rm -f /usr/sbin/policy-rc.d' EXIT INT TERM HUP;" in cmds[install]
    assert cmds[install].index("trap ") < cmds[install].index("printf ")
    # Only the tool's own rules are replaced.
    assert f"rm -f /etc/opensnitchd/rules/{egress.RULE_PREFIX}*.json" in cmds
    rule_writes = [c for c in cmds if c.startswith("cat > /etc/opensnitchd/rules/")]
    assert len(rule_writes) == len(egress.baseline_rules(RESOLVERS))


def test_opensnitch_plan_skips_the_install_when_the_pinned_version_is_present():
    cmds = [c.command for c in planners.plan_opensnitch(RESOLVERS, "1.8.0-1")]
    assert not any("curl" in c or "apt-get" in c for c in cmds)
    assert any("systemctl restart opensnitch" in c for c in cmds)


def test_mailpit_plan_verifies_and_runs_on_loopback():
    cmds = [c.command for c in planners.plan_mailpit()]
    joined = "\n".join(cmds)
    assert f"echo '{egress.MAILPIT_SHA256}  /var/cache/odoo_dwg/mailpit/mailpit-linux-amd64.tar.gz'" in joined
    assert "sha256sum -c -" in joined
    unit = egress.render_mailpit_unit()
    assert "--smtp 127.0.0.1:1025 --listen 127.0.0.1:8025" in unit
    assert "DynamicUser=yes" in unit and "StateDirectory=mailpit" in unit
    # Already at the pinned version: unit and restart only.
    again = [c.command for c in planners.plan_mailpit(egress.MAILPIT_VERSION)]
    assert not any("curl" in c for c in again)


def test_mail_capture_moves_no_value_of_the_client_s():
    sql = egress.mail_capture_sql()
    # What tools/verify_mail_capture.py proves by running; here so a rewrite that
    # goes back to overwriting is caught without a PostgreSQL.
    assert "UPDATE ir_mail_server SET smtp_host" not in sql
    assert "smtp_pass = " not in sql
    assert "jsonb_populate_record(NULL::ir_mail_server" in sql  # cloned, not written
    assert "to_regclass('fetchmail_server')" in sql  # absent without its module


def test_capturing_twice_does_not_switch_off_its_own_server():
    sql = egress.mail_capture_sql()
    deactivate = sql[sql.index("UPDATE ir_mail_server SET active = false") :]
    deactivate = deactivate[: deactivate.index(";")]
    # Without this exclusion a second capture leaves the database mailing nowhere.
    assert "role = 'added'" in deactivate and "NOT IN" in deactivate


def test_restore_refuses_a_database_it_never_captured():
    sql = egress.mail_restore_sql()
    assert "RAISE EXCEPTION 'no mail capture is recorded" in sql
    # Only what capture recorded, or a server the client had switched off comes back on.
    reactivate = sql[sql.index("UPDATE ir_mail_server SET active = true") :]
    assert "role = 'deactivated'" in reactivate[: reactivate.index(";")]
    assert f"DROP TABLE {egress.CAPTURE_RECORD_TABLE}" in sql


def test_the_state_query_names_only_the_tables_that_exist():
    # A query may not name a table the database does not have: it fails to parse.
    bare = egress.mail_state_sql(fetchmail=False, captured=False)
    assert "fetchmail_server" not in bare and egress.CAPTURE_RECORD_TABLE not in bare
    full = egress.mail_state_sql(fetchmail=True, captured=True)
    assert "fetchmail_server" in full and egress.CAPTURE_RECORD_TABLE in full


def test_reading_the_state_tells_capture_from_no_server_at_all():
    escaping = egress.read_mail_state([
        ["server", "1", "Client SMTP", "smtp.client.example", "587", "true"],
    ])
    assert escaping.escaping and not escaping.falls_back_to_config
    captured = egress.read_mail_state([
        ["server", "1", "Client SMTP", "smtp.client.example", "587", "false"],
        ["server", "3", "Mailpit", egress.MAILPIT_SMTP_HOST, str(egress.MAILPIT_SMTP_PORT), "true"],
        ["record", "1", "ir_mail_server", "deactivated", "", ""],
    ])
    assert not captured.escaping and captured.captured and captured.deactivated == 1
    # Captured is not the same as having no server: the second falls back to the
    # configuration file, which this does not get to assume points at the capture.
    assert not captured.falls_back_to_config
    empty = egress.read_mail_state([["record", "1", "ir_mail_server", "deactivated", "", ""]])
    assert empty.falls_back_to_config and not empty.escaping


def test_a_boolean_arrives_as_the_word_not_the_letter():
    # `active::text` is 'true'; the 't' an operator sees is psql displaying an
    # uncast boolean. Reading it as 't' reported every database as having no
    # active server.
    assert egress.read_mail_state(
        [["server", "1", "Client SMTP", "smtp.client.example", "587", "t"]]
    ).falls_back_to_config


def test_the_mail_plans_quote_what_the_operator_named():
    for plan in (planners.plan_mail_capture, planners.plan_mail_restore):
        cmd = plan("acme-copy.2026", "127.0.0.1", 5432, "odoo")[0].command
        # -X, like every psql this tool runs: `~/.psqlrc` can hold a `\c otherdb`.
        # -w: fail rather than prompt when the host is not on trust auth.
        assert cmd.startswith(
            "psql -X -w -h 127.0.0.1 -p 5432 -U odoo -d acme-copy.2026 -v ON_ERROR_STOP=1 -c '"
        )


def test_database_names_follow_odoo():
    for name in ("acme", "acme_copy", "acme-2026.09", "A1"):
        assert DB_NAME_RE.fullmatch(name)
    for name in ("", "a", "-acme", "acme copy", "acme;drop", "acme'x"):
        assert not DB_NAME_RE.fullmatch(name)


# --- generated configs and the readiness report ---------------------------------


def test_generated_configs_send_mail_to_the_capture():
    cfg = WorkspaceConfig(name="acme", versions=["18.0"])
    cfg.normalize_defaults()
    for conf in (templates.render_odoo_conf(cfg, "18.0"),
                 templates.render_migration_conf(MigrationEnv(source="16.0", target="17.0"), "17.0")):
        assert "smtp_server = 127.0.0.1\nsmtp_port = 1025\n" in conf


def _facts(**kw) -> ProvisionFacts:
    return ProvisionFacts(os_id="ubuntu", os_version_id="24.04", **kw)


def _row(facts: ProvisionFacts, label_start: str) -> tuple[str, str]:
    for state, label, detail in provision_rows(facts):
        if label.startswith(label_start):
            return state, detail
    raise AssertionError(label_start)


def test_readiness_rows_for_egress_and_mail():
    assert _row(_facts(), "Outbound firewall")[0] == "INFO"
    assert _row(_facts(), "Mail capture")[0] == "INFO"
    hardened = _facts(opensnitch_version="1.8.0-1", opensnitch_active=True)
    assert _row(hardened, "Outbound firewall") == ("OK", "1.8.0-1 running, hardened (default deny)")
    softened = _facts(opensnitch_version="1.8.0-1", opensnitch_active=True,
                      opensnitch_deviations=["DefaultAction: 'allow'"])
    state, detail = _row(softened, "Outbound firewall")
    assert state == "WARN" and "DefaultAction: 'allow'" in detail
    stopped = _facts(opensnitch_version="1.8.0-1", opensnitch_active=False)
    assert _row(stopped, "Outbound firewall")[0] == "WARN"
    assert _row(_facts(mailpit_version=egress.MAILPIT_VERSION, mailpit_active=True), "Mail capture")[0] == "OK"
    assert _row(_facts(mailpit_version="99.0.0", mailpit_active=True), "Mail capture")[0] == "OK"
    # 1.9.0 is older than 1.35.1: numbers, not text.
    for old in ("1.31.2", "1.9.0"):
        state, detail = _row(_facts(mailpit_version=old, mailpit_active=True), "Mail capture")
        assert state == "WARN" and egress.MAILPIT_VERSION in detail


# --- turning off and uninstalling ---------------------------------------------


def test_switches_persist_across_restarts():
    assert [c.command for c in planners.plan_service_switch("opensnitch", on=False)] == [
        "systemctl disable --now opensnitch"]
    assert [c.command for c in planners.plan_service_switch("mailpit", on=True)] == [
        "systemctl enable --now mailpit"]


def test_opensnitch_uninstall_keeps_the_operators_rules():
    cmds = [c.command for c in planners.plan_opensnitch_uninstall()]
    assert cmds[0] == "systemctl disable --now opensnitch"
    assert cmds[1] == f"rm -f /etc/opensnitchd/rules/{egress.RULE_PREFIX}*.json"
    assert cmds[2] == f"{planners.APT_PURGE} --autoremove opensnitch python3-opensnitch-ui"
    assert cmds[3] == "modprobe -r nft_queue nfnetlink_queue 2>/dev/null || true"
    assert not any("rm -rf /etc/opensnitchd" in c for c in cmds)


def test_mailpit_uninstall_removes_unit_binary_and_mail():
    joined = "\n".join(c.command for c in planners.plan_mailpit_uninstall())
    assert "systemctl disable --now mailpit" in joined
    assert "rm -f /etc/systemd/system/mailpit.service && systemctl daemon-reload" in joined
    assert "rm -f /usr/local/bin/mailpit" in joined
    assert "rm -rf /var/lib/mailpit /var/lib/private/mailpit" in joined


def test_root_downloads_land_in_a_root_owned_directory():
    """Never a predictable /tmp path: a local user could own it and swap a file
    between its checksum and its install."""
    for cmds in ([c.command for c in planners.plan_opensnitch(RESOLVERS)],
                 [c.command for c in planners.plan_mailpit()],
                 [c.command for c in planners.plan_wkhtmltopdf(18, "noble")]):
        downloads = [c for c in cmds if "curl -fSL -o " in c]
        assert downloads and all("/var/cache/odoo_dwg/" in c for c in downloads), cmds
        assert not any("/tmp/" in c for c in cmds), cmds
        assert any("mkdir -m 700 -p /var/cache/odoo_dwg" in c for c in cmds), cmds


def test_the_dns_rule_is_limited_to_the_dns_port():
    rule = {r["name"]: r for r in egress.baseline_rules(["10.255.255.254"])}[
        "00-odwg-001-allow-dns-resolvers"]
    assert rule["operator"]["type"] == "list"  # every item must match
    operands = {item["operand"]: item["data"] for item in rule["operator"]["list"]}
    assert operands["dest.port"] == "53"
    assert "10\\.255\\.255\\.254" in operands["dest.ip"]


def test_loopback_trust_covers_only_the_development_role():
    """A blanket loopback trust would let any local user connect as postgres."""
    hba = next(c.command for c in planners.plan_postgresql("odoo") if "PGHBA=" in c.command)
    assert "host    all             odoo" in hba and "trust" in hba
    # Any blanket trust this tool wrote before is put back to a password method.
    # Anchored on the method, not on a list of addresses: `all`, `0.0.0.0/0` and
    # `127.0.0.0/8` all contain loopback without naming it.
    assert planners.BLANKET_TRUST_RULE in hba
    # …and on every connection type pg_hba has, not only host/hostnossl: the
    # supported host runs with ssl = on, so `hostssl` is the record consulted.
    assert "host[a-z]*" in planners.BLANKET_TRUST_RULE
    # …on any database, and the role field read as the comma list it may be:
    # PostgreSQL matches the keyword anywhere in `all,bob`. It stays unquoted,
    # since `"all"` is a role of that name and does not match a connection.
    assert planners._ROLE_LIST_WITH_ALL in planners.BLANKET_TRUST_RULE
    # The backreference has to follow the pattern's own groups: \1 is everything up
    # to the method, and the trailing group is the last one the pattern opens.
    groups = re.compile(planners.BLANKET_TRUST_RULE.replace("[[:space:]]", r"\s")).groups
    assert groups == 5
    assert f"scram-sha-256\\{groups}" in hba
    # A rule this step cannot read field by field is refused, not skipped: the
    # check sees such a rule through the server and would keep reporting it.
    assert "database field is quoted" in hba
    refusals = [line for line in hba.splitlines() if "grep -q" in line]
    assert any('host[a-z]*[[:space:]]+"' in line for line in refusals), refusals
    # `@file` names roles from a file the server expands and this step cannot see.
    assert any("[[:space:],])?@" in line for line in refusals), refusals
    assert "from a file (@…)" in hba
    # A list continued after a blank is one list to the server, two fields here.
    assert any("[^#]*,[[:space:]]" in line for line in refusals), refusals

    assert "line continuations" in hba and "include directive" in hba
    # The role's line is inserted before the first host rule of any kind, never
    # after one that would match the same connection first.
    assert planners.ANY_HOST_RULE in hba
    # The line is added when it is not *reached* — present but shadowed by an
    # earlier rule for every role is not good enough (first match wins).
    assert "if ! awk " in hba
    assert "is missing or is shadowed by an earlier rule" in hba
    # Whatever the file looks like, the step either ends with the role's trust line
    # in place or fails: a silent no-op would leave the role unable to connect.
    assert hba.rstrip().endswith('exit 1; }')

    # Two insertion points: before the first host rule, or at the end of the file
    # — on its own line, since the file may not end with a newline.
    assert hba.count('sed -ri "0,/^[[:space:]]*host') == 1
    assert 'printf "\\n%s\\n%s\\n"' in hba
    # A file whose rules it cannot see line by line is refused, not narrowed.
    assert "continuations" in hba and "include directive" in hba


def _operands(operator: dict) -> list[dict]:
    return operator["list"] if operator["type"] == "list" else [operator]


def test_no_rule_that_could_match_odoo_precedes_its_rejection():
    """First match wins: an allow sorting earlier must be unable to match odoo-bin,
    either because it names a destination only Odoo may reach anyway (loopback) or
    because it names one specific system binary."""
    rules = sorted(egress.baseline_rules(RESOLVERS), key=lambda r: r["name"])
    reject = next(i for i, r in enumerate(rules) if r["action"] == "reject")
    assert reject > 0
    for rule in rules[:reject]:
        for operand in _operands(rule["operator"]):
            if operand["operand"] == "process.path":
                # A literal system path, never a pattern matching a user's binaries.
                assert operand["type"] == "simple", rule["name"]
                assert operand["data"].startswith("/usr/lib/systemd/"), rule["name"]
            else:
                assert operand["operand"] in ("dest.network", "dest.ip", "dest.port"), rule["name"]


def test_the_audit_lets_a_line_speak_only_when_it_reads_it_exactly():
    """The verification step consults a rule's line for one bit — was `all`
    quoted — and must keep the server's answer for any line it cannot read
    exactly as `hba.c` does. The gate comes before the question."""
    audit = next(c.command for c in planners.plan_pg_hba_trust("odoo")
                 if "pg_hba_file_rules" in c.command)
    function = audit[audit.index("names_every_role() {"):audit.index("\n}", audit.index("names_every_role() {"))]
    assert 'grep -qE "$EXACT" || return 0' in function
    assert function.index('"$EXACT"') < function.index('"$ROLEALL"')
    # And the exact shape excludes what the server reads differently.
    elem = next(line for line in audit.splitlines() if line.startswith("ELEM="))
    for excluded in ("#", "@", "\\\\", "[:space:]"):
        assert excluded in elem, excluded
