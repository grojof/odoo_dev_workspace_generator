"""Neutralising a copy of a production database, reversibly.

A copy of production is armed the moment Odoo starts on it: every cron is
overdue, a tax integration in production mode is one click from submitting real
invoices, and the copy identifies itself to Odoo's services as production.
Odoo's own ``neutralize`` exists only from 16.0, is one-way (it replaces secrets
and deletes push devices) and knows nothing of OCA modules.

This one records every value it changes — row, column, the value before, the
value set — in a table inside the database, before changing it, so production's
settings can be given back exactly. Giving them back is a separate action the
operator asks for; nothing here does it on its own.

Each rule is guarded by the existence of what it touches, so one catalogue
serves every version from 12.0 to 20.0. Where Odoo's own neutralisation deletes
(push devices, cloud storage settings), a rule writes an inert value instead:
deleted rows could not be given back. Pure: this module builds SQL; running
it is ``system``'s job, or the migration driver's.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

RECORD_TABLE = "odwg_neutralisation"
RUN_TABLE = "odwg_neutralisation_run"
RULE_TABLE = "odwg_neutralisation_rule"
#: What a restore could not put back, with production's value: the only copy left of it once the
#: record is dropped. Apart from the record, so that a later neutralisation starts a new one.
NOT_RESTORED_TABLE = "odwg_not_restored"

#: Where a neutralised database's links point unless the operator says otherwise.
DEFAULT_LOCAL_URL = "http://127.0.0.1:8069"

_ODOO_NEUTRALIZE = "odoo {} {}/data/neutralize.sql"


@dataclass(frozen=True)
class Keep:
    """A cron left active: housekeeping that sends nothing."""

    xmlid: str
    reason: str


#: Crons that stay active. Matched by external identifier, never by name: names
#: are translated and edited, and a name match would keep the wrong cron alive.
HOUSEKEEPING = (
    Keep("base.autovacuum_job",
         "Odoo's own neutralisation keeps exactly this cron (odoo 16.0-20.0 "
         "odoo/addons/base/data/neutralize.sql); it vacuums internal data and calls nothing."),
    Keep("queue_job.ir_cron_autovacuum_queue_jobs",
         "Deletes old done jobs (OCA/queue queue_job/data/queue_data.xml); runs no job and "
         "calls nothing."),
)


@dataclass(frozen=True)
class Rule:
    """Set ``sets`` on the rows of ``table`` matching ``where``, recording each value first.

    ``where`` and the values are SQL over the row alias ``t``. A rule applies
    only where its table and every column it names exist. ``once`` rules act on
    a row only the first time (a fresh ``database.uuid`` is not re-rolled on
    every run); the others are re-applied whenever a value has drifted back,
    without re-recording it, so the value recorded first stays production's.
    """

    id: str
    source: str
    table: str
    model: str
    where: str
    sets: tuple[tuple[str, str], ...]
    requires: tuple[str, ...] = ()
    label: str = ""
    once: bool = False

    @property
    def columns(self) -> tuple[str, ...]:
        # The label only names rows in the check: a table without it (18.0's
        # iap_account has no stored service_name) is still neutralised.
        return tuple(dict.fromkeys(("id", *self.requires, *(c for c, _ in self.sets))))


@dataclass(frozen=True)
class ModuleColumns:
    """Columns that many modules add to one table, each written only where it exists.

    ``sets`` holds ``(column, value, key)``: the rows whose ``key`` is not empty get ``value``. A row that does
    not use the module (its key is empty) is neither changed nor counted as something that can act."""

    id: str
    source: str
    table: str
    model: str
    sets: tuple[tuple[str, str, str], ...]
    label: str

    def as_rule(self, existing: set[tuple[str, str]]) -> Rule | None:
        """The rule for the columns a database has, given ``(table, column)`` pairs."""
        sets = tuple((c, f"CASE WHEN t.{key}::text <> '' THEN {_lit(value)} ELSE t.{c} END")
                     for c, value, key in self.sets if {(self.table, c), (self.table, key)} <= existing)
        return Rule(self.id, self.source, self.table, self.model, "true", sets, label=self.label) if sets else None


@dataclass(frozen=True)
class Insert:
    """A row added when absent (``database.is_neutralized``), recorded so restore deletes it.

    ``when`` (SQL naming no table that may be missing) limits it to the versions
    that read the parameter."""

    id: str
    source: str
    key: str
    value: str
    when: str = ""


def _keep_ids() -> str:
    pairs = ", ".join(f"('{k.xmlid.split('.')[0]}', '{k.xmlid.split('.')[1]}')" for k in HOUSEKEEPING)
    return (f"t.id NOT IN (SELECT res_id FROM ir_model_data WHERE model = 'ir.cron' "
            f"AND (module, name) IN ({pairs}))")


def _param(key: str) -> str:
    return f"t.key = '{key}'"


def _params(*keys: str) -> str:
    return "t.key IN (" + ", ".join(f"'{k}'" for k in keys) + ")"


_OCA_ES = "OCA/l10n-spain {} {}"

#: 14.0-16.0's EDI proxy reads its mode from a parameter, absent meaning production
#: (account_edi_proxy_client/models/account_edi_proxy_user.py ``_get_demo_state``);
#: 17.0 has an ``edi_mode`` column instead.
EDI_DEMO_PARAM = "account_edi_proxy_client.demo"
EDI_PARAM_ERA = (
    "to_regclass('account_edi_proxy_client_user') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM "
    "pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace s ON s.oid = "
    "c.relnamespace WHERE s.nspname = current_schema() AND c.relname = "
    "'account_edi_proxy_client_user' AND a.attname = 'edi_mode' AND NOT a.attisdropped)"
)
#: Peppol reads its mode from a parameter too, absent meaning production
#: (account_peppol/models/res_company.py ``_get_peppol_edi_mode``, 17.0-20.0). A company with no
#: proxy user yet would register for real.
PEPPOL_MODE_PARAM = "account_peppol.edi.mode"
PEPPOL_INSTALLED = (
    "EXISTS (SELECT 1 FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace s "
    "ON s.oid = c.relnamespace WHERE s.nspname = current_schema() AND c.relname = 'res_company' "
    "AND a.attname = 'account_peppol_proxy_state' AND NOT a.attisdropped)"
)
#: A host that never resolves (RFC 6761): a push sent there goes nowhere.
PUSH_SINK = "https://neutralised.invalid/"


#: What a copy must not do, and where each rule comes from.
CATALOGUE: tuple[Rule, ...] = (
    Rule("crons", _ODOO_NEUTRALIZE.format("16.0-20.0", "odoo/addons/base") + " (made reversible)",
         "ir_cron", "ir.cron", f"t.active AND {_keep_ids()}", (("active", "false"),),
         label="cron_name"),
    Rule("queued-jobs", "OCA/queue 12.0 queue_job/job.py:20-24 (pending, enqueued and started "
         "are what the job runner executes; held as failed, which it never picks up)",
         "queue_job", "queue.job", "t.state IN ('pending', 'enqueued', 'started', "
         "'wait_dependencies')", (("state", "'failed'"),), label="name"),
    Rule("sii-oca", "OCA/l10n-spain 12.0 l10n_es_aeat_sii/models/res_company.py:15-16; 13.0 and "
         "18.0 l10n_es_aeat_sii_oca/models/res_company.py:17-18",
         "res_company", "res.company", "t.sii_enabled OR NOT coalesce(t.sii_test, false)",
         (("sii_enabled", "false"), ("sii_test", "true")), label="name"),
    Rule("spain-edi-odoo", _ODOO_NEUTRALIZE.format("16.0-17.0", "addons/l10n_es_edi_sii")
         + "; odoo 14.0-15.0 addons/l10n_es_edi_sii/models/res_company.py (TicketBAI shares the "
         "field until 17.0)",
         "res_company", "res.company", "NOT coalesce(t.l10n_es_edi_test_env, false)",
         (("l10n_es_edi_test_env", "true"),), label="name"),
    Rule("sii-odoo", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/l10n_es_edi_sii"),
         "res_company", "res.company", "NOT coalesce(t.l10n_es_sii_test_env, false)",
         (("l10n_es_sii_test_env", "true"),), label="name"),
    Rule("ticketbai", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/l10n_es_edi_tbai"),
         "res_company", "res.company", "NOT coalesce(t.l10n_es_tbai_test_env, false)",
         (("l10n_es_tbai_test_env", "true"),), label="name"),
    Rule("verifactu-odoo", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/l10n_es_edi_verifactu"),
         "res_company", "res.company", "NOT coalesce(t.l10n_es_edi_verifactu_test_environment, false)",
         (("l10n_es_edi_verifactu_test_environment", "true"),), label="name"),
    Rule("verifactu-oca", _OCA_ES.format("14.0, 15.0, 16.0, 17.0, 18.0",
                                         "l10n_es_verifactu_oca/models/res_company.py"),
         "res_company", "res.company", "NOT coalesce(t.verifactu_test, false)",
         (("verifactu_test", "true"),), label="name"),
    Rule("ticketbai-oca", _OCA_ES.format("13.0, 14.0, 15.0, 16.0",
                                         "l10n_es_ticketbai_api/models/res_company.py"),
         "res_company", "res.company", "t.tbai_enabled AND NOT coalesce(t.tbai_test_enabled, false)",
         (("tbai_test_enabled", "true"),), requires=("tbai_enabled",), label="name"),
    Rule("edi-proxy-demo", _ODOO_NEUTRALIZE.format("16.0", "addons/account_edi_proxy_client")
         + "; odoo 14.0-15.0 addons/account_edi_proxy_client/models/account_edi_proxy_user.py",
         "ir_config_parameter", "ir.config_parameter",
         f"{_param(EDI_DEMO_PARAM)} AND t.value = 'prod'", (("value", "'true'"),),
         requires=("key",), label="key"),
    Rule("edi-proxy-my-gr", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/l10n_my_edi") + "; "
         + _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/l10n_gr_edi_e_invoo"),
         "account_edi_proxy_client_user", "account_edi_proxy_client.user",
         "t.active AND t.proxy_type IN ('l10n_my_edi', 'l10n_gr_edi')",
         (("active", "false"),), requires=("proxy_type",)),
    Rule("my-edi-mode", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/l10n_my_edi"),
         "res_company", "res.company", "t.l10n_my_edi_mode IS DISTINCT FROM 'test'",
         (("l10n_my_edi_mode", "'test'"),), label="name"),
    Rule("gr-edi", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/l10n_gr_edi"),
         "res_company", "res.company", "NOT coalesce(t.l10n_gr_edi_test_env, false)",
         (("l10n_gr_edi_test_env", "true"),), label="name"),
    Rule("edi-proxy", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/account_edi_proxy_client"),
         "account_edi_proxy_client_user", "account_edi_proxy_client.user",
         "t.edi_mode = 'prod' AND t.proxy_type NOT IN ('l10n_my_edi', 'l10n_gr_edi')",
         (("edi_mode", "CASE WHEN t.proxy_type IN ('l10n_it_edi', 'peppol', 'nemhandel', "
                       "'pdp') THEN 'demo' ELSE 'test' END"),), requires=("proxy_type",)),
    Rule("payment-provider", _ODOO_NEUTRALIZE.format("16.0-19.0", "addons/payment"),
         "payment_provider", "payment.provider", "t.state NOT IN ('test', 'disabled')",
         (("state", "'disabled'"),), label="code"),
    # 20.0 has no ``state``: a provider is live, or its payments are simulated.
    Rule("payment-provider-live", _ODOO_NEUTRALIZE.format("20.0", "addons/payment"),
         "payment_provider", "payment.provider", "t.is_live", (("is_live", "false"),), label="code"),
    Rule("payment-acquirer-state", "odoo 13.0-15.0 addons/payment/models/payment_acquirer.py "
         "(state: disabled/enabled/test)", "payment_acquirer", "payment.acquirer",
         "t.state NOT IN ('test', 'disabled')", (("state", "'disabled'"),), label="provider"),
    Rule("payment-acquirer-environment", "odoo 12.0 addons/payment/models/payment_acquirer.py:85 "
         "(environment: test/prod; toggle_environment_value)", "payment_acquirer",
         "payment.acquirer", "t.environment = 'prod'", (("environment", "'test'"),),
         label="provider"),
    # An order of a printed product goes to Gelato, which prints it and charges for it.
    Rule("gelato", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/sale_gelato"),
         "res_company", "res.company", "t.gelato_api_key <> ''",
         (("gelato_api_key", "'dummy'"), ("gelato_webhook_secret", "'dummy'")), label="name"),
    Rule("delivery-environment", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/delivery"),
         "delivery_carrier", "delivery.carrier", "t.prod_environment",
         (("prod_environment", "false"),)),
    Rule("delivery-external", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/delivery"),
         "delivery_carrier", "delivery.carrier",
         "t.active AND t.delivery_type NOT IN ('fixed', 'base_on_rule')",
         (("active", "false"),), requires=("delivery_type",)),
    Rule("oauth", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/auth_oauth"),
         "auth_oauth_provider", "auth.oauth.provider", "t.enabled", (("enabled", "false"),)),
    Rule("google-calendar-users", "odoo 12.0-14.0 addons/google_calendar/models/res_users.py "
         "(the tokens live on res_users until 14.0)",
         "res_users", "res.users", "t.google_calendar_rtoken IS NOT NULL OR "
         "t.google_calendar_token IS NOT NULL",
         (("google_calendar_rtoken", "NULL"), ("google_calendar_token", "NULL"))),
    Rule("google-calendar-credentials", _ODOO_NEUTRALIZE.format("16.0-17.0", "addons/google_calendar")
         + "; odoo 15.0 addons/google_calendar/models/google_credentials.py",
         "google_calendar_credentials", "google.calendar.credentials",
         "t.calendar_rtoken IS NOT NULL OR t.calendar_token IS NOT NULL",
         (("calendar_rtoken", "NULL"), ("calendar_token", "NULL"), ("synchronization_stopped", "true"))),
    Rule("google-calendar-settings", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/google_calendar"),
         "res_users_settings", "res.users.settings", "t.google_calendar_rtoken IS NOT NULL OR "
         "t.google_calendar_token IS NOT NULL",
         (("google_calendar_rtoken", "NULL"), ("google_calendar_token", "NULL"),
          ("google_synchronization_stopped", "true"))),
    Rule("microsoft-calendar-users", _ODOO_NEUTRALIZE.format("16.0-20.0",
                                                             "addons/microsoft_calendar"),
         "res_users", "res.users", "t.microsoft_calendar_token IS NOT NULL OR "
         "t.microsoft_calendar_rtoken IS NOT NULL",
         (("microsoft_calendar_token", "NULL"), ("microsoft_calendar_rtoken", "NULL"))),
    Rule("microsoft-calendar-stopped", _ODOO_NEUTRALIZE.format("16.0", "addons/microsoft_calendar"),
         "res_users", "res.users", "NOT coalesce(t.microsoft_synchronization_stopped, false)",
         (("microsoft_synchronization_stopped", "true"),)),
    Rule("microsoft-calendar-credentials", _ODOO_NEUTRALIZE.format("17.0", "addons/microsoft_calendar"),
         "microsoft_calendar_credentials", "microsoft.calendar.credentials",
         "t.calendar_sync_token IS NOT NULL",
         (("calendar_sync_token", "NULL"), ("synchronization_stopped", "true"))),
    Rule("microsoft-calendar-settings", _ODOO_NEUTRALIZE.format("18.0-20.0",
                                                                "addons/microsoft_calendar"),
         "res_users_settings", "res.users.settings", "t.microsoft_calendar_sync_token IS NOT NULL",
         (("microsoft_calendar_sync_token", "NULL"), ("microsoft_synchronization_stopped",
                                                      "true"))),
    Rule("webhooks", _ODOO_NEUTRALIZE.format("17.0-20.0", "odoo/addons/base"),
         "ir_act_server", "ir.actions.server",
         "t.state = 'webhook' AND t.webhook_url IS DISTINCT FROM 'neutralised: webhook disabled'",
         (("webhook_url", "'neutralised: webhook disabled'"),), requires=("state",),
         label="name"),
    Rule("iap", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/iap"),
         "iap_account", "iap.account", "t.account_token NOT LIKE '%+disabled'",
         # A token longer than 33 characters is replaced whole, as 17.0-20.0 do.
         (("account_token", "CASE WHEN length(t.account_token) <= 33 THEN "
                            "regexp_replace(t.account_token, '(\\+.*)?$', '+disabled') "
                            "ELSE 'dummy_value+disabled' END"),),
         label="service_name"),
    Rule("web-push-keys", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/mail")
         + " (deleted there, emptied here: Odoo makes new keys)",
         "ir_config_parameter", "ir.config_parameter",
         _params("mail.web_push_vapid_private_key", "mail.web_push_vapid_public_key",
                 "mail.sfu_server_key") + " AND t.value <> ''",
         (("value", "''"),), requires=("key",), label="key"),
    Rule("push-devices-17", "odoo 17.0 addons/mail/models/partner_devices.py (Odoo deletes the "
         "devices; here their endpoint goes nowhere)",
         "mail_partner_device", "mail.partner.device", f"t.endpoint <> '{PUSH_SINK}'",
         (("endpoint", f"'{PUSH_SINK}'"),)),
    Rule("push-devices", "odoo 18.0-20.0 addons/mail/models/mail_push_device.py (Odoo deletes the "
         "devices; here their endpoint goes nowhere)",
         "mail_push_device", "mail.push.device", f"t.endpoint <> '{PUSH_SINK}'",
         (("endpoint", f"'{PUSH_SINK}'"),)),
    Rule("cloud-storage", "; ".join(_ODOO_NEUTRALIZE.format("18.0-20.0", f"addons/{m}") for m in
                                    ("cloud_storage", "cloud_storage_azure", "cloud_storage_google"))
         + " (deleted there, emptied here)",
         "ir_config_parameter", "ir.config_parameter",
         _params("cloud_storage_provider", "cloud_storage_azure_account_name",
                 "cloud_storage_azure_container_name", "cloud_storage_azure_tenant_id",
                 "cloud_storage_azure_client_id", "cloud_storage_azure_client_secret",
                 "cloud_storage_google_bucket_name", "cloud_storage_google_account_info")
         + " AND t.value <> ''",
         (("value", "''"),), requires=("key",), label="key"),
    Rule("certificate-password", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/certificate"),
         "certificate_certificate", "certificate.certificate", "t.pkcs12_password IS NOT NULL",
         (("pkcs12_password", "'dummy'"),), label="name"),
    Rule("certificate-key-password", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/certificate"),
         "certificate_key", "certificate.key", "t.password IS NOT NULL",
         (("password", "'dummy'"),), label="name"),
    Rule("sms-twilio", _ODOO_NEUTRALIZE.format("18.0-20.0", "addons/sms_twilio"),
         "res_company", "res.company", "t.sms_twilio_auth_token IS NOT NULL",
         (("sms_twilio_auth_token", "'dummytoken'"),), label="name"),
    # 12.0-15.0 send a mail through the server its message names even when it is
    # archived (ir_mail_server.connect() browses the id; 16.0 refuses an archived
    # one): the mail capture archives the client's servers, so the name is cleared.
    Rule("queued-mail-server", "odoo 12.0-15.0 odoo/addons/base/models/ir_mail_server.py",
         "mail_message", "mail.message",
         "t.mail_server_id IS NOT NULL AND EXISTS (SELECT 1 FROM mail_mail m WHERE "
         "m.mail_message_id = t.id AND m.state IN ('outgoing', 'exception'))",
         (("mail_server_id", "NULL"),)),
    Rule("mail-template-server", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/mail"),
         "mail_template", "mail.template", "t.mail_server_id IS NOT NULL",
         (("mail_server_id", "NULL"),)),
    Rule("website-domain", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/website"),
         "website", "website", "t.domain IS NOT NULL", (("domain", "NULL"),), label="name"),
    Rule("website-cdn", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/website"),
         "website", "website", "t.cdn_activated", (("cdn_activated", "false"),), label="name"),
    Rule("neutralised-banner", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/web"),
         "ir_ui_view", "ir.ui.view", "t.key = 'web.neutralize_banner' AND NOT t.active",
         (("active", "true"),), requires=("key",), label="key"),
    Rule("peppol-mode", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/account_peppol"),
         "ir_config_parameter", "ir.config_parameter",
         f"{_param(PEPPOL_MODE_PARAM)} AND t.value IS DISTINCT FROM 'demo'", (("value", "'demo'"),),
         requires=("key",), label="key"),
    Rule("base-url", "odoo_dwg: a copy's links, portal and reports must not point at production",
         "ir_config_parameter", "ir.config_parameter", _param("web.base.url"),
         (("value", ":local_url"),), requires=("key",), label="key"),
    Rule("base-url-freeze", "odoo_dwg: a frozen base URL would keep production's after login",
         "ir_config_parameter", "ir.config_parameter", _param("web.base.url.freeze"),
         (("value", "'False'"),), requires=("key",), label="key"),
    Rule("database-uuid", "odoo_dwg: database.uuid identifies the database to odoo.com and IAP",
         "ir_config_parameter", "ir.config_parameter", _param("database.uuid"),
         (("value", "regexp_replace(md5(random()::text || clock_timestamp()::text), "
                    "'(.{8})(.{4})(.{4})(.{4})(.{12})', '\\1-\\2-\\3-\\4-\\5')"),),
         requires=("key",), label="key", once=True),
    Rule("neutralised-flag", _ODOO_NEUTRALIZE.format("16.0-20.0", "odoo/addons/base"),
         "ir_config_parameter", "ir.config_parameter",
         f"{_param('database.is_neutralized')} AND t.value IS DISTINCT FROM 'True'",
         (("value", "'True'"),), requires=("key",), label="key"),
)

#: What Odoo's own neutralisation empties, as text, in a payment provider. The state is not enough: the Stripe
#: terminal of a point of sale takes the key without looking at it (``pos_stripe`` ``_get_stripe_payment_provider``),
#: and 12.0's Stripe has no test address, so its "test" environment charges with the live key.
PAYMENT_CREDENTIALS = (
    "adyen_api_key", "adyen_hmac_key", "adyen_merchant_account",
    "alipay_md5_signature_key", "alipay_merchant_partner_id", "alipay_seller_email",
    "aps_access_code", "aps_merchant_identifier", "aps_sha_request", "aps_sha_response",
    "asiapay_merchant_id", "asiapay_secure_hash_secret",
    "authorize_client_key", "authorize_login", "authorize_signature_key", "authorize_transaction_key",
    "buckaroo_secret_key", "buckaroo_website_key", "dpo_company_token", "dpo_service_ref",
    "ecpay_hash_iv", "ecpay_hash_key", "ecpay_merchant_id",
    "flutterwave_public_key", "flutterwave_secret_key", "flutterwave_webhook_secret",
    "iyzico_key_id", "iyzico_key_secret", "mercado_pago_access_token", "mollie_api_key",
    "nuvei_merchant_identifier", "nuvei_secret_key", "nuvei_site_identifier",
    "ogone_password", "ogone_pspid", "ogone_shakey_in", "ogone_shakey_out", "ogone_userid",
    "paymob_api_key", "paymob_hmac_key", "paymob_public_key", "paymob_secret_key",
    "paypal_access_token", "paypal_account_id", "paypal_client_id", "paypal_client_secret",
    "paypal_email_account", "paypal_pdt_token", "paypal_seller_account", "paypal_seller_nonce",
    "payu_key_id", "payu_merchant_salt", "payulatam_account_id", "payulatam_api_key", "payulatam_merchant_id",
    "payumoney_merchant_key", "payumoney_merchant_salt", "qfpay_app_code", "qfpay_app_key",
    "razorpay_access_token", "razorpay_account_id", "razorpay_key_id", "razorpay_key_secret",
    "razorpay_public_token", "razorpay_refresh_token", "razorpay_webhook_secret",
    "redsys_merchant_code", "redsys_merchant_terminal", "redsys_secret_key",
    "sips_merchant_id", "sips_secret",
    "stripe_publishable_key", "stripe_secret_key", "stripe_webhook_secret",
    "toss_payments_client_key", "toss_payments_secret_key",
    "worldline_api_key", "worldline_api_secret", "worldline_pspid", "worldline_webhook_key",
    "worldline_webhook_secret", "xendit_secret_key", "xendit_webhook_token",
)
#: The same in 12.0-15.0, where some have another name (Redsys is OCA's), and one Odoo leaves: with its refresh
#: token, Mercado Pago gives a new access token.
_ACQUIRER_CREDENTIALS = (
    "adyen_client_key", "adyen_skin_hmac_key", "brq_secretkey", "brq_websitekey",
    "paypal_api_access_token", "paypal_api_password",
    "adyen_api_key", "adyen_hmac_key", "adyen_merchant_account", "alipay_md5_signature_key",
    "alipay_merchant_partner_id", "alipay_seller_email", "authorize_client_key", "authorize_login",
    "authorize_signature_key", "authorize_transaction_key", "buckaroo_secret_key", "buckaroo_website_key",
    "mollie_api_key", "ogone_password", "ogone_pspid", "ogone_shakey_in", "ogone_shakey_out", "ogone_userid",
    "paypal_email_account", "paypal_pdt_token", "paypal_seller_account", "payulatam_account_id",
    "payulatam_api_key", "payulatam_merchant_id", "payumoney_merchant_key", "payumoney_merchant_salt",
    "redsys_merchant_code", "redsys_secret_key", "sips_merchant_id", "sips_secret",
    "stripe_publishable_key", "stripe_secret_key", "stripe_webhook_secret",
)

MODULE_COLUMNS: tuple[ModuleColumns, ...] = (
    ModuleColumns("payment-credentials", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/payment_*")
                  + "; odoo 19.0-20.0 addons/payment_mercado_pago/models/payment_provider.py",
                  "payment_provider", "payment.provider",
                  tuple((c, "dummy", c) for c in (*PAYMENT_CREDENTIALS, "mercado_pago_refresh_token")),
                  label="code"),
    ModuleColumns("payment-acquirer-credentials", "odoo 12.0-15.0 addons/payment_*/models/payment*.py; "
                  "OCA/l10n-spain 12.0, 14.0 payment_redsys/models/redsys.py",
                  "payment_acquirer", "payment.acquirer",
                  tuple((c, "dummy", c) for c in _ACQUIRER_CREDENTIALS), label="provider"),
    # Card terminals and cash machines. Odoo leaves Six and Worldline as they are.
    ModuleColumns("pos-terminals", _ODOO_NEUTRALIZE.format("16.0-20.0", "addons/pos_*")
                  + "; odoo 13.0-18.0 addons/pos_six/models/pos_payment_method.py; "
                  "odoo 19.0-20.0 addons/pos_worldline/models/worldline_api_pos_payment_method.py",
                  "pos_payment_method", "pos.payment.method", (
                      ("adyen_test_mode", "true", "adyen_api_key"),
                      ("bancontact_test_mode", "true", "bancontact_api_key"),
                      ("paytm_test_mode", "true", "paytm_merchant_key"),
                      ("paytm_merchant_key", "dummykey00012345", "paytm_merchant_key"),
                      ("pine_labs_test_mode", "true", "pine_labs_security_token"),
                      ("pine_labs_merchant", "dummymerchant", "pine_labs_merchant"),
                      ("pine_labs_security_token", "dummy123456", "pine_labs_security_token"),
                      ("razorpay_test_mode", "true", "razorpay_api_key"),
                      ("razorpay_api_key", "dummykey00012345", "razorpay_api_key"),
                      ("viva_com_test_mode", "true", "viva_com_api_key"),
                      ("viva_wallet_test_mode", "true", "viva_wallet_api_key"),
                      ("worldline_test_mode", "true", "worldline_api_key"),
                      ("mp_bearer_token", "dummy_value", "mp_bearer_token"),
                      ("mp_webhook_secret_key", "dummy_value", "mp_webhook_secret_key"),
                      ("qfpay_pos_key", "dummy", "qfpay_pos_key"),
                      ("qfpay_notification_key", "dummy", "qfpay_notification_key"),
                      ("cashdro_ip", "0.0.0.0", "cashdro_ip"),
                      ("cashmatic_ip", "0.0.0.0", "cashmatic_ip"),
                      ("glory_websocket_address", "0.0.0.0", "glory_websocket_address"),
                      ("six_terminal_ip", "0.0.0.0", "six_terminal_ip"),
                  ), label="name"),
)

#: How much harm each rule guards against from a copy: what a survey of a copy
#: ranks its findings by. Declared here, once, so the survey invents nothing.
SEVERITY: dict[str, str] = {
    "crons": "high", "queued-jobs": "high",
    "sii-oca": "critical", "sii-odoo": "critical", "ticketbai": "critical",
    "spain-edi-odoo": "critical", "verifactu-odoo": "critical", "verifactu-oca": "critical",
    "ticketbai-oca": "critical", "edi-proxy-demo": "critical", "edi-proxy-my-gr": "critical",
    "my-edi-mode": "critical", "gr-edi": "critical",
    "edi-proxy": "critical", "peppol-mode": "critical",
    "payment-provider": "critical", "payment-provider-live": "critical",
    "payment-acquirer-state": "critical",
    "payment-acquirer-environment": "critical",
    "payment-credentials": "critical", "payment-acquirer-credentials": "critical",
    "pos-terminals": "critical", "gelato": "high",
    "delivery-environment": "high", "delivery-external": "high", "oauth": "high",
    "google-calendar-users": "high", "google-calendar-settings": "high",
    "microsoft-calendar-users": "high", "microsoft-calendar-settings": "high",
    "google-calendar-credentials": "high", "microsoft-calendar-stopped": "high",
    "microsoft-calendar-credentials": "high",
    "webhooks": "high", "push-devices-17": "high", "push-devices": "high", "cloud-storage": "high",
    "certificate-password": "high", "certificate-key-password": "high", "sms-twilio": "high",
    "queued-mail-server": "high", "web-push-keys": "medium",
    "iap": "medium", "mail-template-server": "medium", "website-domain": "medium",
    "website-cdn": "medium", "base-url": "medium", "base-url-freeze": "medium",
    "database-uuid": "low", "neutralised-flag": "info", "neutralised-banner": "info",
}


def severity(rule_id: str) -> str:
    return "critical" if rule_id == UNREAD_VERSION else SEVERITY[rule_id]


INSERTS: tuple[Insert, ...] = (
    Insert("neutralised-flag-insert", _ODOO_NEUTRALIZE.format("16.0-20.0", "odoo/addons/base"),
           "database.is_neutralized", "True"),
    # Absent means production on 14.0-16.0; 16.0's neutralize.sql inserts it.
    Insert("edi-proxy-demo-insert", _ODOO_NEUTRALIZE.format("16.0", "addons/account_edi_proxy_client"),
           EDI_DEMO_PARAM, "true", when=EDI_PARAM_ERA),
    Insert("peppol-mode-insert", _ODOO_NEUTRALIZE.format("17.0-20.0", "addons/account_peppol"),
           PEPPOL_MODE_PARAM, "demo", when=PEPPOL_INSTALLED),
)


def rule_tables() -> tuple[str, ...]:
    return tuple(dict.fromkeys(r.table for r in (*CATALOGUE, *MODULE_COLUMNS)))


# --- apply ---------------------------------------------------------------------------

def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _value(expr: str, local_url: str) -> str:
    return expr.replace(":local_url", _lit(local_url))


def _guard(rule: Rule) -> str:
    cols = ", ".join(_lit(c) for c in rule.columns)
    # pg_attribute, as in ``columns_sql``: existence must not depend on privileges.
    return (f"(SELECT count(*) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
            f"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() "
            f"AND c.relkind = 'r' AND c.relname = {_lit(rule.table)} AND a.attnum > 0 AND NOT "
            f"a.attisdropped AND a.attname IN ({cols})) = {len(rule.columns)}")


def _xmlid(rule: Rule | ModuleColumns) -> str:
    return (f"(SELECT d.module || '.' || d.name FROM ir_model_data d WHERE d.model = "
            f"{_lit(rule.model)} AND d.res_id = t.id ORDER BY d.id LIMIT 1)")


def _recorded(rule: Rule, column: str, this_run: bool = False) -> str:
    fresh = " AND n.run = r AND n.applied IS NULL" if this_run else ""
    return (f"EXISTS (SELECT 1 FROM {RECORD_TABLE} n WHERE n.relation = {_lit(rule.table)} "
            f"AND n.row_id = t.id AND n.col = {_lit(column)}{fresh})")


def _rule_block(rule: Rule, local_url: str) -> str:
    """Record, then write, one column at a time; recorded values are never overwritten.

    The rows are chosen once, before any write: a rule that empties a token and then stops
    the synchronisation would no longer find the row by its token."""
    parts = [f"SELECT array_agg(t.id) INTO ids FROM {rule.table} t WHERE {rule.where}; "]
    for column, expr in rule.sets:
        value = _value(expr, local_url)
        match = f"t.id = ANY(ids) AND t.{column} IS DISTINCT FROM {value}"
        write = match
        if rule.once:
            # Recorded, then written: the write has to find the record this run just
            # made, or it would find the row recorded and never act.
            match = f"t.id = ANY(ids) AND NOT {_recorded(rule, column)}"
            write = f"t.id = ANY(ids) AND {_recorded(rule, column, this_run=True)}"
        parts.append(
            f"INSERT INTO {RECORD_TABLE} (run, rule, relation, row_id, xmlid, col, kind, "
            f"original, applied) SELECT r, {_lit(rule.id)}, {_lit(rule.table)}, t.id, "
            f"{_xmlid(rule)}, {_lit(column)}, 'update', to_jsonb(t.{column}), NULL "
            f"FROM {rule.table} t WHERE {match} ON CONFLICT DO NOTHING; "
            f"UPDATE {rule.table} t SET {column} = {value} WHERE {write}; "
            f"UPDATE {RECORD_TABLE} n SET applied = to_jsonb(t.{column}) FROM {rule.table} t "
            f"WHERE n.relation = {_lit(rule.table)} AND n.row_id = t.id AND n.col = "
            f"{_lit(column)} AND n.applied IS NULL; "
        )
    return (f"IF {_guard(rule)} THEN {''.join(parts)}"
            f"INSERT INTO {RULE_TABLE} (run, rule, state) VALUES (r, {_lit(rule.id)}, 'applied'); "
            f"ELSE INSERT INTO {RULE_TABLE} (run, rule, state) VALUES "
            f"(r, {_lit(rule.id)}, 'not applicable'); END IF; ")


def _present(columns: ModuleColumns) -> str:
    """The loop over the columns this database has, one ``setting`` (col, val, key) each."""
    sets = ", ".join(f"({_lit(c)}, {_lit(value)}, {_lit(key)})" for c, value, key in columns.sets)
    return (f"FOR setting IN SELECT v.* FROM (VALUES {sets}) v(col, val, key) WHERE (SELECT count(*) FROM pg_attribute a "
            "JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE n.nspname = current_schema() AND c.relkind = 'r' AND c.relname = {_lit(columns.table)} "
            "AND a.attnum > 0 AND NOT a.attisdropped AND a.attname IN (v.col, v.key)) "
            "= CASE WHEN v.col = v.key THEN 1 ELSE 2 END LOOP ")


#: ``format`` arguments: 1 the column, 2 its value, 3 the column that says the row uses it.
_MODULE_COLUMN_ARMED = "t.%3$I::text <> '' AND t.%1$I IS DISTINCT FROM %2$L"


def _module_columns_block(columns: ModuleColumns) -> str:
    """As ``_rule_block``: record, then write, one column at a time."""
    table = columns.table
    statements = (
        f"INSERT INTO {RECORD_TABLE} (run, rule, relation, row_id, xmlid, col, kind, original, applied) "
        f"SELECT $1, {_lit(columns.id)}, {_lit(table)}, t.id, {_xmlid(columns)}, %1$L, 'update', "
        f"to_jsonb(t.%1$I), NULL FROM {table} t WHERE {_MODULE_COLUMN_ARMED} ON CONFLICT DO NOTHING",
        f"UPDATE {table} t SET %1$I = %2$L WHERE {_MODULE_COLUMN_ARMED}",
        f"UPDATE {RECORD_TABLE} n SET applied = to_jsonb(t.%1$I) FROM {table} t WHERE n.relation = "
        f"{_lit(table)} AND n.row_id = t.id AND n.col = %1$L AND n.applied IS NULL",
    )
    run = "".join(f"EXECUTE format({_lit(s)}, setting.col, setting.val, setting.key){' USING r' if '$1,' in s else ''}; "
                  for s in statements)
    return (f"{_present(columns)}{run}END LOOP; INSERT INTO {RULE_TABLE} (run, rule, state) VALUES "
            f"(r, {_lit(columns.id)}, CASE WHEN FOUND THEN 'applied' ELSE 'not applicable' END); ")


def _insert_block(ins: Insert) -> str:
    return (
        "IF to_regclass('ir_config_parameter') IS NOT NULL" + (f" AND ({ins.when})" if ins.when else "")
        + " THEN IF NOT EXISTS (SELECT 1 FROM "
        f"ir_config_parameter WHERE key = {_lit(ins.key)}) THEN "
        f"WITH added AS (INSERT INTO ir_config_parameter (key, value) VALUES ({_lit(ins.key)}, "
        f"{_lit(ins.value)}) RETURNING id) INSERT INTO {RECORD_TABLE} (run, rule, relation, "
        f"row_id, xmlid, col, kind, original, applied) SELECT r, {_lit(ins.id)}, "
        f"'ir_config_parameter', id, NULL, 'value', 'insert', NULL, to_jsonb({_lit(ins.value)}::text) "
        f"FROM added; END IF; END IF; "
    )


def apply_sql(local_url: str = DEFAULT_LOCAL_URL) -> str:
    """Neutralise the connected database, recording every change. Repeatable: a
    second run records only rows and columns the first did not, so the value
    recorded first — production's — is the one a restore gives back."""
    blocks = "".join([*(_rule_block(rule, local_url) for rule in CATALOGUE),
                      *map(_module_columns_block, MODULE_COLUMNS)])
    inserts = "".join(_insert_block(ins) for ins in INSERTS)
    return (
        f"CREATE TABLE IF NOT EXISTS {RUN_TABLE} (run integer PRIMARY KEY, "
        "at timestamptz NOT NULL DEFAULT now(), odoo_version text); "
        f"CREATE TABLE IF NOT EXISTS {RECORD_TABLE} (run integer NOT NULL, rule text NOT NULL, "
        "relation text NOT NULL, row_id integer NOT NULL, xmlid text, col text NOT NULL, "
        "kind text NOT NULL, original jsonb, applied jsonb, "
        "at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (relation, row_id, col)); "
        f"CREATE TABLE IF NOT EXISTS {RULE_TABLE} (run integer NOT NULL, rule text NOT NULL, "
        "state text NOT NULL, PRIMARY KEY (run, rule)); "
        "DO $$ DECLARE r integer; ids integer[]; setting record; BEGIN "
        f"INSERT INTO {RUN_TABLE} (run, odoo_version) SELECT coalesce(max(run), 0) + 1, "
        "(SELECT latest_version FROM ir_module_module WHERE name = 'base') "
        f"FROM {RUN_TABLE} RETURNING run INTO r; "
        f"{blocks}{inserts}END $$;"
    )


