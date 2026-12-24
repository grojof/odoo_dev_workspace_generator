#!/usr/bin/env python3
"""Execute neutralise → check → re-apply → restore against a throwaway PostgreSQL.

The unit suite asserts the SQL's text; this runs it, on databases shaped the way
Odoo's differ across a chain — 12.0 (``payment_acquirer`` with ``environment``,
the OCA SII fields, Google tokens on ``res_users``), 14.0 (Odoo's shared Spanish
test flag, OCA TicketBAI, an EDI proxy whose mode is a missing parameter, mail
queued on a named server), 16.0 (a ``prod`` EDI parameter, calendar credentials),
17.0 (VERI*FACTU, push devices, Malaysia) and 18.0 (``payment_provider``, the
split SII/TicketBAI flags, webhooks, OAuth, cloud storage, certificates, an IAP
account with no stored service name) — and asserts what the operator depends on:

- after neutralising, the check finds nothing that can act, and the housekeeping
  crons are still active;
- the check counts every armed row, not a sample;
- a cron a module update switches back on, and one a migration step creates, are
  turned off by the next run, and the first record of production's value stays;
- what Odoo deletes (push devices, cloud storage settings) is made inert instead,
  and a parameter that is missing (14.0-16.0's EDI proxy mode) is added;
- a restore gives back production's rows column for column, leaves the cron
  production never had switched off, deletes what was inserted, and drops its
  tables; a restore on a database never neutralised refuses;
- what a migration left without a table, column or row is warned about and kept.

    python tools/verify_neutralisation.py

Needs a PostgreSQL server binary (`/usr/lib/postgresql/*/bin`). No network, no
root, and it never touches the host's cluster.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import neutralise  # noqa: E402

COMMON = """
    CREATE TABLE ir_module_module (id serial PRIMARY KEY, name varchar, latest_version varchar);
    CREATE TABLE ir_model_data (id serial PRIMARY KEY, module varchar, name varchar,
                                model varchar, res_id integer);
    CREATE TABLE ir_cron (id serial PRIMARY KEY, cron_name varchar, active boolean);
    CREATE TABLE ir_config_parameter (id serial PRIMARY KEY, key varchar, value text);
    CREATE TABLE iap_account (id serial PRIMARY KEY, service_name varchar, account_token varchar);
    CREATE TABLE mail_template (id serial PRIMARY KEY, mail_server_id integer);
    CREATE TABLE delivery_carrier (id serial PRIMARY KEY, active boolean,
                                   prod_environment boolean, delivery_type varchar);
    CREATE TABLE website (id serial PRIMARY KEY, name varchar, domain varchar,
                          cdn_activated boolean);
    INSERT INTO ir_cron (cron_name, active) VALUES
      ('Autovacuum', true), ('Mail queue', true), ('Digest', true), ('Publisher', true),
      ('Sync', true), ('Backup', true), ('Already off', false), ('Queue vacuum', true);
    INSERT INTO ir_model_data (module, name, model, res_id) VALUES
      ('base', 'autovacuum_job', 'ir.cron', 1), ('mail', 'ir_cron_mail_scheduler_action',
      'ir.cron', 2), ('queue_job', 'ir_cron_autovacuum_queue_jobs', 'ir.cron', 8);
    INSERT INTO ir_config_parameter (key, value) VALUES
      ('web.base.url', 'https://erp.client.example'), ('web.base.url.freeze', 'True'),
      ('database.uuid', '11111111-2222-3333-4444-555555555555');
    INSERT INTO iap_account (service_name, account_token) VALUES ('sms', 'abc123');
    INSERT INTO mail_template (mail_server_id) VALUES (7), (NULL);
    INSERT INTO delivery_carrier (active, prod_environment, delivery_type) VALUES
      (true, true, 'fixed'), (true, true, 'dhl');
    INSERT INTO website (name, domain, cdn_activated) VALUES ('Shop', 'shop.client.example', true);
