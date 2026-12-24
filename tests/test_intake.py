"""Taking in a client copy: the record, the restore errors, the reader role, the
archive and the core — each classifier on invented fixtures."""

from __future__ import annotations

import json
import re

import pytest

from odoo_dwg import intake as it

COMMIT = "4" * 40


def _record(**over) -> dict:
    raw = {"schema": 1, "reference_database": "ACME_original", "reader_role": "acme_reader",
           "archive_root": "client-src/acme_addons", "addons_dirs": ["custom", "web"],
           "core": {"flavour": "ocb", "commit": COMMIT}}
    raw.update(over)
    return raw


# --- the record ------------------------------------------------------------------------

def test_the_record_round_trips():
    record = it.parse_intake(json.dumps(_record()))
    assert record.core == it.Core("ocb", COMMIT) and record.core.url.endswith("/OCA/OCB")
    assert it.parse_intake(it.dump_intake(record)) == record


@pytest.mark.parametrize("over, expected", [
    ({"schema": 2}, "schema version"),
    ({"reference_database": "x;drop"}, "reference_database"),
    ({"archive_root": "/etc"}, "archive_root"),
    ({"addons_dirs": ["../../etc"]}, "addons_dirs"),
    ({"core": {"flavour": "fork", "commit": COMMIT}}, "core"),
    ({"core": {"flavour": "ocb", "commit": "abc"}}, "core"),
])
def test_a_record_that_cannot_be_used_is_refused(over, expected):
    with pytest.raises(it.IntakeError) as caught:
        it.parse_intake(json.dumps(_record(**over)))
    assert any(expected in p for p in caught.value.problems)


# --- the restore -----------------------------------------------------------------------

STDERR = """pg_restore: error: could not execute query: ERROR:  function array_cat(anyarray, anyarray) does not exist
Command was: CREATE AGGREGATE public.array_concat_agg(anyarray) (
    SFUNC = array_cat,
    STYPE = anyarray
);


pg_restore: error: could not execute query: ERROR:  type "geography" does not exist
Command was: CREATE TABLE public.x (g geography);
pg_restore: warning: errors ignored on restore: 2
"""


def test_restore_errors_are_read_with_their_command_and_classified():
    errors = it.parse_restore_errors(STDERR)
    assert len(errors) == 2
    assert "CREATE AGGREGATE public.array_concat_agg" in errors[0].command
    verdicts = it.classify(errors)
    assert verdicts[0][1] is not None and verdicts[0][1].id == "array-cat-anyarray-aggregate"
    assert "postgresql.org/docs/release/14.0" in verdicts[0][1].source
    assert verdicts[1][1] is None  # unknown: a finding, never passed over


def test_a_dumps_tables_and_views_are_counted_without_their_data_and_comments():
    assert it.relations_in_toc("""\
; Archive created at 2026-12-24
215; 1259 16385 TABLE public res_users odoo
4310; 0 0 COMMENT public TABLE res_users odoo
4311; 0 0 COMMENT public COLUMN res_users.login odoo
216; 1259 16390 VIEW public sale_report odoo
217; 1259 16395 MATERIALIZED VIEW stats monthly odoo
218; 1259 16396 TABLE stats by_month odoo
4320; 0 0 TABLE ATTACH stats by_month_1 odoo
4200; 0 16385 TABLE DATA public res_users odoo
4201; 0 16395 MATERIALIZED VIEW DATA stats monthly odoo
""") == 4


# --- the reader role -------------------------------------------------------------------

def test_the_reader_role_hides_secrets_column_by_column():
    columns = [("res_users", "id"), ("res_users", "login"), ("res_users", "password"),
               ("ir_config_parameter", "key"), ("ir_config_parameter", "value"),
               ("sale_order", "access_token"), ("sale_order", "payment_token_id"),
               ("res_partner", "name")]
    sql = it.reader_role_sql("acme_reader", "ACME_original", columns)
    assert 'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "acme_reader";' in sql
    assert 'GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO "acme_reader";' in sql
    assert "USAGE ON ALL SEQUENCES" not in sql  # reading a sequence, never advancing it
    assert 'REVOKE SELECT ON public."res_users" FROM "acme_reader";' in sql
    assert 'GRANT SELECT ("id", "login") ON public."res_users"' in sql
    assert 'GRANT SELECT ("key") ON public."ir_config_parameter"' in sql
    assert '"payment_token_id"' in sql  # a foreign key is not a secret
    assert "res_partner" not in sql  # nothing secret: the table-wide grant stands
    assert "information_schema" not in sql
    assert it.hidden_columns(columns) == [("ir_config_parameter", "value"),
                                          ("res_users", "password"), ("sale_order", "access_token")]