# --- check ---------------------------------------------------------------------------

def applicable(existing: set[tuple[str, str]]) -> list[Rule]:
    """The rules whose table and columns exist, given ``(table, column)`` pairs; a
    label the table lacks is dropped (the check then names rows by id)."""
    rules = [r for r in CATALOGUE if all((r.table, c) in existing for c in r.columns)]
    rules += [rule for columns in MODULE_COLUMNS if (rule := columns.as_rule(existing))]
    return [r if not r.label or (r.table, r.label) in existing else replace(r, label="") for r in rules]


# 14.0-16.0 with no demo parameter, or a ``prod`` one, is in production.
_EDI_PARAM_MISSING = (
    f"{EDI_PARAM_ERA} AND NOT EXISTS (SELECT 1 FROM ir_config_parameter "
    f"WHERE key = '{EDI_DEMO_PARAM}' AND value <> 'prod')"
)
#: The newest version whose sources the catalogue was read against. An intermediate one after it
#: (``saas~20.2``, on Odoo Online) is newer.
NEWEST_MAJOR = 20
#: What the check says of a newer database: its columns may have other names, as ``payment_provider``'s in
#: 20.0, and a rule that finds none is skipped.
UNREAD_VERSION = "version-not-in-catalogue"
_UNREAD_VERSION = (
    "EXISTS (SELECT 1 FROM ir_module_module WHERE name = 'base' AND "
    "substring(latest_version from '[0-9]+')::integer + (latest_version LIKE 'saas~%')::integer "
    f"> {NEWEST_MAJOR})"
)
#: Parameters whose absence is production, by the rule that covers them once they exist.
_MISSING = (
    (UNREAD_VERSION, _UNREAD_VERSION),
    ("edi-proxy-demo", _EDI_PARAM_MISSING),
    ("peppol-mode", f"{PEPPOL_INSTALLED} AND NOT EXISTS (SELECT 1 FROM ir_config_parameter "
                    f"WHERE key = '{PEPPOL_MODE_PARAM}')"),
)