"""

SCHEMAS: dict[str, str] = {
    "12.0-era": COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '12.0.1.3');
        CREATE TABLE queue_job (id serial PRIMARY KEY, name varchar, state varchar);
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar, sii_enabled boolean,
                                  sii_test boolean);
        CREATE TABLE payment_acquirer (id serial PRIMARY KEY, provider varchar,
                                       environment varchar, website_published boolean);
        CREATE TABLE res_users (id serial PRIMARY KEY, login varchar,
                                google_calendar_rtoken varchar, google_calendar_token varchar);
        ALTER TABLE payment_acquirer ADD stripe_secret_key varchar;
        INSERT INTO queue_job (name, state) VALUES ('send invoice', 'pending'),
                                                   ('old', 'done');
        INSERT INTO res_company (name, sii_enabled, sii_test) VALUES ('ACME', true, false);
        INSERT INTO payment_acquirer (provider, environment, stripe_secret_key) VALUES
          ('stripe', 'prod', 'sk_live_1'), ('transfer', 'test', NULL);
        INSERT INTO res_users (login, google_calendar_rtoken, google_calendar_token) VALUES
          ('admin', 'r-tok', 'tok'), ('demo', NULL, NULL);
    """,
    "14.0-era": COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '14.0.1.3');
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar,
                                  l10n_es_edi_test_env boolean, tbai_enabled boolean,
                                  tbai_test_enabled boolean, verifactu_test boolean);
        CREATE TABLE account_edi_proxy_client_user (id serial PRIMARY KEY, proxy_type varchar);
        CREATE TABLE res_users (id serial PRIMARY KEY, login varchar,
                                google_calendar_rtoken varchar, google_calendar_token varchar,
                                microsoft_calendar_token varchar, microsoft_calendar_rtoken varchar);
        CREATE TABLE mail_message (id serial PRIMARY KEY, mail_server_id integer);
        CREATE TABLE mail_mail (id serial PRIMARY KEY, mail_message_id integer, state varchar);
        INSERT INTO res_company (name, l10n_es_edi_test_env, tbai_enabled, tbai_test_enabled,
                                 verifactu_test) VALUES
          ('ACME', false, true, false, false), ('Off', false, false, false, NULL);
        INSERT INTO account_edi_proxy_client_user (proxy_type) VALUES ('l10n_it_edi');
        INSERT INTO res_users (login, google_calendar_rtoken, microsoft_calendar_token) VALUES
          ('admin', 'r-tok', 'ms-tok');
        INSERT INTO mail_message (mail_server_id) VALUES (3), (3), (3), (NULL);
        INSERT INTO mail_mail (mail_message_id, state) VALUES
          (1, 'outgoing'), (2, 'sent'), (3, 'exception'), (4, 'outgoing');
    """,
    "16.0-era": COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '16.0.1.3');
        INSERT INTO ir_config_parameter (key, value) VALUES
          ('account_edi_proxy_client.demo', 'prod');
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar,
                                  l10n_es_edi_test_env boolean);
        CREATE TABLE account_edi_proxy_client_user (id serial PRIMARY KEY, proxy_type varchar);
        CREATE TABLE res_users (id serial PRIMARY KEY, login varchar,
                                microsoft_calendar_token varchar, microsoft_calendar_rtoken varchar,
                                microsoft_synchronization_stopped boolean);
        CREATE TABLE google_calendar_credentials (id serial PRIMARY KEY, calendar_rtoken varchar,
                                                  calendar_token varchar,
                                                  synchronization_stopped boolean);
        INSERT INTO res_company (name, l10n_es_edi_test_env) VALUES ('ACME', false);
        INSERT INTO account_edi_proxy_client_user (proxy_type) VALUES ('l10n_it_edi');
        INSERT INTO res_users (login, microsoft_calendar_token, microsoft_synchronization_stopped)
          VALUES ('admin', 'ms-tok', false), ('demo', NULL, NULL);
        INSERT INTO google_calendar_credentials (calendar_rtoken, calendar_token,
                                                 synchronization_stopped) VALUES
          ('r-tok', 'tok', false), (NULL, NULL, false);
    """,
    "17.0-era": COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '17.0.1.3');
        INSERT INTO ir_config_parameter (key, value) VALUES
          ('mail.web_push_vapid_private_key', 'priv'), ('mail.web_push_vapid_public_key', 'pub'),
          ('mail.sfu_server_key', 'sfu');
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar,
                                  l10n_es_edi_test_env boolean,
                                  l10n_es_edi_verifactu_test_environment boolean,
                                  l10n_my_edi_mode varchar, account_peppol_proxy_state varchar);
        CREATE TABLE account_edi_proxy_client_user (id serial PRIMARY KEY, proxy_type varchar,
                                                    edi_mode varchar, active boolean);
        CREATE TABLE microsoft_calendar_credentials (id serial PRIMARY KEY,
                                                     calendar_sync_token varchar,
                                                     synchronization_stopped boolean);
        CREATE TABLE mail_partner_device (id serial PRIMARY KEY, endpoint varchar);
        INSERT INTO res_company (name, l10n_es_edi_test_env,
                                 l10n_es_edi_verifactu_test_environment, l10n_my_edi_mode) VALUES
          ('ACME', false, false, 'prod');
        INSERT INTO account_edi_proxy_client_user (proxy_type, edi_mode, active) VALUES
          ('peppol', 'prod', true), ('l10n_my_edi', 'prod', true);
        INSERT INTO microsoft_calendar_credentials (calendar_sync_token, synchronization_stopped)
          VALUES ('sync', false);
        INSERT INTO mail_partner_device (endpoint) VALUES ('https://push.example/abc');
    """,
    "18.0-era": COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '18.0.1.3');
        INSERT INTO ir_config_parameter (key, value) VALUES
          ('cloud_storage_provider', 'azure'), ('cloud_storage_azure_client_secret', 's3cret'),
          ('cloud_storage_google_account_info', '{}');
        -- 18.0's service_name is not stored; a dropped column is not a column.
        ALTER TABLE iap_account DROP COLUMN service_name;
        INSERT INTO iap_account (account_token) VALUES (repeat('x', 40));
        CREATE TABLE certificate_certificate (id serial PRIMARY KEY, name varchar,
                                              pkcs12_password varchar);
        CREATE TABLE certificate_key (id serial PRIMARY KEY, name varchar, password varchar);
        CREATE TABLE mail_push_device (id serial PRIMARY KEY, endpoint varchar);
        INSERT INTO certificate_certificate (name, pkcs12_password) VALUES ('FNMT', 'p12');
        INSERT INTO certificate_key (name, password) VALUES ('key', 'kp');
        INSERT INTO mail_push_device (endpoint) VALUES ('https://push.example/abc');
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar, sii_enabled boolean,
                                  sii_test boolean, l10n_es_sii_test_env boolean,
                                  l10n_es_tbai_test_env boolean,
                                  l10n_es_edi_verifactu_test_environment boolean,
                                  verifactu_test boolean, l10n_gr_edi_test_env boolean,
                                  l10n_my_edi_mode varchar, sms_twilio_auth_token varchar);
        CREATE TABLE payment_provider (id serial PRIMARY KEY, code varchar, state varchar);
        CREATE TABLE auth_oauth_provider (id serial PRIMARY KEY, enabled boolean);
        CREATE TABLE ir_act_server (id serial PRIMARY KEY, name varchar, state varchar,
                                    webhook_url varchar);
        CREATE TABLE account_edi_proxy_client_user (id serial PRIMARY KEY, proxy_type varchar,
                                                    edi_mode varchar, active boolean);
        INSERT INTO res_company (name, sii_enabled, sii_test, l10n_es_sii_test_env,
                                 l10n_es_tbai_test_env, l10n_es_edi_verifactu_test_environment,
                                 verifactu_test, l10n_gr_edi_test_env, l10n_my_edi_mode,
                                 sms_twilio_auth_token) VALUES
          ('ACME', true, false, false, false, false, false, false, 'prod', 'tw');
        INSERT INTO payment_provider (code, state) VALUES ('stripe', 'enabled'),
                                                          ('demo', 'test');
        INSERT INTO auth_oauth_provider (enabled) VALUES (true);
        INSERT INTO ir_act_server (name, state, webhook_url) VALUES
          ('Notify ERP', 'webhook', 'https://hooks.client.example/x'), ('Code', 'code', NULL);
        INSERT INTO account_edi_proxy_client_user (proxy_type, edi_mode, active) VALUES
          ('peppol', 'prod', true), ('l10n_my_edi', 'prod', true), ('l10n_gr_edi', 'prod', true);
    """,
}