def test_a_secret_is_known_by_its_name_or_by_its_table():
    for table, column in (
            ("res_users_apikeys", "key"), ("res_users_apikeys", "index"), ("auth_totp_device", "key"),
            ("payment_token", "provider_ref"), ("hr_employee", "pin"), ("mail_push_device", "keys"),
            ("payment_provider", "adyen_hmac_key"), ("payment_provider", "ogone_shakey_in"),
            ("payment_provider", "payu_merchant_salt"), ("payment_provider", "aps_sha_request"),
            ("res_company", "l10n_tw_edi_ecpay_hashIV"), ("account_journal", "l10n_sa_production_csid_json"),
            ("auth_passkey_key", "credential_identifier"), ("ir_act_server", "webhook_url"),
            ("pos_mercury_configuration", "merchant_pwd"), ("loyalty_card", "code"),
            ("odwg_neutralisation", "original"), ("odwg_not_restored", "original")):
        assert it.is_secret(table, column), (table, column)
    for table, column in (
            ("ir_config_parameter", "key"), ("ir_ui_view", "key"), ("sale_order", "payment_token_id"),
            ("ir_model_fields", "index"), ("product_product", "default_code"), ("res_partner", "ref"),
            ("stock_move", "shipping_weight"), ("res_partner", "opinion"), ("sale_order", "keyword")):
        assert not it.is_secret(table, column), (table, column)


def test_a_view_over_a_secret_is_hidden_whole_and_so_is_a_view_over_it():
    columns = [("res_users", "id"), ("res_users", "password"), ("res_partner", "name"),
               ("v_direct", "p"), ("v_through", "q"), ("v_row", "r"), ("v_safe", "id")]
    sources = [("v_direct", "res_users", "password"), ("v_through", "v_direct", "p"),
               ("v_row", "res_users", "id"), ("v_row", "res_users", ""),
               ("v_safe", "res_users", "id"), ("v_safe", "res_partner", "")]
    views = it.exposing_views(columns, sources)
    assert views == ["v_direct", "v_row", "v_through"]
    sql = it.reader_role_sql("acme_reader", "ACME_original", columns, views)
    assert 'REVOKE SELECT ON public."v_direct" FROM "acme_reader";' in sql
    assert 'ON public."v_direct" TO' not in sql and "v_safe" not in sql


def test_the_reader_role_refuses_a_name_that_is_not_one():
    with pytest.raises(it.IntakeError):
        it.reader_role_sql("r; DROP", "ACME_original", [])


# --- the archive -----------------------------------------------------------------------

CONF = """[options]
addons_path = /opt/acme/src/core/odoo/addons,/opt/acme/src/custom,/opt/acme/src/web,/opt/acme/src/gone,/opt/acme/src/core/addons
admin_passwd = hidden
"""


def test_the_addons_path_maps_onto_the_archive_and_finds_the_core():
    entries = it.conf_addons_path(CONF)
    layout = it.archive_layout(entries, {"core/odoo/addons", "custom", "web", "core/addons"},
                               {"core/odoo/addons"})
    assert layout.dirs == ("core/odoo/addons", "custom", "web", "core/addons")
    assert layout.missing == ("/opt/acme/src/gone",)
    assert layout.core_root == "core"
    assert layout.client_dirs == ("custom", "web")


def test_modules_load_from_the_first_directory_and_legacy_manifests_count():
    listing = [("custom", "sale_margin", "__manifest__.py"),
               ("web", "web_widget", "__manifest__.py"),
               ("web", "sale_margin", "__manifest__.py"),
               ("l10n", "partner_registry", "__openerp__.py")]
    modules = it.classify_modules(listing, {"sale_margin", "partner_registry", "lost_module"})
    assert modules.loads_from["sale_margin"] == "custom"
    assert modules.duplicates == {"sale_margin": ["custom", "web"]}
    assert modules.legacy_manifest == ("partner_registry",)
    assert modules.installed_without_code == ("lost_module",)


# --- the core --------------------------------------------------------------------------