def columns_sql() -> str:
    """Which catalogue tables and columns exist. Writes nothing.

    From ``pg_attribute``, not ``information_schema.columns``: the latter lists
    only the columns the connected role may read, so a check run by a restricted
    role took a hidden column (``ir_config_parameter.value``) for an absent one
    and skipped its rule in silence, calling an armed database clean. Asked here,
    the column exists, the rule is checked, and a role that cannot read it gets
    a permission error — "could not tell", never "clean"."""
    tables = ", ".join(_lit(t) for t in rule_tables())
    return ("SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = "
            "a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = "
            "current_schema() AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped "
            f"AND c.relname IN ({tables})")


def check_sql(rules: list[Rule], local_url: str = DEFAULT_LOCAL_URL) -> str:
    """One row per rule with something still armed: rule, how many rows, a few of
    them by label. Only ``SELECT``; the caller passes only applicable rules."""
    parts = []
    for rule in rules:
        if rule.once:
            continue  # a fresh uuid is a courtesy to odoo.com, not something that acts
        armed = " OR ".join(f"t.{c} IS DISTINCT FROM {_value(e, local_url)}" for c, e in rule.sets)
        label = f"t.{rule.label}::text" if rule.label else "t.id::text"
        parts.append(
            f"SELECT {_lit(rule.id)}, count(*)::text, coalesce(array_to_string("
            f"(array_agg({label} ORDER BY t.id))[1:5], ', '), '') FROM {rule.table} t "
            f"WHERE ({rule.where}) AND ({armed}) HAVING count(*) > 0"
        )
    if not parts:
        return "SELECT NULL::text, NULL::text, NULL::text WHERE false"
    parts += [f"SELECT {_lit(rule)}, '1', 'missing' WHERE {missing}" for rule, missing in _MISSING]
    return " UNION ALL ".join(parts)