SCHEMAS["20.0-era"] = COMMON + """
        INSERT INTO ir_module_module (name, latest_version) VALUES ('base', '20.0.1.3');
        CREATE TABLE payment_provider (id serial PRIMARY KEY, code varchar, is_live boolean,
                                       redsys_secret_key varchar, stripe_secret_key varchar);
        INSERT INTO payment_provider (code, is_live, redsys_secret_key, stripe_secret_key) VALUES
          ('redsys', true, 'rk', NULL), ('stripe', false, NULL, 'sk_live_1'), ('demo', false, '', NULL);
        CREATE TABLE pos_payment_method (id serial PRIMARY KEY, name jsonb, adyen_api_key varchar,
                                         adyen_test_mode boolean, worldline_api_key varchar,
                                         worldline_test_mode boolean, cashdro_ip varchar);
        INSERT INTO pos_payment_method (name, adyen_api_key, adyen_test_mode, worldline_api_key, cashdro_ip) VALUES
          ('{"en_US": "Card"}', 'ak', false, NULL, NULL), ('{"en_US": "Cash"}', NULL, NULL, NULL, '192.0.2.7'),
          ('{"en_US": "Bank"}', NULL, NULL, 'wk', NULL), ('{"en_US": "Customer account"}', NULL, NULL, NULL, NULL);
        CREATE TABLE res_company (id serial PRIMARY KEY, name varchar, gelato_api_key varchar,
                                  gelato_webhook_secret varchar);
        INSERT INTO res_company (name, gelato_api_key) VALUES ('ACME', 'gk'), ('Off', NULL);
"""
# After Odoo Online's intermediate version, and after a version nobody has read yet.
UNREAD = ("saas~20.2.1.3", "21.0.1.3")