def test_the_blob_id_is_gits():
    # `printf 'hello\n' | git hash-object --stdin`, a value git has printed for years.
    assert it.git_blob_id(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


RAW = (
    "@" + "a" * 40 + " 2021-10-01\n"
    ":100644 100644 " + "1" * 40 + " " + "2" * 40 + " M\taddons/web/models.py\n"
    "@" + "b" * 40 + " 2021-11-03\n"
    # a merge commit's line for one parent (--diff-merges=separate)
    ":100644 100644 " + "2" * 40 + " " + "3" * 40 + " M\taddons/mail/thread.py\n"
    "@" + "c" * 40 + " 2021-09-01\n"
    ":100644 100644 " + "0" * 40 + " " + "2" * 40 + " M\taddons/web/models.py\n"
)


def test_the_raw_log_is_read_by_its_tab_merges_included():
    found = it.parse_raw_log(RAW)
    assert found[("addons/mail/thread.py", "3" * 40)] == "2021-11-03"  # only a merge made it
    assert found[("addons/web/models.py", "2" * 40)] == "2021-09-01"   # the first date wins


def test_ls_tree_is_read():
    text = "100644 blob " + "a" * 40 + "\taddons/web/a b.py\n040000 tree " + "b" * 40 + "\taddons\n"
    assert it.parse_ls_tree(text) == {"addons/web/a b.py": "a" * 40}


TREE = {"addons/web/models.py": "2" * 40, "addons/mail/thread.py": "3" * 40,
        "addons/base/x.py": "5" * 40}


def test_a_core_matching_its_closest_commit_is_that_flavour():
    client = {**TREE, "addons/web/views/r.xml_backup": "6" * 40,
              "addons/web/__pycache__/m.cpython-37.pyc": "7" * 40}
    verdict = it.core_identity(client, "ocb", COMMIT, TREE, {})
    assert (verdict.flavour, verdict.commit, verdict.differing) == ("ocb", COMMIT, ())
    assert verdict.client_only == ("addons/web/views/r.xml_backup",)


def test_a_file_differing_from_the_commit_but_in_history_is_another_version_not_a_patch():
    client = {**TREE, "addons/mail/thread.py": "3" * 40, "addons/web/models.py": "0" * 40}
    history = {("addons/web/models.py", "0" * 40): "2021-09-01"}
    verdict = it.core_identity(client, "odoo", COMMIT, TREE, {"odoo": {}, "ocb": history})
    assert verdict.flavour == "odoo" and verdict.differing == ("addons/web/models.py",)
    assert verdict.patched == ()


def test_a_local_patch_is_named_by_path():
    client = {**TREE, "addons/mail/thread.py": "f" * 40}
    verdict = it.core_identity(client, "ocb", COMMIT, TREE, {"odoo": it.parse_raw_log(RAW),
                                                             "ocb": it.parse_raw_log(RAW)})
    assert verdict.flavour == "patched" and verdict.patched == ("addons/mail/thread.py",)


def test_without_a_commit_the_core_is_unidentified():
    assert it.core_identity(TREE, "odoo", "", {}, {}).flavour == "unidentified"


RELEASE = "version_info = (18, 0, 0, FINAL, 0, '')\nnt_service_name = \"odoo-server-\"\n"
HEADS = "repos_heads = {'odoo': '" + "e" * 40 + "', 'design-themes': '" + "8" * 40 + "'}\n"


@pytest.mark.parametrize("stamp, heads", [
    ("version += '-20221012' \n", {}),                          # 12.0
    ("\nversion += '-20231205'\n", {}),                         # 14.0, 15.0
    ("\nversion += '-20261224'\n\n" + HEADS, {"odoo": "e" * 40, "design-themes": "8" * 40}),  # 16.0 on
])
def test_a_package_says_its_date_and_from_16_0_its_commit(stamp, heads):
    package = it.package_stamp(RELEASE + stamp)
    assert package.release == RELEASE and package.heads == heads
    assert re.fullmatch(r"20\d\d-\d\d-\d\d", package.date)
    assert it.package_stamp(RELEASE) is None


def test_a_package_s_modules_are_compared_where_the_repository_has_them():
    head = {"addons/web/a.py": "1" * 40, "odoo/addons/__init__.py": "2" * 40,
            "odoo/addons/base/b.py": "3" * 40, "odoo/models.py": "4" * 40}
    packaged = {"odoo/addons/web/a.py": "1" * 40, "odoo/addons/theme_x/t.py": "9" * 40,
                **{p: b for p, b in head.items() if p.startswith("odoo/")}}
    client = it.as_in_repository(packaged, head)
    assert client == {**head, "addons/theme_x/t.py": "9" * 40}
    assert it.as_in_repository(head, head) == head  # a clone, which has addons/, is left as it is
    assert it.collapse_modules(("addons/theme_x/t.py", "addons/web/a.py.orig"), head) == [
        "addons/theme_x/", "addons/web/a.py.orig"]


def test_an_archive_of_add_ons_is_not_compared_with_odoo_s_own_code():
    tree = {"addons/web/a.py": "1" * 40, "odoo/addons/base/b.py": "3" * 40, "odoo/models.py": "4" * 40}
    addons = {p: b for p, b in tree.items() if p != "odoo/models.py"}
    assert it.comparable(tree, addons) == addons and not it.holds_framework(addons)
    assert it.comparable(tree, tree) == tree and it.holds_framework(tree)


def test_a_debian_package_s_images_are_not_local_patches():
    tree = {"addons/web/i.png": "1" * 40, "addons/web/a.py": "2" * 40}
    client = {"addons/web/i.png": "8" * 40, "addons/web/a.py": "9" * 40, "addons/web/new.png": "7" * 40}
    assert it.rewritten_by_the_build(client, tree) == ("addons/web/i.png",)


def test_sampling_spreads_over_the_line_and_keeps_both_ends():
    commits = [str(i) for i in range(1000)]
    picked = it.sample(commits, 10)
    assert picked[0] == "0" and picked[-1] == "999" and len(picked) == 10
    assert it.sample(commits[:5], 10) == commits[:5]


def test_the_best_commit_is_the_closest_tree():
    client = {"a.py": "1" * 40, "b.py": "2" * 40, "stray.xml_backup": "3" * 40}
    trees = [("c1", {"a.py": "1" * 40, "b.py": "0" * 40}),
             ("c2", {"a.py": "1" * 40, "b.py": "2" * 40}),
             ("c3", {"a.py": "1" * 40, "b.py": "2" * 40, "new.py": "4" * 40})]
    match = it.best_commit(client, trees)
    assert match == it.CommitMatch("c2", 1, ("stray.xml_backup",))  # the stray counts once
    assert it.best_commit(client, []) is None
    # A commit whose tree has none of the client's paths is not a perfect match.
    assert it.best_commit(client, [("ancient", {}), ("c2", trees[1][1])]).commit == "c2"


# --- plans -----------------------------------------------------------------------------

from pathlib import Path  # noqa: E402

from odoo_dwg import planners, templates  # noqa: E402
from odoo_dwg.models import MigrationEnv  # noqa: E402


def _env(intake: it.IntakeRecord | None = None) -> MigrationEnv:
    return MigrationEnv(source="12.0", target="18.0", intake=intake)


def test_the_restore_keeps_its_errors_and_carries_no_owner():
    plan = planners.plan_intake_restore(_env(), Path("/x/acme.dump"), "ACME_original")
    restore = plan[-1].command
    assert "--no-owner --no-acl" in restore and "2> " in restore
    # Errors it ignored are for the classification; one that did not reach the end stops here.
    assert "|| true" not in restore and "grep -q 'errors ignored on restore'" in restore
    assert restore.endswith("--force ACME_original; exit 1; }")
    assert "createdb" in plan[1].command and "ACME_original" in plan[1].command
    with pytest.raises(ValueError):
        planners.plan_intake_restore(_env(), Path("/x/a.dump"), "bad;name")


def test_the_role_plan_never_carries_the_password():
    plan = planners.plan_reader_role(_env(), "ACME_original", "acme_reader", "SELECT 1;", True)
    create = plan[0].command
    assert "secrets.token_hex(24)" in create and "sudo -n -u postgres psql" in create
    assert "chmod 600" in create and "$PW" in create
    assert len(planners.plan_reader_role(_env(), "ACME_original", "acme_reader", "x", False)) == 1


def test_the_archive_is_unpacked_read_only_and_histories_are_blobless():
    plan = planners.plan_unpack_archive(_env(), Path("/x/addons.tar.gz"), "acme_addons")
    assert plan[-1].command.startswith("chmod -R a-w ") and "client-src/acme_addons" in plan[-1].command
    history = planners.plan_history(_env(), "ocb", "12.0")[0].command
    assert "--filter=blob:none" in history and "--no-checkout" in history
    assert "https://github.com/OCA/OCB" in history


def test_with_an_intake_the_source_is_the_clients_core_pinned():
    record = it.IntakeRecord("ACME_original", "acme_reader", "client-src/acme", ("custom", "web"),
                             it.Core("ocb", COMMIT))
    env = _env(record)
    text = "\n".join(c.command for c in planners.plan_seed_environment(env))
    assert f"fetch -q --depth 1 https://github.com/OCA/OCB {COMMIT}" in text
    assert "checkout -q FETCH_HEAD" in text and "oca/" not in text  # client's own OCA, as delivered
    conf = templates.render_seed_conf(env)
    assert f"client-src/acme/custom,{env.root}/client-src/acme/web" in conf
    assert f"data_dir = {env.data_dir}" in conf
    assert "data_dir" not in templates.render_seed_conf(_env())  # no intake: as before


def test_a_private_remote_is_recorded_without_its_credentials():
    assert it.redact_url("https://bot:ghp_secret@github.com/acme/private.git") == \
        "https://github.com/acme/private.git"
    assert it.redact_url("git@github.com:acme/private.git") == "git@github.com:acme/private.git"
    assert it.redact_url("https://github.com/OCA/web.git") == "https://github.com/OCA/web.git"


def test_reading_a_client_repository_never_reaches_its_remote():
    import inspect

    from odoo_dwg import system
    source = inspect.getsource(system.repo_state)
    for verb in ("fetch", "pull", "ls-remote", "clone", "push", "remote update"):
        assert f'"{verb}"' not in source, verb
    assert "redact_url" in source


def test_only_the_keys_that_name_no_program_pass_from_a_client_repository():
    from odoo_dwg import system
    for key in ("core.repositoryformatversion", "core.autocrlf", "extensions.objectformat",
                "branch.12.0.merge", "remote.origin.fetch"):
        assert system._CLIENT_GIT_KEYS.fullmatch(key), key
    for key in ("core.fsmonitor", "core.hookspath", "core.sshcommand", "core.pager", "core.worktree",
                "filter.x.clean", "filter.remote.y.fetch.process", "gpg.program", "log.showsignature",
                "include.path", "extensions.partialclone", "remote.origin.promisor",
                "remote.origin.uploadpack", "remote.origin.url", "submodule.part.update"):
        assert not system._CLIENT_GIT_KEYS.fullmatch(key), key


def test_a_directory_that_is_not_a_repository_has_no_state(tmp_path):
    from odoo_dwg import system
    assert system.repo_state(tmp_path) == {}
    (tmp_path / ".git").write_text("not a git directory\n", encoding="utf-8")
    assert system.repo_state(tmp_path) == {}


def test_a_command_too_long_to_be_an_argument_runs_from_a_script(tmp_path, monkeypatch):
    import tempfile

    from odoo_dwg import system
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with system._Bash("true") as argv:
        assert argv == ["bash", "-lc", "true"]
    long = "echo " + "x" * (system._ARG_LIMIT + 1)
    with system._Bash(long) as argv:
        assert argv[:2] == ["bash", "-l"] and Path(argv[2]).read_text() == long
        script = Path(argv[2])
    assert not script.exists()  # removed afterwards


def test_building_the_source_first_creates_its_conf_directory():
    record = it.IntakeRecord("ACME_original", "", "client-src/acme", ("custom",),
                             it.Core("ocb", COMMIT))
    env = _env(record)
    commands = planners.plan_seed_environment(env)
    mkdir = next(i for i, c in enumerate(commands) if str(env.conf_dir) in c.command
                 and c.command.startswith("mkdir"))
    write = next(i for i, c in enumerate(commands) if str(env.config_file("12.0")) in c.command)
    assert mkdir < write


def test_a_manifests_python_imports_become_pip_names():
    manifest = ("{'name': 'X', 'external_dependencies': {'python': ['OpenSSL', 'zeep', "
                "'dateutil'], 'bin': ['wkhtmltopdf']}}")
    imports = it.manifest_python_imports(manifest)
    assert imports == ["OpenSSL", "zeep", "dateutil"]
    assert it.pip_names(imports) == ("pyOpenSSL", "python-dateutil", "zeep")
    assert it.manifest_python_imports("{'name': 'X'}") == []
    assert it.manifest_python_imports("__import__('os').system('x')") is None  # never executed


def test_the_source_venv_gets_the_clients_python_dependencies():
    record = it.IntakeRecord("ACME_original", "", "client-src/acme", ("custom",),
                             it.Core("ocb", COMMIT), "core", ("pyOpenSSL", "zeep"))
    env = _env(record)
    assert it.parse_intake(it.dump_intake(record)) == record
    text = "\n".join(c.command for c in planners.plan_seed_environment(
        env, exists=lambda p: True))  # everything built already: the deps still install
    assert "uv pip install --python" in text and "pyOpenSSL zeep" in text
    # Never upgrades what Odoo pinned: constrained to what the venv holds.
    assert "uv pip freeze" in text and '-c "$held"' in text


# --- survey, availability, scan (spec 3b) -----------------------------------------------

def test_the_survey_only_reads_and_its_rows_are_read():
    import re
    writes = re.compile(r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|TRUNCATE)\b", re.I)
    for sql in it.SURVEY_SQL.values():  # whole words: create_date is a column, not a statement
        assert not writes.search(sql), sql
    queue = it.read_mail_queue([["exception", "12", "2022-01-03", "2026-09-01"], ["bad"]])
    assert queue == [it.MailQueue("exception", 12, "2022-01-03", "2026-09-01")]
    crons = it.overdue_crons([["Mail queue", "1 hours", "2026-09-21 11:00", "3"], ["x"]])
    assert crons == [["Mail queue", "1 hours", "2026-09-21 11:00", "3"]]


def test_origin_comes_from_the_recorded_remote():
    remotes = {"web": "https://github.com/OCA/web.git", "custom": "https://github.com/acme/x.git",
               "tools": "git@github.com:OCA/server-tools"}
    assert it.oca_repo(remotes["tools"]) == "server-tools"
    assert it.module_origin("core/addons", {"core/addons"}, remotes) == "odoo"
    assert it.module_origin("web", set(), remotes) == "oca"
    assert it.module_origin("custom", set(), remotes) == "custom"


class _Fate:
    def __init__(self, module, kind, successor, version):
        self.module, self.kind, self.successor, self.version = module, kind, successor, version


STEPS = ["13.0", "14.0", "15.0"]


def test_availability_follows_moves_merges_and_gaps():
    installed = {"web_moved": ("oca", "web"), "old_sale": ("oca", "sale-workflow"),
                 "never_ported": ("oca", "account-invoicing"), "acme_custom": ("custom", ""),
                 "sale": ("odoo", "")}
    fates = [_Fate("old_sale", "merged", "sale", "14.0")]
    found = {"13.0": {"web_moved": "web", "old_sale": "sale-workflow", "sale": "core"},
             "14.0": {"web_moved": "web-extra", "sale": "core"},
             "15.0": {"web_moved": "web-extra", "sale": "core"}}
    rows = {r.module: r for r in it.availability(installed, fates, STEPS, found)}
    assert rows["web_moved"].where == ("web", "web-extra", "web-extra") and rows["web_moved"].moved
    assert rows["web_moved"].gaps == ()
    merged = rows["old_sale"]
    assert merged.names == ("old_sale", "sale", "sale") and merged.merged_at == "14.0"
    assert merged.where == ("sale-workflow", "core", "core") and merged.gaps == ()
    assert rows["never_ported"].gaps == (0, 1, 2) and not rows["never_ported"].moved
    assert rows["acme_custom"].where == ("port", "port", "port") and rows["acme_custom"].gaps == ()
    assert rows["sale"].where == ("core", "core", "core")


def test_the_scanner_works_before_it_is_believed(monkeypatch):
    assert it.scanner_self_test() == []
    code = "import requests\n# requests.get(x) in a comment\nr = requests.post(url, json=d)\n"
    assert it.scan_source(code) == [(3, "requests", "r = requests.post(url, json=d)")]
    assert it.scan_skipped("acme/tests/test_x.py") and it.scan_skipped("acme/migrations/1/p.py")
    assert not it.scan_skipped("acme/models/x.py")
    broken = (("requests", r"\brequestz\.", "r = requests.post(url)"), *it.NETWORK_PATTERNS[1:])
    monkeypatch.setattr(it, "NETWORK_PATTERNS", broken)
    assert it.scanner_self_test() == ["requests"]


def test_the_org_listing_page_is_read():
    page = json.dumps([{"name": "web"}, {"name": "server-tools"}, {"name": "x;rm"}, {"id": 3}])
    assert it.parse_repo_page(page) == ["web", "server-tools"]
    assert it.parse_repo_page("[]") == [] and it.parse_repo_page("{") is None
    assert it.parse_repo_page('{"message": "API rate limit exceeded"}') is None


def test_oca_trees_are_blobless_and_an_absent_branch_is_remembered():
    plan = planners.plan_oca_trees(_env(), {"web": ["13.0", "14.0"], "bad;name": ["13.0"]})
    assert len(plan) == 1
    command = plan[0].command
    assert command.count("--filter=blob:none --no-checkout") == 2
    assert "ls-remote --exit-code --heads https://github.com/OCA/web.git 13.0" in command
    assert "[ $code -eq 2 ]" in command and "web-14.0.absent" in command


# --- rehearsing an uninstall -----------------------------------------------------------

def _diff(**over):
    args = {
        "before_rows": {"aeat_model_export_config": 4, "res_partner": 10, "invoice_merge": 2,
                        "ir_ui_view": 900, "purchase_order": 5, "account_overdue_term": 0,
                        "res_groups_users_rel": 30},
        "after_rows": {"aeat_model_export_config": 2, "res_partner": 10, "ir_ui_view": 880,
                       "purchase_order": 5, "res_groups_users_rel": 30},
        "before_cols": {("purchase_order", "commercial_partner_id"), ("purchase_order", "id"),
                        ("res_partner", "vat_checked"), ("res_partner", "id")},
        "after_cols": {("purchase_order", "id"), ("res_partner", "id")},
        "owned": {"aeat.model.export.config": 2},
        "transient": {"invoice.merge"},
        "related": {("purchase.order", "commercial_partner_id")},
        "column_values": {("purchase_order", "commercial_partner_id"): 5,
                          ("res_partner", "vat_checked"): 0},
    }
    args.update(over)
    return {(c.table, c.column): c for c in it.diff_uninstall(**args)}


def test_an_uninstall_that_takes_only_what_the_modules_owned_loses_no_client_data():
    changes = _diff()
    assert changes[("aeat_model_export_config", "")].kind == "module data"
    assert changes[("invoice_merge", "")].kind == "wizard"
    assert changes[("ir_ui_view", "")].kind == "metadata"
    assert changes[("account_overdue_term", "")].kind == "empty"
    assert changes[("purchase_order", "commercial_partner_id")].kind == "recomputed"
    assert changes[("res_partner", "vat_checked")].kind == "empty"
    assert ("res_partner", "") not in changes  # unchanged tables are not listed
    assert not [c for c in changes.values() if c.kind == "data lost"]


def test_a_dropped_column_that_held_values_is_data_lost():
    changes = _diff(column_values={("res_partner", "vat_checked"): 3,
                                   ("purchase_order", "commercial_partner_id"): 5})
    lost = changes[("res_partner", "vat_checked")]
    assert (lost.kind, lost.before) == ("data lost", 3)


def test_a_table_losing_more_rows_than_the_modules_owned_is_data_lost():
    changes = _diff(after_rows={"aeat_model_export_config": 1, "res_partner": 10,
                                "ir_ui_view": 880, "purchase_order": 5,
                                "res_groups_users_rel": 25})
    assert changes[("aeat_model_export_config", "")].kind == "data lost"  # 3 gone, 2 owned
    assert changes[("res_groups_users_rel", "")].kind == "data lost"  # a cascade owns nothing


def test_the_modules_the_uninstall_took_along_are_named():
    assert it.taken_along(["a"], {"a", "b", "c", "base"}, {"c", "base"}) == ["b"]


def test_the_snapshot_reads_exact_counts_and_the_value_count_quotes_identifiers():
    assert "query_to_xml" in it.UNINSTALL_ROWS_SQL and "reltuples" not in it.UNINSTALL_ROWS_SQL
    sql = it.column_values_sql([("res_partner", "vat_checked")])
    assert sql == ('SELECT \'res_partner\', \'vat_checked\', count(*) FILTER (WHERE '
                   '"vat_checked" IS NOT NULL AND "vat_checked"::text NOT IN (\'false\', \'\'))'
                   '::text FROM public."res_partner"')
    assert "'x'); DROP" not in it.owned_rows_sql(["a", "x'); DROP"])
    with pytest.raises(it.IntakeError):
        it.owned_rows_sql(["x'); DROP"])
    assert it.parse_counts([["a", "3"], ["b", ""], ["c"]]) == {"a": 3}


def test_the_rehearsal_plan_never_touches_the_copy_and_ends_neutralised():
    record = it.IntakeRecord("ACME_original", "acme_reader", "client-src/acme", ("custom",),
                             it.Core("ocb", COMMIT))
    env = _env(record)
    plan = planners.plan_uninstall_rehearsal(env, "ACME_test", "ACME_test_uninstall",
                                             ["mod_b", "mod_a"])
    text = [c.command for c in plan]
    assert "-T ACME_test ACME_test_uninstall" in text[0]
    assert "cp -al" in text[1] and "filestore/ACME_original" in text[1]
    shell = text[2]
    assert " shell -c " in shell and "-d ACME_test_uninstall" in shell
    assert "--no-http --max-cron-threads=0" in shell and "ACME_test " not in shell
    assert "names = ['mod_a', 'mod_b']" in shell and "button_immediate_uninstall" in shell
    assert any("Neutralise database ACME_test_uninstall" in c.description for c in plan)
    assert "ACME_test_uninstall" in text[-1] and "RAISE" in text[-1].upper()
    assert all("-d ACME_test " not in c and "-d ACME_test\n" not in c for c in text)
    with pytest.raises(ValueError):
        planners.uninstall_script(["ok", "bad name"])


def test_a_wizards_relation_and_the_tools_own_record_are_not_client_data():
    """The first real rehearsal named both as data lost: a transient model's
    many2many table, and the neutralisation record its own re-run wrote to."""
    changes = _diff(before_rows={"purchase_batch_invoicing_purchase_order_rel": 2,
                                 "odwg_neutralisation_rule": 108},
                    after_rows={"odwg_neutralisation_rule": 135},
                    transient={"purchase.batch_invoicing"})
    assert changes[("purchase_batch_invoicing_purchase_order_rel", "")].kind == "wizard"
    assert changes[("odwg_neutralisation_rule", "")].kind == "metadata"


def test_the_dependents_are_asked_for_before_the_uninstall():
    sql = it.dependents_sql(["purchase_commercial_partner"])
    assert "WITH RECURSIVE" in sql and "'purchase_commercial_partner'" in sql
    assert "state IN ('installed', 'to upgrade')" in sql
    with pytest.raises(it.IntakeError):
        it.dependents_sql(["x'; DROP"])


def test_the_chain_clones_every_repository_a_module_is_found_in_at_any_step():
    """The first client's chain was generated from where modules came from at
    12.0, and stopped on a core module that lives in an OCA repository from 14.0."""
    table = ("module\torigin\tsource_repo\tmerged_at\t13.0\t14.0\n"
             "account_bank_statement_import\todoo\t\t\tcore\tbank-statement-import\n"
             "web_responsive\toca\tweb\t\tweb\tweb\n"
             "client_mod\tcustom\t\t\tport\tport\n"
             "gone\toca\tweb\t\tMISSING\tweb\n")
    assert it.repos_from_availability(table) == ["bank-statement-import", "web"]
    assert it.repos_from_availability("") == []


def test_a_core_module_found_in_an_oca_repository_later_has_moved():
    core_to_oca = it.Availability("account_bank_statement_import", "odoo", "",
                                  ("a", "a"), ("core", "bank-statement-import"))
    stays = it.Availability("sale", "odoo", "", ("sale", "sale"), ("core", "core"))
    custom = it.Availability("client_mod", "custom", "", ("c", "c"), ("port", "port"))
    assert core_to_oca.moved and not stays.moved and not custom.moved


def test_declared_dependencies_become_what_pip_installs():
    """Up to 13.0 manifests name imports; from 14.0 OCA writes requirements."""
    assert it.pip_requirements(["OpenSSL", "dateutil", "unidecode", "cryptography<39",
                                "schwifty == 2024.4.0", "paramiko<4.0.0,>=2",
                                'x; python_version < "3"', "bad name"]) == (
        "cryptography<39", "paramiko<4.0.0,>=2", "pyOpenSSL", "python-dateutil",
        "schwifty==2024.4.0", "unidecode")


def test_each_steps_venv_gets_its_own_modules_libraries_held_to_what_it_has():
    env = _env()
    plan = planners.plan_step_python_deps(env, {"13.0": ["unidecode"],
                                                "15.0": ["schwifty==2024.4.0", "c<39"]})
    assert [c.description for c in plan] == [
        "Install the client's modules' Python dependencies for 13.0",
        "Install the client's modules' Python dependencies for 15.0"]
    assert "uv pip freeze --python" in plan[0].command and '-c "$held"' in plan[0].command
    assert "odoo13/bin/python" in plan[0].command and "unidecode" in plan[0].command
    assert " schwifty==2024.4.0 'c<39';" in plan[1].command  # a < is quoted for the shell


# --- auditing the client's own modules -------------------------------------------------

def test_the_audit_queries_take_only_module_names_and_dates():
    assert "IN ('acme_a', 'acme_b')" in it.audit_models_sql(["acme_b", "acme_a"])
    with pytest.raises(it.IntakeError):
        it.audit_fields_sql(["x'); DROP"])
    with pytest.raises(it.IntakeError):
        it.audit_field_sql("res_partner", "name", "2025-01-01'; DROP", True)
    sql = it.audit_field_sql("res_partner", "vat", "2025-01-01", True)
    assert "NOT IN ('false', '')" in sql and "write_date >= '2025-01-01'" in sql
    assert "write_date" not in it.audit_field_sql("res_partner", "vat", "2025-01-01", False)


def test_a_documents_pdf_name_is_read_from_its_literal_start_only():
    assert it.print_name_prefix("'ACME invoice - %s' % (object.name)") == "ACME invoice - "
    assert it.print_name_prefix("(object._get_report_base_filename())") == ""
    assert it.print_name_prefix("'X - %s' % object.name") == ""  # too short to tell apart


def test_prints_are_counted_from_either_access_log_format():
    """Odoo stores nothing when a document is printed; a proxy's log does."""
    log = "\n".join([
        '2026-02-01 10:00:01,120 12 INFO db werkzeug: 10.0.0.1 - - '
        '"GET /report/pdf/acme.invoice/42 HTTP/1.1" 200 -',
        '10.0.0.1 - - [03/Mar/2026:10:00:00 +0100] "GET /report/pdf/acme.invoice/43?x=1 '
        'HTTP/1.0" 200 1',
        '10.0.0.1 - - [03/Mar/2024:10:00:00 +0100] "GET /report/html/acme.slip/1 HTTP/1.0" 200 1',
        'no date "GET /report/pdf/acme.slip/2 HTTP/1.1"',
        '10.0.0.1 - - [03/Mar/2026:10:00:00 +0100] "GET /web/content/1 HTTP/1.0" 200 1',
    ])
    assert it.report_prints(log, "2025-01-01") == {"acme.invoice": (2, 0), "acme.slip": (0, 1)}


def test_a_download_from_the_web_client_is_counted_apart_without_a_name():
    """Its request is ``POST /report/download``: the document is in the body (``web``, 12.0 to 20.0)."""
    log = "\n".join([
        '10.0.0.1 - - [03/Mar/2026:10:00:00 +0100] "POST /report/download HTTP/1.1" 200 5120',
        '10.0.0.1 - - [03/Mar/2024:10:00:00 +0100] "POST /report/download HTTP/1.1" 200 5120',
        'no date "POST /report/download HTTP/1.1"',
        '2026-02-01 10:00:01,120 12 INFO db werkzeug: 10.0.0.1 - - "GET /report/pdf/acme.invoice/42 HTTP/1.1" 200 -'])
    assert it.unnamed_downloads(log, "2025-01-01") == 2
    assert it.report_prints(log, "2025-01-01") == {"acme.invoice": (1, 0)}


@pytest.mark.parametrize("conf, entries", [
    ("[options]\naddons_path = /a/odoo/addons,\n    /a/custom/,\n    /a/web\ndb_name = x\n",
     ["/a/odoo/addons", "/a/custom", "/a/web"]),
    ("[options]\n; addons_path = /old\naddons_path=/a\n[queue_job]\naddons_path = /no\n", ["/a"]),
    ("[options]\ndb_name = x\n", [])])
def test_the_addons_path_is_read_as_odoo_reads_it(conf, entries):
    assert it.conf_addons_path(conf) == entries


def test_a_configuration_odoo_could_not_read_is_said():
    with pytest.raises(ValueError, match="could not read"):
        it.conf_addons_path("addons_path = /a\n")


@pytest.mark.parametrize("rows, label", [
    ([it.AuditRow("m", "document", "m.r", "", "?")], "prints unknown"),
    ([it.AuditRow("m", "field", "a.b", "5", "0"), it.AuditRow("m", "document", "m.r", "", "?")], "prints unknown"),
    ([it.AuditRow("m", "field", "a.b", "5", "2"), it.AuditRow("m", "document", "m.r", "", "?")], "in use"),
    ([it.AuditRow("m", "field", "a.b", "5", "0", "2024-07-31")], "not used since 2025-01-01"),
    ([it.AuditRow("m", "field", "a.b", "5", "2", "2026-01-01")], "in use"),
    ([it.AuditRow("m", "wizard", "a.w", "1530")], "in use, undated"),
    ([it.AuditRow("m", "m2m", "a.c", "42")], "in use, undated"),
    ([it.AuditRow("m", "document", "m.r", "3", "1")], "in use"),
    ([it.AuditRow("m", "field", "a.b", "0", "0"), it.AuditRow("m", "wizard", "a.w", "0")],
     "no data"),
])
def test_a_module_is_labelled_from_its_evidence_alone(rows, label):
    assert it.audit_label(rows, "2025-01-01") == label