def guard_sql(local_url: str = DEFAULT_LOCAL_URL, capture: tuple[str, int] = ("127.0.0.1", 1025)
              ) -> str:
    """The check, for a shell script: raises, naming every rule with something
    armed, or does nothing. Each rule guarded as in ``apply_sql``, so it runs on
    any version without the caller knowing which tables exist. Writes nothing."""
    blocks = []
    for rule in CATALOGUE:
        if rule.once:
            continue
        armed = " OR ".join(f"t.{c} IS DISTINCT FROM {_value(e, local_url)}" for c, e in rule.sets)
        blocks.append(
            f"IF {_guard(rule)} THEN SELECT count(*) INTO n FROM {rule.table} t WHERE "
            f"({rule.where}) AND ({armed}); IF n > 0 THEN found := found || "
            f"{_lit(rule.id)} || ' (' || n || ') '; END IF; END IF; ")
    for columns in MODULE_COLUMNS:
        rows = _lit(f"SELECT $1 || coalesce(array_agg(t.id), '{{}}') FROM {columns.table} t "
                    f"WHERE {_MODULE_COLUMN_ARMED}")
        blocks.append(
            f"ids := '{{}}'; {_present(columns)}EXECUTE format({rows}, setting.col, setting.val, setting.key) INTO ids USING ids; "
            "END LOOP; SELECT count(DISTINCT i) INTO n FROM unnest(ids) i; IF n > 0 THEN found := found || "
            f"{_lit(columns.id)} || ' (' || n || ') '; END IF; ")
    host, port = capture
    return (
        "DO $$ DECLARE n integer; found text := ''; ids integer[]; setting record; BEGIN "
        f"{''.join(blocks)}"
        "IF to_regclass('ir_mail_server') IS NOT NULL THEN SELECT count(*) INTO n FROM "
        f"ir_mail_server WHERE active AND NOT (smtp_host = {_lit(host)} AND smtp_port = {port}); "
        "IF n > 0 THEN found := found || 'mail-server (' || n || ') '; END IF; END IF; "
        + "".join(f"IF {missing} THEN found := found || '{rule} (missing) '; END IF; "
                  for rule, missing in _MISSING) +
        "IF found <> '' THEN RAISE EXCEPTION 'can still act on the outside: %', found; END IF; "
        "END $$;"
    )