#: Per era, the rules its fixture arms: each must be seen, and then be quiet.
EXPECTED: dict[str, set[str]] = {
    "12.0-era": {"payment-acquirer-credentials", "sii-oca", "google-calendar-users", "queued-jobs"},
    "14.0-era": {"spain-edi-odoo", "ticketbai-oca", "verifactu-oca", "edi-proxy-demo",
                 "google-calendar-users", "microsoft-calendar-users", "queued-mail-server"},
    "16.0-era": {"spain-edi-odoo", "edi-proxy-demo", "microsoft-calendar-users",
                 "microsoft-calendar-stopped", "google-calendar-credentials"},
    "17.0-era": {"spain-edi-odoo", "verifactu-odoo", "my-edi-mode", "edi-proxy", "edi-proxy-my-gr",
                 "microsoft-calendar-credentials", "push-devices-17", "web-push-keys", "peppol-mode"},
    "18.0-era": {"sii-odoo", "ticketbai", "verifactu-odoo", "verifactu-oca", "gr-edi",
                 "my-edi-mode", "edi-proxy", "edi-proxy-my-gr", "cloud-storage",
                 "certificate-password", "certificate-key-password", "sms-twilio", "push-devices",
                 "iap"},
    "20.0-era": {"payment-provider-live", "payment-credentials", "pos-terminals", "gelato"},
}

#: After neutralising, per era, a query and the value it must return.
AFTER: dict[str, list[tuple[str, str]]] = {
    "20.0-era": [
        ("SELECT string_agg(concat_ws('/', code, redsys_secret_key, stripe_secret_key), ',' ORDER BY id) "
         "FROM payment_provider", "redsys/dummy,stripe/dummy,demo/"),
        # Only the methods with a terminal change.
        ("SELECT string_agg(concat_ws('/', adyen_test_mode, worldline_test_mode, cashdro_ip), ',' ORDER BY id) "
         "FROM pos_payment_method", "t,0.0.0.0,t,"),
    ],
    "14.0-era": [
        ("SELECT value FROM ir_config_parameter WHERE key = 'account_edi_proxy_client.demo'",
         "true"),
        # Only mail still to be sent forgets its server; what was sent keeps it.
        ("SELECT string_agg(coalesce(mail_server_id::text, '-'), ',' ORDER BY id) "
         "FROM mail_message", "-,3,-,-"),
        ("SELECT string_agg(tbai_test_enabled::text, ',' ORDER BY id) FROM res_company",
         "true,false"),
    ],
    "16.0-era": [
        ("SELECT string_agg(synchronization_stopped::text, ',' ORDER BY id) "
         "FROM google_calendar_credentials", "true,false"),
        ("SELECT value FROM ir_config_parameter WHERE key = 'account_edi_proxy_client.demo'",
         "true"),
    ],
    "17.0-era": [
        ("SELECT endpoint FROM mail_partner_device", neutralise.PUSH_SINK),
        # Missing means production; and a synchronisation stops with its token gone.
        ("SELECT value FROM ir_config_parameter WHERE key = 'account_peppol.edi.mode'", "demo"),
        ("SELECT synchronization_stopped::text FROM microsoft_calendar_credentials", "true"),
        ("SELECT string_agg(value, ',' ORDER BY id) FROM ir_config_parameter "
         "WHERE key LIKE 'mail.%'", ",,"),
        ("SELECT count(*) FROM ir_config_parameter WHERE key = 'account_edi_proxy_client.demo'",
         "0"),
    ],
    "18.0-era": [
        # A short token keeps its prefix; a long one is replaced whole, as 17.0+ do.
        ("SELECT string_agg(account_token, ',' ORDER BY id) FROM iap_account",
         "abc123+disabled,dummy_value+disabled"),
        ("SELECT endpoint FROM mail_push_device", neutralise.PUSH_SINK),
        ("SELECT string_agg(active::text, ',' ORDER BY id) FROM account_edi_proxy_client_user",
         "true,false,false"),
        ("SELECT pkcs12_password FROM certificate_certificate", "dummy"),
    ],
}

def _snapshot(cluster: Cluster, db: str, tables: list[str]) -> dict[str, str]:
    return {table: cluster.value(
        f"SELECT coalesce(string_agg(to_jsonb(t)::text, E'\\n' ORDER BY t.id), '') "
        f"FROM {table} t", db) for table in tables}


def _armed(cluster: Cluster, db: str) -> dict[str, int]:
    existing = {tuple(line.split("\t")) for line in
                cluster.value(neutralise.columns_sql(), db).splitlines() if line}
    rules = neutralise.applicable(existing)
    rows = [line.split("\t") for line in
            cluster.value(neutralise.check_sql(rules), db).splitlines() if line]
    return {armed.rule: armed.count for armed in neutralise.read_armed(rows)}