@dataclass(frozen=True)
class Armed:
    """Something in the database that can still act on the outside."""

    rule: str
    count: int
    sample: str


def read_armed(rows: list[list[str]]) -> list[Armed]:
    armed = []
    for row in rows:
        if len(row) >= 3 and row[0]:
            try:
                armed.append(Armed(row[0], int(row[1]), row[2]))
            except ValueError:
                continue
    return armed


# --- restore -------------------------------------------------------------------------

def later_rows_sql() -> str:
    """Rows recorded after the first run — not in production — which a restore leaves off."""
    return (f"SELECT n.rule, n.relation, n.row_id::text, coalesce(n.xmlid, ''), n.col "
            f"FROM {RECORD_TABLE} n WHERE n.kind = 'update' AND n.run > "
            f"(SELECT min(run) FROM {RUN_TABLE}) ORDER BY n.rule, n.row_id")


def restore_sql() -> str:
    """Give production's recorded values back: the first run's records, written with
    ``jsonb_populate_record`` so no column type is spelled out. Rows first recorded
    by a later run (not in production) are raised as notices and left as they are.
    Inserted rows are deleted. A value whose table, column or row no longer exists,
    because a migration moved it, is kept in ``NOT_RESTORED_TABLE`` with production's
    value, and warned about. The record tables are dropped at the end.

    From 15.0 on a website's domain carries its scheme. OpenUpgrade 15.0 adds it
    (``website/15.0.1.0/post-migration.py`` ``handle_domain_protocol``), but in a copy neutralised
    before that step it found the domain empty, so it is added here: without it Odoo matches no
    website by it.

    16.0 renames ``payment_acquirer`` to ``payment_provider`` and keeps its rows, so what was recorded in one is
    put back in the other. If a later run recorded the same value again, the first one is production's."""
    return (
        "DO $$ DECLARE first_run integer; rec record; present boolean; gone text; lost integer := 0; "
        "BEGIN "
        f"IF to_regclass('{RECORD_TABLE}') IS NULL THEN "
        "RAISE EXCEPTION 'no neutralisation is recorded in this database'; END IF; "
        f"SELECT min(run) INTO first_run FROM {RUN_TABLE}; "
        f"IF (SELECT split_part(odoo_version, '.', 1)::integer FROM {RUN_TABLE} WHERE run = first_run) "
        "< 15 AND (SELECT split_part(latest_version, '.', 1)::integer FROM ir_module_module "
        f"WHERE name = 'base') >= 15 THEN UPDATE {RECORD_TABLE} SET original = to_jsonb('https://' || "
        "rtrim(original #>> '{}', '/')) WHERE relation = 'website' AND col = 'domain' "
        "AND original #>> '{}' <> '' AND original #>> '{}' NOT LIKE 'http%'; END IF; "
        "IF to_regclass('payment_acquirer') IS NULL AND to_regclass('payment_provider') IS NOT NULL THEN "
        f"DELETE FROM {RECORD_TABLE} m USING {RECORD_TABLE} n WHERE m.relation = 'payment_provider' AND "
        "n.relation = 'payment_acquirer' AND m.row_id = n.row_id AND m.col = n.col; "
        f"UPDATE {RECORD_TABLE} SET relation = 'payment_provider' WHERE relation = 'payment_acquirer'; END IF; "
        f"CREATE TABLE IF NOT EXISTS {NOT_RESTORED_TABLE} (at timestamptz NOT NULL DEFAULT now(), "
        "rule text, relation text, row_id integer, xmlid text, col text, gone text, original jsonb); "
        f"FOR rec IN SELECT * FROM {RECORD_TABLE} ORDER BY run, relation, row_id, col LOOP "
        "IF rec.kind = 'insert' THEN "
        "EXECUTE format('DELETE FROM %I WHERE id = $1', rec.relation) USING rec.row_id; "
        "CONTINUE; END IF; "
        "IF rec.run > first_run THEN RAISE NOTICE 'left neutralised, not in production: "
        "% % row % (%)', rec.rule, rec.relation, rec.row_id, coalesce(rec.xmlid, '-'); "
        "CONTINUE; END IF; "
        "gone := NULL; "
        "SELECT count(*) = 1 INTO present FROM information_schema.columns WHERE table_schema = "
        "current_schema() AND table_name = rec.relation AND column_name = rec.col; "
        "IF NOT present THEN gone := CASE WHEN to_regclass(quote_ident(rec.relation)) IS NULL "
        "THEN 'table' ELSE 'column' END; ELSE "
        "EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I WHERE id = $1)', rec.relation) "
        "INTO present USING rec.row_id; "
        "IF NOT present THEN gone := 'row'; END IF; END IF; "
        f"IF gone IS NOT NULL THEN INSERT INTO {NOT_RESTORED_TABLE} (rule, relation, row_id, "
        "xmlid, col, gone, original) VALUES (rec.rule, rec.relation, rec.row_id, rec.xmlid, "
        "rec.col, gone, rec.original); lost := lost + 1; CONTINUE; END IF; "
        "EXECUTE format('UPDATE %I SET %I = (jsonb_populate_record(NULL::%I, "
        "jsonb_build_object(%L, $1))).%I WHERE id = $2', rec.relation, rec.col, rec.relation, "
        "rec.col, rec.col) USING rec.original, rec.row_id; "
        "END LOOP; "
        f"IF lost > 0 THEN RAISE WARNING '% production value(s) not put back, kept in "
        f"{NOT_RESTORED_TABLE}', lost; "
        f"ELSIF NOT EXISTS (SELECT 1 FROM {NOT_RESTORED_TABLE}) THEN DROP TABLE "
        f"{NOT_RESTORED_TABLE}; END IF; "
        f"DROP TABLE {RECORD_TABLE}, {RULE_TABLE}, {RUN_TABLE}; "
        "END $$;"
    )


def not_restored_sql() -> str:
    """What restores could not put back, one line per column: never the value, which may be a secret."""
    return (f"SELECT rule, relation, col, gone, string_agg(DISTINCT row_id::text, ', ') "
            f"FROM {NOT_RESTORED_TABLE} GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4")


@dataclass(frozen=True)
class LaterRow:
    rule: str
    relation: str
    row_id: str
    xmlid: str
    column: str


def read_later_rows(rows: list[list[str]]) -> list[LaterRow]:
    return [LaterRow(*row[:5]) for row in rows if len(row) >= 5]