def main() -> int:
    bindir = _bindir()
    if bindir is None:
        print("No PostgreSQL server binaries found under /usr/lib/postgresql.")
        return 1
    failures: list[str] = []

    def check(label: str, condition: bool, detail: object = "") -> None:
        print(f"{'ok  ' if condition else 'FAIL'}  {label}")
        if not condition:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory(prefix="odwg-neutral-") as tmp:
        cluster = Cluster(Path(tmp), bindir)
        cluster.start()
        try:
            for index, (label, schema) in enumerate(SCHEMAS.items()):
                db = f"probe{index}"
                cluster.sql(f"CREATE DATABASE {db}")
                if (setup := cluster.sql(schema, db)).returncode != 0:
                    raise SystemExit(f"fixture failed: {setup.stderr.strip()}")
                tables = [t for t in cluster.value(
                    "SELECT string_agg(tablename, ' ' ORDER BY tablename) FROM pg_tables "
                    "WHERE schemaname = 'public'", db).split() if t != "ir_module_module"]
                before = _snapshot(cluster, db, tables)

                armed = _armed(cluster, db)
                check(f"{label}: the check sees a production copy as armed",
                      armed.get("crons") == 5 and "base-url" in armed, armed)
                check(f"{label}: the check sees every rule the fixture arms",
                      EXPECTED.get(label, set()) <= set(armed),
                      EXPECTED.get(label, set()) - set(armed))
                guard = cluster.sql(neutralise.guard_sql(), db)
                check(f"{label}: the scripts' guard refuses a production copy, naming it",
                      guard.returncode != 0 and "crons (5)" in guard.stderr, guard.stderr.strip())

                refused = cluster.sql(neutralise.restore_sql(), db)
                check(f"{label}: restore refuses a database never neutralised",
                      refused.returncode != 0 and "no neutralisation" in refused.stderr,
                      refused.stderr.strip())

                applied = cluster.sql(neutralise.apply_sql(), db)
                check(f"{label}: neutralise runs", applied.returncode == 0, applied.stderr.strip())
                check(f"{label}: nothing can act afterwards", _armed(cluster, db) == {},
                      _armed(cluster, db))
                guard = cluster.sql(neutralise.guard_sql(), db)
                check(f"{label}: the scripts' guard lets a neutralised copy through",
                      guard.returncode == 0, guard.stderr.strip())
                check(f"{label}: housekeeping crons stay active",
                      cluster.value("SELECT string_agg(id::text, ',' ORDER BY id) FROM ir_cron "
                                    "WHERE active", db) == "1,8")
                uuid = cluster.value("SELECT value FROM ir_config_parameter WHERE key = "
                                     "'database.uuid'", db)
                check(f"{label}: the copy has its own uuid",
                      uuid != "11111111-2222-3333-4444-555555555555" and len(uuid) == 36, uuid)
                check(f"{label}: links point at the local instance",
                      cluster.value("SELECT value FROM ir_config_parameter WHERE key = "
                                    "'web.base.url'", db) == neutralise.DEFAULT_LOCAL_URL)
                for query, expected in AFTER.get(label, []):
                    got = cluster.value(query, db)
                    check(f"{label}: {query[:70]}… = {expected!r}", got == expected, got)

                for version in UNREAD if label == "20.0-era" else ():
                    known = cluster.value("SELECT latest_version FROM ir_module_module WHERE name = 'base'", db)
                    cluster.value(f"UPDATE ir_module_module SET latest_version = '{version}'; SELECT 1", db)
                    check(f"a neutralised copy of {version}, which the catalogue does not know, is not called clean",
                          _armed(cluster, db) == {neutralise.UNREAD_VERSION: 1}
                          and neutralise.UNREAD_VERSION in cluster.sql(neutralise.guard_sql(), db).stderr,
                          _armed(cluster, db))
                    cluster.value(f"UPDATE ir_module_module SET latest_version = '{known}'; SELECT 1", db)

                # What a module update and a migration step do on their own.
                cluster.value("UPDATE ir_cron SET active = true WHERE id = 3; "
                              "INSERT INTO ir_cron (cron_name, active) VALUES ('New in 13', true);"
                              " SELECT 1", db)
                again = cluster.sql(neutralise.apply_sql(), db)
                check(f"{label}: re-applying runs", again.returncode == 0, again.stderr.strip())
                check(f"{label}: a cron switched back on, and a new one, are off again",
                      _armed(cluster, db) == {}, _armed(cluster, db))
                check(f"{label}: re-applying kept production's first record and uuid",
                      cluster.value(f"SELECT original::text || run::text FROM "
                                    f"{neutralise.RECORD_TABLE} WHERE relation = 'ir_cron' AND "
                                    "row_id = 3", db) == "true1"
                      and cluster.value("SELECT value FROM ir_config_parameter WHERE key = "
                                        "'database.uuid'", db) == uuid)

                restored = cluster.sql(neutralise.restore_sql(), db)
                check(f"{label}: restore runs", restored.returncode == 0, restored.stderr.strip())
                check(f"{label}: restore names the cron production never had",
                      "left neutralised, not in production" in restored.stderr
                      and "ir_cron row 9" in restored.stderr, restored.stderr.strip())
                after = _snapshot(cluster, db, tables)
                cron_after = after.pop("ir_cron").splitlines()
                cron_before = before.pop("ir_cron").splitlines()
                check(f"{label}: production's crons are back as they were",
                      cron_after[:8] == cron_before
                      and '"active": false' in cron_after[8], cron_after)
                check(f"{label}: every other row is back, column for column",
                      after == before, {k: (before[k], after[k]) for k in before
                                        if before[k] != after[k]})
                check(f"{label}: restore leaves no table of ours",
                      cluster.value("SELECT count(*) FROM pg_tables WHERE tablename LIKE "
                                    "'odwg_neutralisation%' OR tablename = "
                                    f"'{neutralise.NOT_RESTORED_TABLE}'", db) == "0")

            # A 12.0 copy, neutralised, migrated past 15.0 and given back: its website has a domain
            # Odoo can match, and one that already had its scheme is left as it was.
            cluster.sql("CREATE DATABASE shops")
            for part in (SCHEMAS["12.0-era"], "INSERT INTO website (name, domain) VALUES "
                         "('B', 'http://b.example'), ('C', NULL), ('D', 'd.example/')",
                         neutralise.apply_sql(), "UPDATE ir_module_module SET latest_version = "
                         "'18.0.1.3' WHERE name = 'base'", neutralise.restore_sql()):
                if (ran := cluster.sql(part, "shops")).returncode != 0:
                    raise SystemExit(f"fixture failed: {ran.stderr.strip()}")
            domains = cluster.value("SELECT string_agg(coalesce(domain, '-'), ' ' ORDER BY id) "
                                    "FROM website", "shops")
            check("a website's domain comes back as the migrated version writes it", domains ==
                  "https://shop.client.example http://b.example - https://d.example", domains)

            # 16.0 renames the table of the payment providers and keeps its rows: their keys come back, also
            # when a run after it recorded one again.
            cluster.sql("CREATE DATABASE renamed")
            for part in (SCHEMAS["12.0-era"], neutralise.apply_sql(),
                         "ALTER TABLE payment_acquirer RENAME TO payment_provider; ALTER TABLE payment_provider "
                         "RENAME provider TO code; UPDATE payment_provider SET stripe_secret_key = 'sk_other' "
                         "WHERE id = 1", neutralise.apply_sql()):
                if (setup := cluster.sql(part, "renamed")).returncode != 0:
                    raise SystemExit(f"fixture failed: {setup.stderr.strip()}")
            key = "SELECT stripe_secret_key FROM payment_provider WHERE id = 1"
            hidden = cluster.value(key, "renamed")
            restored = cluster.sql(neutralise.restore_sql(), "renamed")
            check("a payment key is given back after 16.0 renames its table", hidden == "dummy"
                  and restored.returncode == 0 and "not put back" not in restored.stderr
                  and cluster.value(key, "renamed") == "sk_live_1", restored.stderr.strip())

            # A migration drops a column, a table and a row the record names.
            cluster.sql("CREATE DATABASE moved")
            for part in (SCHEMAS["12.0-era"], neutralise.apply_sql()):
                if (setup := cluster.sql(part, "moved")).returncode != 0:
                    raise SystemExit(f"fixture failed: {setup.stderr.strip()}")
            record = ("SELECT relation || '.' || col || '#' || row_id || '=' || original FROM {} WHERE "
                      "relation IN ('payment_acquirer', 'website') OR (relation = 'ir_cron' AND row_id = 3) "
                      "ORDER BY 1")
            wanted = cluster.value(record.format(neutralise.RECORD_TABLE), "moved")
            cluster.value("DROP TABLE payment_acquirer; DELETE FROM ir_cron WHERE id = 3; "
                          "ALTER TABLE website DROP COLUMN domain, DROP COLUMN cdn_activated; SELECT 1",
                          "moved")
            restored = cluster.sql(neutralise.restore_sql(), "moved")
            cron = "SELECT active::text FROM ir_cron WHERE id = 2"
            check("what no longer has a place is warned about, and the rest is put back",
                  restored.returncode == 0 and "WARNING:" in restored.stderr
                  and "not put back" in restored.stderr and cluster.value(cron, "moved") == "true",
                  restored.stderr.strip())
            check("and kept with production's value", "ir_cron.active#3=true" in wanted
                  and "shop.client.example" in wanted
                  and cluster.value(record.format(neutralise.NOT_RESTORED_TABLE), "moved") == wanted,
                  wanted)
            listed = cluster.value(neutralise.not_restored_sql(), "moved")
            check("the listing says what is gone, not the value", "shop.client.example" not in listed
                  and {row.split("\t")[3] for row in listed.splitlines()} == {"table", "column", "row"},
                  listed)
            # The copy goes back to being tested: a new record, whose restore is its own.
            again = cluster.sql(neutralise.apply_sql(), "moved")
            armed = _armed(cluster, "moved")
            back = cluster.sql(neutralise.restore_sql(), "moved")
            kept = cluster.value(record.format(neutralise.NOT_RESTORED_TABLE), "moved")
            check("neutralising again starts a new record, whose restore loses nothing",
                  again.returncode == 0 and armed == {} and back.returncode == 0
                  and "not put back" not in back.stderr and cluster.value(cron, "moved") == "true"
                  and kept == wanted, back.stderr.strip())
        finally:
            cluster.stop()

    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("\nNeutralisation is applied, repeatable and given back exactly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
