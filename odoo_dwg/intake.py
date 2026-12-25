"""Taking in a copy of a client's production: what the client runs, found out.

A client hands over a database dump, an archive of the add-ons their server
loads, and its configuration. Before a single step of a migration, the tool has
to know what is in them: whether the dump restored whole, which directory each
installed module loads from, whether production runs code its repository does
not hold, and which Odoo core — official, OCA/OCB, or patched — at which
commit. The first intake was done by hand and walked into a trap at almost
every one of those questions; each answer here is the one that trap taught.

Pure: parsing, classification and matching. Running ``pg_restore``, ``git`` and
``tar`` is ``system``'s job; the workflow wires them.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import re
from dataclasses import dataclass, field

from . import neutralise, retire
from .i18n import tf
from .models import CORE_FLAVOURS, MODULE_NAME_RE

INTAKE_SCHEMA = 1
FLAVOURS = CORE_FLAVOURS
MANIFESTS = ("__manifest__.py", "__openerp__.py")

_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_PIP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class IntakeError(ValueError):
    """An intake record, or an input, that cannot be used — with every reason."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


# --- the record ------------------------------------------------------------------------

@dataclass(frozen=True)
class Core:
    """The Odoo core the client runs."""

    flavour: str          # "odoo" | "ocb"
    commit: str           # 40 hex characters

    @property
    def url(self) -> str:
        return FLAVOURS[self.flavour]


@dataclass(frozen=True)
class IntakeRecord:
    """What an intake established, kept in ``intake.json`` at the environment's root.

    ``archive_root`` is relative to the environment root (``client-src/<top>``);
    ``addons_dirs`` are relative to it, in the client's ``addons_path`` order,
    without the core's directories: the core comes from ``core``."""

    reference_database: str
    reader_role: str = ""
    archive_root: str = ""
    addons_dirs: tuple[str, ...] = ()
    core: Core | None = None
    core_dir: str = ""            # the archive's core root (holds ``odoo/addons``), relative
    python_deps: tuple[str, ...] = ()   # pip names the installed modules' manifests need


def parse_intake(text: str) -> IntakeRecord:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise IntakeError([f"not valid JSON: {error}"]) from None
    if not isinstance(raw, dict):
        raise IntakeError(["expected a JSON object"])
    if raw.get("schema") != INTAKE_SCHEMA:
        raise IntakeError([f"schema version {raw.get('schema')!r} is not one this tool reads "
                           f"(it reads {INTAKE_SCHEMA})"])
    problems: list[str] = []
    ref = raw.get("reference_database")
    if not (isinstance(ref, str) and _NAME_RE.fullmatch(ref)):
        problems.append(f"reference_database: not a database name: {ref!r}")
    role = raw.get("reader_role", "")
    if role and not (isinstance(role, str) and _NAME_RE.fullmatch(role)):
        problems.append(f"reader_role: not a role name: {role!r}")
    root = raw.get("archive_root", "")
    if not isinstance(root, str) or root.startswith("/") or ".." in root.split("/"):
        problems.append(f"archive_root: expected a path under the environment, got {root!r}")
    dirs = raw.get("addons_dirs", [])
    if not (isinstance(dirs, list) and all(
            isinstance(d, str) and d and not d.startswith("/") and ".." not in d.split("/")
            for d in dirs)):
        problems.append("addons_dirs: expected relative paths inside the archive")
        dirs = []
    core = None
    if raw.get("core") is not None:
        c = raw["core"]
        if not (isinstance(c, dict) and c.get("flavour") in FLAVOURS
                and isinstance(c.get("commit"), str) and _COMMIT_RE.fullmatch(c["commit"])):
            problems.append(f"core: expected flavour in {sorted(FLAVOURS)} and a 40-hex commit, "
                            f"got {c!r}")
        else:
            core = Core(c["flavour"], c["commit"])
    deps = raw.get("python_deps", [])
    if not (isinstance(deps, list) and all(isinstance(d, str) and _PIP_RE.fullmatch(d)
                                           for d in deps)):
        problems.append(f"python_deps: expected pip distribution names, got {deps!r}")
        deps = []
    core_dir = raw.get("core_dir", "")
    if not isinstance(core_dir, str) or core_dir.startswith("/") or ".." in core_dir.split("/"):
        problems.append(f"core_dir: expected a path inside the archive, got {core_dir!r}")
    if problems:
        raise IntakeError(problems)
    return IntakeRecord(str(ref), str(role), str(root), tuple(dirs), core, str(core_dir),
                        tuple(deps))


def dump_intake(record: IntakeRecord) -> str:
    raw = {
        "schema": INTAKE_SCHEMA,
        "reference_database": record.reference_database,
        "reader_role": record.reader_role,
        "archive_root": record.archive_root,
        "addons_dirs": list(record.addons_dirs),
        "core_dir": record.core_dir,
        "python_deps": list(record.python_deps),
        "core": ({"flavour": record.core.flavour, "url": record.core.url,
                  "commit": record.core.commit} if record.core else None),
    }
    return json.dumps(raw, indent=2) + "\n"


def redact_url(url: str) -> str:
    """A remote URL without the credentials a private one may carry
    (``https://user:token@host/…``): the client's remotes are recorded to say
    where code came from, never to be used, and a token must not reach a ledger."""
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@]*@", r"\1", url.strip())


# --- restoring the dump ----------------------------------------------------------------

@dataclass(frozen=True)
class RestoreErrorClass:
    """A ``pg_restore`` error known to lose no data, with why and where that is shown."""

    id: str
    pattern: str
    reason: str
    source: str


KNOWN_RESTORE_ERRORS: tuple[RestoreErrorClass, ...] = (
    RestoreErrorClass(
        "array-cat-anyarray-aggregate",
        r"CREATE AGGREGATE .*array_cat|function array_cat\(anyarray, anyarray\) does not exist",
        "An aggregate built on array_cat(anyarray): PostgreSQL 14 changed array_cat to "
        "anycompatiblearray, so the definition no longer compiles. An aggregate stores no data, "
        "and code that uses it recreates it when it runs; on PostgreSQL 14+ that code fails at "
        "that moment, not at restore.",
        "PostgreSQL 14.0 release notes, Migration to Version 14: user-defined objects that "
        "reference array_cat() and similar with anyarray must be recreated "
        "(https://www.postgresql.org/docs/release/14.0/)",
    ),
    RestoreErrorClass(
        "newer-setting", r'unrecognized configuration parameter "\w+"',
        "A setting of the session that restores, written by a newer pg_dump than this server. It is not data.",
        "pg_dump writes SET statements at the start of a dump (17 added transaction_timeout: "
        "https://www.postgresql.org/docs/release/17.0/)",
    ),
    RestoreErrorClass(
        "role-of-the-client", r'role "[^"]+" does not exist',
        "An owner or a permission for a role of the client's server, which this one does not have. The restored "
        "tables are the restoring role's.",
        "pg_dump --no-owner and --no-acl, which a plain dump may have been made without "
        "(https://www.postgresql.org/docs/current/app-pgdump.html)",
    ),
)


@dataclass(frozen=True)
class RestoreError:
    message: str
    command: str = ""


#: A table or a view in ``pg_restore -l``: ``215; 1259 16385 TABLE public res_users odoo``. Not its
#: data, nor what is said of it (``COMMENT public TABLE res_users``).
_TOC_RELATION_RE = re.compile(r"^\d+; \d+ \d+ (?:TABLE|(?:MATERIALIZED )?VIEW) (?!DATA |ATTACH )", re.M)

#: The same relations in a database: those of extensions are not in a dump.
RELATIONS_SQL = (
    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'p', 'v', 'm') AND n.nspname <> 'information_schema' "
    "AND n.nspname NOT LIKE 'pg\\_%' AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE "
    "d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')")


def relations_in_toc(toc: str) -> int:
    """How many tables and views a dump's table of contents holds."""
    return len(_TOC_RELATION_RE.findall(toc))


def parse_restore_errors(stderr: str) -> list[RestoreError]:
    """Every ``pg_restore: error:`` with the ``Command was:`` that caused it."""
    errors: list[RestoreError] = []
    lines = stderr.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("pg_restore: error:"):
            message = line.removeprefix("pg_restore: error:").strip()
            command: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("pg_restore:"):
                text = lines[i]
                if text.startswith("Command was:"):
                    command.append(text.removeprefix("Command was:").strip())
                elif command:
                    command.append(text.strip())
                i += 1
            errors.append(RestoreError(message, " ".join(c for c in command if c)))
            continue
        i += 1
    return errors


def parse_psql_errors(stderr: str) -> tuple[list[RestoreError], int]:
    """The errors of a plain dump, and how many commands of ``psql`` it had, which were refused.

    One of those is expected and not counted: the dump's own ``\\restrict``, which recent versions of pg_dump
    write. Its ``\\unrestrict`` is refused with another message, for its key."""
    errors = re.findall(r"^psql:.*?:\d+: ERROR:\s+(.*)$", stderr, re.MULTILINE)
    refused = len(re.findall(r"backslash commands are restricted", stderr))
    return [RestoreError(message) for message in errors], max(0, refused - 1)


def classify(errors: list[RestoreError]) -> list[tuple[RestoreError, RestoreErrorClass | None]]:
    out = []
    for error in errors:
        text = f"{error.message} {error.command}"
        known = next((k for k in KNOWN_RESTORE_ERRORS if re.search(k.pattern, text, re.S)), None)
        out.append((error, known))
    return out


# --- the reader role -------------------------------------------------------------------

#: Column names that hold secrets, whatever the table and version: passwords,
#: keys, tokens, and attachment contents. A foreign key (``*_id``) is not one.
#: Reviewed against every stored field Odoo 17.0-20.0 reserves to administrators, and
#: wide on purpose: a column hidden for nothing gives a permission error, a secret
#: left out gives nothing away until someone reads it.
SECRET_COLUMN_RE = re.compile(
    r"passw|pwd|secret|token|credential|totp|hmac|csid|(^|_)(otp|pin)$|"
    r"(^|_)keys?$|private_key|public_key|api_?key|(sha|hash)_?(key|iv|request|response)|_salt$|"
    r"smtp_pass|authorization_code$|access_code$|webhook_(url|uuid)$|^db_datas$|^index_content$",
    re.IGNORECASE)
#: Secrets whose column name says nothing.
SECRET_COLUMNS: frozenset[tuple[str, str]] = frozenset({
    ("ir_config_parameter", "value"),
    # The first characters of the key itself, to find it by (base/models/res_users.py).
    ("res_users_apikeys", "index"), ("auth_totp_device", "index"),
    # What charges a customer's saved card again (payment/models/payment_token.py).
    ("payment_token", "provider_ref"), ("payment_token", "acquirer_ref"),
    ("payment_token", "authorize_profile"),
    # Whoever has the code spends the balance: gift cards and eWallets.
    ("loyalty_card", "code"), ("gift_card", "code"),
    # Where a push message reaches a user's browser.
    ("mail_push_device", "endpoint"), ("mail_partner_device", "endpoint"),
    ("res_company", "l10n_pl_edi_session_id"),
    # Production's values, in a copy that was neutralised: passwords and keys among them.
    (neutralise.RECORD_TABLE, "original"), (neutralise.RECORD_TABLE, "applied"),
    (neutralise.NOT_RESTORED_TABLE, "original"),
})
#: Columns called a key that only name a record, which the audits read.
NOT_SECRET: frozenset[tuple[str, str]] = frozenset({
    ("ir_config_parameter", "key"), ("ir_ui_view", "key"), ("ir_asset", "key"),
    ("ir_attachment", "key"), ("theme_ir_ui_view", "key"), ("theme_ir_asset", "key"),
    ("theme_ir_attachment", "key"), ("ir_model", "website_form_key"),
    ("queue_job", "identity_key"), ("res_users_settings", "push_to_talk_key"),
})

#: Every column of the schema's tables and views, from ``pg_attribute``:
#: ``information_schema`` lists only what the connected role may read.
READER_COLUMNS_SQL = (
    "SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN "
    "('r', 'p', 'v', 'm', 'f') AND a.attnum > 0 AND NOT a.attisdropped")
#: What each view reads: ``view, relation, column``. The column is empty for a whole row
#: (``to_jsonb(t)``), which ``pg_depend`` does not tell apart, so the rule itself is searched for it.
READER_VIEWS_SQL = (
    "WITH src AS (SELECT v.relname AS view, t.oid AS rel, t.relname AS name, d.refobjsubid AS col, "
    "r.ev_action::text ~ ':varattno 0 ' AS whole FROM pg_rewrite r JOIN pg_class v ON v.oid = "
    "r.ev_class AND v.relkind IN ('v', 'm') JOIN pg_namespace n ON n.oid = v.relnamespace AND "
    "n.nspname = 'public' JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = r.oid "
    "AND d.refclassid = 'pg_class'::regclass AND d.refobjid <> v.oid JOIN pg_class t ON t.oid = "
    "d.refobjid) SELECT s.view, s.name, a.attname FROM src s JOIN pg_attribute a ON a.attrelid = s.rel "
    "AND a.attnum = s.col AND a.attnum > 0 UNION SELECT view, name, '' FROM src WHERE whole")


def is_secret(table: str, column: str) -> bool:
    if (table, column) in SECRET_COLUMNS:
        return True
    if (table, column) in NOT_SECRET:
        return False
    return bool(SECRET_COLUMN_RE.search(column)) and not re.search(r"_ids?$", column)


def exposing_views(columns: list[tuple[str, str]], sources: list[tuple[str, str, str]]) -> list[str]:
    """The views that read a secret, directly or through another view.

    A view reads with its owner's rights, not the reader's, so it would hand over under any
    name what the table refuses. ``sources`` is ``READER_VIEWS_SQL``."""
    holders = {t for t, c in columns if is_secret(t, c)}
    exposing = {view for view, relation, column in sources
                if (is_secret(relation, column) if column else relation in holders)}
    while more := {v for v, relation, _ in sources if relation in exposing} - exposing:
        exposing |= more
    return sorted(exposing)


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def reader_role_sql(role: str, database: str, columns: list[tuple[str, str]],
                    views: list[str] | None = None) -> str:
    """Grants for a role that reads everything but secrets, as the database owner.

    ``columns`` is every ``(table, column)`` of the schema (``READER_COLUMNS_SQL``). A table
    with a secret column is granted column by column, so ``SELECT *`` on it fails rather than
    leaking. ``views`` are those of ``exposing_views``, not granted at all.

    Sequences are readable (``SELECT``, not ``USAGE``): a wizard leaves no rows,
    so its id sequence is the only trace that anyone ever opened it."""
    if not (_NAME_RE.fullmatch(role) and _NAME_RE.fullmatch(database)):
        raise IntakeError([f"not a role or database name: {role!r}, {database!r}"])
    r = _ident(role)
    lines = [
        f"REVOKE TEMPORARY ON DATABASE {_ident(database)} FROM PUBLIC;",
        f"GRANT CONNECT ON DATABASE {_ident(database)} TO {r};",
        f"GRANT USAGE ON SCHEMA public TO {r};",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {r};",
        f"GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO {r};",
    ]
    by_table: dict[str, list[str]] = {}
    for table, column in columns:
        by_table.setdefault(table, []).append(column)
    for view in views or []:
        by_table.pop(view, None)
        lines.append(f"REVOKE SELECT ON public.{_ident(view)} FROM {r};")
    for table in sorted(by_table):
        cols = by_table[table]
        hidden = [c for c in cols if is_secret(table, c)]
        if not hidden:
            continue
        visible = [c for c in cols if c not in hidden]
        lines.append(f"REVOKE SELECT ON public.{_ident(table)} FROM {r};")
        if visible:
            lines.append(f"GRANT SELECT ({', '.join(_ident(c) for c in visible)}) "
                         f"ON public.{_ident(table)} TO {r};")
    return "\n".join(lines) + "\n"


def hidden_columns(columns: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return sorted((t, c) for t, c in columns if is_secret(t, c))


# --- the add-ons archive ---------------------------------------------------------------

def conf_addons_path(conf_text: str) -> list[str]:
    """The ``addons_path`` entries of an ``odoo.conf``, in order, read as Odoo reads it: the value may
    go on in the lines below, indented."""
    conf = configparser.RawConfigParser(strict=False)
    try:
        conf.read_string(conf_text)
    except configparser.Error as error:
        raise ValueError(tf("Odoo could not read this configuration file: {}", str(error).splitlines()[0])) from error
    entries = conf.get("options", "addons_path", fallback="").split(",")
    return [entry.strip().rstrip("/") for entry in entries if entry.strip()]


@dataclass(frozen=True)
class ArchiveLayout:
    """The client's ``addons_path`` mapped into the unpacked archive."""

    dirs: tuple[str, ...]             # every entry, relative to the archive root, in order
    missing: tuple[str, ...]          # entries of the conf found nowhere in the archive
    core_root: str | None             # the directory holding ``odoo/addons`` (the core)
    core_dirs: tuple[str, ...]        # the core's entries (``<root>/odoo/addons``, ``<root>/addons``)

    @property
    def client_dirs(self) -> tuple[str, ...]:
        return tuple(d for d in self.dirs if d not in self.core_dirs)


def archive_layout(entries: list[str], archive_dirs: set[str],
                   has_base: set[str]) -> ArchiveLayout:
    """Map server paths onto the archive by their common prefix.

    ``archive_dirs`` are the directories inside the archive root; ``has_base``
    those holding ``base`` with a manifest, which marks the core's
    ``odoo/addons``."""
    if not entries:
        raise IntakeError(["the configuration has no addons_path"])
    parts = [e.strip("/").split("/") for e in entries]
    common = 0
    while all(len(p) > common for p in parts) and len({p[common] for p in parts}) == 1:
        common += 1
    mapped, missing = [], []
    for p, entry in zip(parts, entries, strict=True):
        rel = "/".join(p[common:])
        (mapped if rel in archive_dirs else missing).append(rel if rel in archive_dirs else entry)
    core_root = next((d[: -len("odoo/addons")].rstrip("/") for d in mapped
                      if d.endswith("odoo/addons") and d in has_base), None)
    core_dirs: tuple[str, ...] = ()
    if core_root is not None:
        prefix = f"{core_root}/" if core_root else ""
        core_dirs = tuple(d for d in mapped if d in (f"{prefix}odoo/addons", f"{prefix}addons"))
    return ArchiveLayout(tuple(mapped), tuple(missing), core_root, core_dirs)


@dataclass(frozen=True)
class ModuleMap:
    loads_from: dict[str, str] = field(default_factory=dict)     # module -> directory
    duplicates: dict[str, list[str]] = field(default_factory=dict)
    legacy_manifest: tuple[str, ...] = ()
    installed_without_code: tuple[str, ...] = ()


def classify_modules(listing: list[tuple[str, str, str]], installed: set[str]) -> ModuleMap:
    """``listing`` is ``(directory, module, manifest file)`` in ``addons_path`` order;
    the first directory holding a module is the one Odoo loads it from."""
    loads: dict[str, str] = {}
    seen: dict[str, list[str]] = {}
    legacy = []
    for directory, module, manifest in listing:
        seen.setdefault(module, []).append(directory)
        if module not in loads:
            loads[module] = directory
            if manifest == "__openerp__.py":
                legacy.append(module)
    duplicates = {m: d for m, d in seen.items() if len(d) > 1}
    return ModuleMap(loads, duplicates, tuple(sorted(legacy)),
                     tuple(sorted(installed - set(loads))))


#: Import names whose pip distribution is called something else. A manifest's
#: ``external_dependencies['python']`` lists what the module *imports*; pip installs
#: distributions. Any name not here is taken as its own distribution name.
PIP_NAMES: dict[str, str] = {
    "OpenSSL": "pyOpenSSL",
    "dateutil": "python-dateutil",
    "yaml": "PyYAML",
    "PIL": "Pillow",
    "Crypto": "pycryptodome",
    "cv2": "opencv-python",
    "ldap": "python-ldap",
    "magic": "python-magic",
    "serial": "pyserial",
    "usb": "pyusb",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "dns": "dnspython",
    "jwt": "PyJWT",
    "bs4": "beautifulsoup4",
    "slugify": "python-slugify",
    "stdnum": "python-stdnum",
    "barcode": "python-barcode",
    "Levenshtein": "python-Levenshtein",
    "sklearn": "scikit-learn",
}


def read_manifest(text: str) -> dict | None:
    """A manifest, or None when it cannot be read. It is a dict literal, read with ``ast.literal_eval``:
    never executed."""
    import ast

    try:
        manifest = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    return manifest if isinstance(manifest, dict) else None


def manifest_oca_repo(text: str) -> str:
    """The OCA repository a manifest names as its website, as OCA requires; an empty text if none."""
    website = str((read_manifest(text) or {}).get("website", ""))
    match = re.match(r"https?://(?:www\.)?github\.com/OCA/([A-Za-z0-9._-]+?)/?$", website.strip(), re.IGNORECASE)
    return match.group(1) if match else ""


def manifest_python_imports(text: str) -> list[str] | None:
    """The Python imports a manifest declares, or None when it cannot be read."""
    manifest = read_manifest(text)
    if manifest is None:
        return None
    external = manifest.get("external_dependencies") or {}
    names = external.get("python", []) if isinstance(external, dict) else []
    return [n for n in names if isinstance(n, str)]


def pip_names(imports: list[str]) -> tuple[str, ...]:
    """Pip distribution names for these imports, deduplicated, sorted."""
    out = {PIP_NAMES.get(name, name) for name in imports}
    return tuple(sorted((n for n in out if _PIP_RE.fullmatch(n)), key=str.lower))


_REQUIREMENT_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*"
    r"((?:(?:===|==|!=|<=|>=|~=|<|>)\s*[A-Za-z0-9.*+!_-]+\s*,?\s*)*)\s*$")


def pip_requirements(declared: list[str]) -> tuple[str, ...]:
    """What ``uv pip install`` takes for dependencies manifests declare.

    Up to 13.0 a manifest names what it imports (``OpenSSL``); from 14.0 OCA writes
    requirements (``cryptography<39``, ``schwifty==2024.4.0``). Both are what Odoo
    checks, so both are kept: an import name becomes its distribution, a
    requirement keeps its version. Anything else (an environment marker) is left to
    the step's own check."""
    out: set[str] = set()
    for dep in declared:
        match = _REQUIREMENT_RE.fullmatch(dep)
        if not match:
            continue
        name, spec = match.group(1), re.sub(r"\s+", "", match.group(2)).rstrip(",")
        out.add(f"{PIP_NAMES.get(name, name)}{spec}" if not spec else f"{name}{spec}")
    return tuple(sorted(out, key=str.lower))


# --- identifying the core --------------------------------------------------------------

def git_blob_id(data: bytes) -> str:
    """What ``git hash-object`` answers for this content."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 — git's id


def parse_raw_log(text: str) -> dict[tuple[str, str], str]:
    """``{(path, blob): first date}`` from ``git log --raw --no-abbrev --format=@%H %cs``.

    Split on the tab between the status and the path — splitting on whitespace
    took a field for the path and matched nothing. Merge commits contribute their
    lines too (``--diff-merges=separate``), because a version a merge produced is a
    version the branch had."""
    found: dict[tuple[str, str], str] = {}
    when = ""
    for line in text.splitlines():
        if line.startswith("@"):
            parts = line[1:].split()
            when = parts[1] if len(parts) > 1 else ""
            continue
        if not line.startswith(":") or "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        fields = meta.split()
        if len(fields) < 5:
            continue
        blob = fields[3]
        key = (path, blob)
        if key not in found or (when and when < found[key]):
            found[key] = when
    return found


def parse_ls_tree(text: str) -> dict[str, str]:
    """``{path: blob}`` from ``git ls-tree -r``."""
    tree = {}
    for line in text.splitlines():
        meta, sep, path = line.partition("\t")
        fields = meta.split()
        if sep and len(fields) == 3 and fields[1] == "blob":
            tree[path] = fields[2]
    return tree


def _ignored(path: str) -> bool:
    return path.endswith((".pyc", ".pyo")) or "/__pycache__/" in f"/{path}"


#: What the build of Odoo's packages appends to ``odoo/release.py``: its date and, in the 16.0
#: and later ones, the commit of each repository it was made from. Read in the packages of
#: nightly.odoo.com for 12.0 and 14.0-19.0; the script that writes it is not published.
_PACKAGE_STAMP = re.compile(r"\n*version \+= '-(\d{4})(\d\d)(\d\d)'(.*)\Z", re.S)

#: Files the build of a Debian package rewrites without changing what they hold
#: (``dh_strip_nondeterminism``), so their content is in no history.
_REWRITTEN = (".png", ".zip", ".gz", ".jar")

_ADDONS = ("addons/", "odoo/addons/")


@dataclass(frozen=True)
class Package:
    """A core installed from one of Odoo's packages, as its ``odoo/release.py`` says."""

    date: str
    heads: dict[str, str]             # repository -> commit; {} up to 15.0
    release: str                      # odoo/release.py as the repository has it


def package_stamp(release: str) -> Package | None:
    match = _PACKAGE_STAMP.search(release)
    if match is None:
        return None
    return Package("-".join(match.group(1, 2, 3)),
                   dict(re.findall(r"'([\w-]+)': '([0-9a-f]{40})'", match.group(4))),
                   release[:match.start()] + "\n")


def as_in_repository(client: dict[str, str], head: dict[str, str]) -> dict[str, str]:
    """A package's paths, as the repository has them. The build moves every module of
    ``addons/`` into ``odoo/addons/`` (``setup/package.py``, ``debian/rules``), beside the few
    the repository keeps there. Compared as they are, no module matched, and the closest
    commit was whichever had fewest files."""
    if any(p.startswith("addons/") for p in client):
        return client
    kept = {p.split("/")[2] for p in head if p.startswith("odoo/addons/")}
    return {p.removeprefix("odoo/") if p.startswith("odoo/addons/") and p.split("/")[2] not in kept
            and p.count("/") > 2 else p: blob for p, blob in client.items()}


def holds_framework(client: dict[str, str]) -> bool:
    """Whether the archive has Odoo's own code (``odoo/models.py`` and the rest), or only add-ons."""
    return any(not p.startswith(_ADDONS) for p in client if not _ignored(p))


def comparable(tree: dict[str, str], client: dict[str, str]) -> dict[str, str]:
    """The part of a commit's tree that the client's archive covers."""
    if holds_framework(client):
        return tree
    return {p: blob for p, blob in tree.items() if p.startswith(_ADDONS)}


def rewritten_by_the_build(client: dict[str, str], tree: dict[str, str]) -> tuple[str, ...]:
    return tuple(sorted(p for p, blob in client.items()
                        if p.endswith(_REWRITTEN) and tree.get(p, blob) != blob))


def collapse_modules(paths: tuple[str, ...], tree: dict[str, str]) -> list[str]:
    """Paths the commit does not have, a whole module it does not have as one (``addons/x/``)."""
    known = {_module_dir(p) for p in tree}
    return sorted({p if _module_dir(p) in known or not _module_dir(p) else _module_dir(p) for p in paths})


def _module_dir(path: str) -> str:
    match = re.match(r"((?:odoo/)?addons/[^/]+/)", path)
    return match.group(1) if match else ""


@dataclass(frozen=True)
class CoreVerdict:
    flavour: str                      # "odoo" | "ocb" | "patched" | "unidentified"
    commit: str                       # the closest commit ("" when there is none)
    differing: tuple[str, ...]        # files differing from that commit (client has both)
    patched: tuple[str, ...]          # differing files no history of either flavour has
    client_only: tuple[str, ...]      # files only the client has (not in that commit)


def core_identity(client: dict[str, str], flavour: str, commit: str, tree: dict[str, str],
                  histories: dict[str, dict[tuple[str, str], str]]) -> CoreVerdict:
    """What the client's core is, given the closest commit found by comparing trees.

    The comparison is against that commit, not the branch head: a core years
    behind the head differs from it in thousands of files (translations first),
    and walking the history of each of them took longer than any operator waits.
    Only the files that still differ from the closest commit are looked up in the
    histories: one found there is an older or newer version the branch had; one
    found nowhere is a local patch. A file only the client has is set apart."""
    client = {p: b for p, b in client.items() if not _ignored(p)}
    tree = {p: b for p, b in tree.items() if not _ignored(p)}
    differing = tuple(sorted(p for p, b in client.items() if p in tree and tree[p] != b))
    client_only = tuple(sorted(p for p in client if p not in tree))
    patched = tuple(p for p in differing
                    if not any((p, client[p]) in h for h in histories.values()))
    verdict = flavour if not patched else "patched"
    if not commit:
        verdict = "unidentified"
    return CoreVerdict(verdict, commit, differing, patched, client_only)


def sample(commits: list[str], count: int) -> list[str]:
    """About ``count`` commits spread evenly over the list, first and last included."""
    if len(commits) <= count:
        return list(commits)
    step = (len(commits) - 1) / (count - 1)
    return list(dict.fromkeys(commits[round(i * step)] for i in range(count)))


@dataclass(frozen=True)
class CommitMatch:
    commit: str
    differences: int
    client_only: tuple[str, ...]


def best_commit(client: dict[str, str],
                trees: list[tuple[str, dict[str, str]]]) -> CommitMatch | None:
    """The commit whose tree differs least from the client's core.

    Every file counts, on both sides: one the commit has differently or the client
    lacks, and one only the client has. Not counting the client's own files once
    made a 2006 commit — whose tree had no ``addons/`` of that shape at all — a
    perfect match. The client's own files are still reported apart (a stray
    backup is not a difference in Odoo); they only raise the true commit's count
    by their number. Compiled files are ignored on both sides."""
    client = {p: b for p, b in client.items() if not _ignored(p)}
    best: CommitMatch | None = None
    for commit, tree in trees:
        tree = {p: b for p, b in tree.items() if not _ignored(p)}
        only = tuple(sorted(p for p in client if p not in tree))
        diff = sum(1 for p, b in tree.items() if client.get(p) != b) + len(only)
        if best is None or diff < best.differences:
            best = CommitMatch(commit, diff, only)
    return best


# --- surveying what the copy can act on -------------------------------------------------

#: Read-only queries of the survey. Each names only columns every version from 12.0
#: to 18.0 has; the workflow runs a query only where its table exists.
SURVEY_SQL = {
    "crons": ("SELECT coalesce(cron_name, ''), interval_number || ' ' || interval_type, "
              "to_char(nextcall, 'YYYY-MM-DD HH24:MI'), "
              # Odoo stores it in UTC. Empty when it is still to come.
              "CASE WHEN nextcall <= now() AT TIME ZONE 'UTC' THEN "
              "floor(extract(epoch FROM (now() AT TIME ZONE 'UTC') - nextcall) / 86400)::int::text ELSE '' END "
              "FROM ir_cron WHERE active ORDER BY nextcall"),
    "queue": ("SELECT coalesce(channel, ''), state, count(*) FROM queue_job "
              "GROUP BY 1, 2 ORDER BY 1, 2"),
    "mail": ("SELECT state, count(*), coalesce(min(create_date)::date::text, ''), "
             "coalesce(max(create_date)::date::text, '') FROM mail_mail GROUP BY 1 ORDER BY 1"),
}
SURVEY_TABLES = {"crons": "ir_cron", "queue": "queue_job", "mail": "mail_mail"}


@dataclass(frozen=True)
class MailQueue:
    state: str
    count: int
    first: str
    last: str


def read_mail_queue(rows: list[list[str]]) -> list[MailQueue]:
    out = []
    for row in rows:
        if len(row) >= 4 and row[1].isdigit():
            out.append(MailQueue(row[0], int(row[1]), row[2], row[3]))
    return out


def overdue_crons(rows: list[list[str]]) -> list[list[str]]:
    """``[name, every, next call, days overdue]`` for the active crons past their call."""
    return [row[:4] for row in rows if len(row) >= 4 and row[3].isdigit()]


# --- modules along the chain ----------------------------------------------------------

_OCA_REMOTE_RE = re.compile(r"github\.com[:/]OCA/([A-Za-z0-9._-]+?)(?:\.git)?/?$")


def oca_repo(remote: str) -> str | None:
    """The OCA repository a remote URL names, or None when it is not OCA's."""
    match = _OCA_REMOTE_RE.search(remote.strip())
    return match.group(1) if match else None


def module_origin(directory: str, core_dirs: set[str], remotes: dict[str, str]) -> str:
    """``odoo`` from the core, ``oca`` from an OCA repository, ``custom`` otherwise."""
    if directory in core_dirs:
        return "odoo"
    return "oca" if oca_repo(remotes.get(directory, "")) else "custom"


@dataclass(frozen=True)
class Availability:
    module: str
    origin: str                      # "odoo" | "oca" | "custom"
    source_repo: str                 # the OCA repository at the source version, or ""
    names: tuple[str, ...]           # the name looked for at each step
    where: tuple[str, ...]           # "core", an OCA repository, "MISSING" or "port"
    merged_at: str = ""

    @property
    def gaps(self) -> tuple[int, ...]:
        return tuple(i for i, w in enumerate(self.where) if w == "MISSING")

    @property
    def moved(self) -> bool:
        """Found in an OCA repository it did not start in — Odoo's own modules
        included: one Odoo moves out of its core lands in a repository the client
        never used, and the chain has to clone it."""
        return any(w not in (self.source_repo, "MISSING", "core", "port") for w in self.where)


def repos_from_availability(tsv: str) -> list[str]:
    """Every OCA repository the availability table finds a module in, at any step:
    what the chain has to clone, including the ones modules move into later."""
    lines = tsv.splitlines()
    if not lines or not lines[0].startswith("module\t"):
        return []
    repos: set[str] = set()
    for line in lines[1:]:
        for cell in line.split("\t")[4:]:
            if cell not in ("core", "MISSING", "port", "") and _NAME_RE.fullmatch(cell):
                repos.add(cell)
    return sorted(repos)


def availability(installed: dict[str, tuple[str, str]], fates: list, steps: list[str],
                 found: dict[str, dict[str, str]]) -> list[Availability]:
    """Where each installed module's code is at each step, following its fate.

    ``installed`` is ``{module: (origin, source repository)}``; ``fates`` are
    ``preflight.ModuleFate``; ``found`` is ``{step: {module name: "core" | repo}}``.
    A merged module is looked for under its successor's name from the step of the
    merge; a custom module is not looked for — it is ported, not found."""
    hops: dict[str, list] = {}
    for fate in fates:
        if fate.kind in ("renamed", "merged"):
            hops.setdefault(fate.module, []).append(fate)
    rows = []
    for module, (origin, repo) in sorted(installed.items()):
        if origin == "custom":
            rows.append(Availability(module, origin, "", tuple(module for _ in steps),
                                     tuple("port" for _ in steps)))
            continue
        name, merged_at, names, where = module, "", [], []
        for step in steps:
            for hop in hops.get(module, []):
                if hop.version == step:
                    name = hop.successor
                    if hop.kind == "merged" and not merged_at:
                        merged_at = step
            names.append(name)
            where.append(found.get(step, {}).get(name, "MISSING"))
        rows.append(Availability(module, origin, repo, tuple(names), tuple(where), merged_at))
    return rows


# --- the client's own code, scanned ---------------------------------------------------

#: ``(name, pattern, control)``: each pattern must match its control line before any
#: scan is believed. A scan that found nothing because its pattern was broken would
#: read exactly like a clean one.
NETWORK_PATTERNS: tuple[tuple[str, str, str], ...] = (
    ("requests", r"\brequests\.(get|post|put|patch|delete|head|request|Session)\b",
     "r = requests.post(url, data=payload)"),
    ("urllib", r"\burllib(\.request|2)?\b", "from urllib.request import urlopen"),
    ("http.client", r"\bhttp\.client\b|\bhttplib\b", "import http.client"),
    ("smtplib", r"\bsmtplib\b", "server = smtplib.SMTP(host)"),
    ("ftplib", r"\bftplib\b", "from ftplib import FTP"),
    ("paramiko", r"\bparamiko\b|\bpysftp\b", "client = paramiko.SSHClient()"),
    ("soap", r"\bzeep\b|\bsuds\b", "from zeep import Client"),
    ("socket", r"\bsocket\.(socket|create_connection)\b", "s = socket.create_connection(addr)"),
    ("subprocess", r"\bsubprocess\b|\bos\.(system|popen)\b", "subprocess.run(['ls'])"),
    ("rpc", r"\bxmlrpc\b|\bjsonrpc\b", "import xmlrpc.client"),
    ("job-queue", r"\.with_delay\(", "record.with_delay().send()"),
    ("iap", r"\biap_jsonrpc\b|\biap_tools\b", "iap_tools.iap_jsonrpc(url, params=p)"),
)


def scanner_self_test() -> list[str]:
    """The patterns that fail to match their own control line. Empty means working."""
    return [name for name, pattern, control in NETWORK_PATTERNS
            if not re.search(pattern, control)]


def scan_skipped(relpath: str) -> bool:
    """Tests reach mocks and migrations run once: not what the module does."""
    parts = relpath.split("/")
    return "tests" in parts or "migrations" in parts


def scan_source(text: str) -> list[tuple[int, str, str]]:
    """``(line number, pattern name, line)`` for every line reading as a network call."""
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        for name, pattern, _control in NETWORK_PATTERNS:
            if re.search(pattern, line):
                hits.append((number, name, stripped[:160]))
                break
    return hits


def parse_repo_page(text: str) -> list[str] | None:
    """Repository names from one page of GitHub's organisation listing, or None."""
    try:
        page = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(page, list):
        return None
    return [r["name"] for r in page if isinstance(r, dict) and isinstance(r.get("name"), str)
            and _NAME_RE.fullmatch(r["name"])]


# --- rehearsing an uninstall -----------------------------------------------------------

# The rules live in retire.py, which the migration driver embeds: the rehearsal and the
# real uninstall before the chain name the same differences the same way.
UNINSTALL_ROWS_SQL = retire.ROWS_SQL
UNINSTALL_COLUMNS_SQL = retire.COLUMNS_SQL
UNINSTALL_INSTALLED_SQL = retire.INSTALLED_SQL
UNINSTALL_TRANSIENT_SQL = retire.TRANSIENT_SQL
UNINSTALL_RELATED_SQL = retire.RELATED_SQL
UNINSTALL_METADATA = retire.METADATA
UNINSTALL_KINDS = retire.KINDS
UninstallChange = retire.UninstallChange
diff_uninstall = retire.diff_uninstall
taken_along = retire.taken_along
model_table = retire.model_table
parse_counts = retire.parse_counts
parse_columns = retire.parse_columns


def owned_rows_sql(modules: list[str]) -> str:
    """Rows each model has through ``ir_model_data`` for these modules."""
    try:
        return retire.owned_rows_sql(modules)
    except ValueError as error:
        raise IntakeError([str(error)]) from error


def dependents_sql(modules: list[str]) -> str:
    """Every installed module that depends on these, directly or not: an uninstall
    takes them along. The first real intake reasoned from what each module owned,
    missed one, and would have dropped a field the client filled in."""
    names = [m for m in modules if MODULE_NAME_RE.fullmatch(m)]
    if not names:
        raise IntakeError(["no module name to find dependents of"])
    listed = ", ".join(f"'{m}'" for m in sorted(names))
    return (
        "WITH RECURSIVE dep(name) AS ("
        f"SELECT unnest(ARRAY[{listed}]::varchar[]) UNION "
        "SELECT m.name FROM ir_module_module m JOIN ir_module_module_dependency d "
        "ON d.module_id = m.id JOIN dep ON d.name = dep.name "
        "WHERE m.state IN ('installed', 'to upgrade')) "
        f"SELECT name FROM dep WHERE name NOT IN ({listed}) ORDER BY 1"
    )


def column_values_sql(columns: list[tuple[str, str]]) -> str:
    """How many rows hold a value, per ``(table, column)``: see ``retire.column_values_sql``."""
    try:
        return retire.column_values_sql(columns)
    except ValueError as error:
        raise IntakeError([str(error)]) from error


# --- auditing the client's own modules -------------------------------------------------

def _module_list(modules: list[str]) -> str:
    names = sorted(m for m in modules if MODULE_NAME_RE.fullmatch(m))
    if not names:
        raise IntakeError(["no module name to audit"])
    return ", ".join(f"'{m}'" for m in names)


def audit_models_sql(modules: list[str]) -> str:
    """``module, model, transient``: the models each module created (its first
    ``ir_model_data`` row), which is what its removal would take away."""
    return ("SELECT d.module, m.model, m.transient FROM ir_model m JOIN LATERAL (SELECT module "
            "FROM ir_model_data WHERE model = 'ir.model' AND res_id = m.id ORDER BY id LIMIT 1) d "
            f"ON true WHERE d.module IN ({_module_list(modules)}) ORDER BY 1, 2")


def audit_fields_sql(modules: list[str]) -> str:
    """``module, model, field, type, stored, related, relation table`` for the fields each
    module created, magic fields left out."""
    return ("SELECT d.module, f.model, f.name, f.ttype, f.store, coalesce(f.related, ''), "
            "coalesce(f.relation_table, '') FROM ir_model_fields f JOIN LATERAL (SELECT module "
            "FROM ir_model_data WHERE model = 'ir.model.fields' AND res_id = f.id ORDER BY id "
            f"LIMIT 1) d ON true WHERE d.module IN ({_module_list(modules)}) AND f.name NOT IN "
            "('id', 'create_uid', 'create_date', 'write_uid', 'write_date', 'display_name', "
            "'__last_update') ORDER BY 1, 2, 3")


def audit_reports_sql(modules: list[str]) -> str:
    """``module, report, model, in the Print menu, namespace, print name``: documents whose
    QWeb template belongs to a module, and the namespace their action is registered under."""
    return ("SELECT split_part(r.report_name, '.', 1), r.report_name, r.model, "
            "r.binding_model_id IS NOT NULL, coalesce(d.module, ''), coalesce(r.print_report_name, "
            "'') FROM ir_act_report_xml r LEFT JOIN ir_model_data d ON d.model = "
            "'ir.actions.report' AND d.res_id = r.id WHERE split_part(r.report_name, '.', 1) IN "
            f"({_module_list(modules)}) ORDER BY 1, 2")


def audit_dependents_sql(modules: list[str]) -> str:
    """``module, installed dependent``."""
    return ("SELECT d.name, m.name FROM ir_module_module_dependency d JOIN ir_module_module m "
            f"ON m.id = d.module_id WHERE d.name IN ({_module_list(modules)}) AND m.state IN "
            "('installed', 'to upgrade') ORDER BY 1, 2")


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def audit_field_sql(table: str, column: str, since: str, dated: bool) -> str:
    """``filled, filled since, last``: rows holding a value (not ``false``, not ``''``),
    those written since the date, and the last such write."""
    if not (_NAME_RE.fullmatch(table) and re.fullmatch(r"[A-Za-z0-9_]+", column)
            and _DATE_RE.fullmatch(since)):
        raise IntakeError([f"not a table, column or date: {table}.{column} {since}"])
    value = f"{_ident(column)} IS NOT NULL AND {_ident(column)}::text NOT IN ('false', '')"
    if not dated:
        return f"SELECT count(*) FILTER (WHERE {value}), '', '' FROM public.{_ident(table)}"
    return (f"SELECT count(*) FILTER (WHERE {value}), count(*) FILTER (WHERE {value} AND "
            f"write_date >= '{since}'), coalesce(max(write_date) FILTER (WHERE {value})::date"
            f"::text, '') FROM public.{_ident(table)}")


def audit_table_sql(table: str, since: str, dated: bool) -> str:
    """``rows, rows written since, last write``."""
    if not (_NAME_RE.fullmatch(table) and _DATE_RE.fullmatch(since)):
        raise IntakeError([f"not a table or date: {table} {since}"])
    if not dated:
        return f"SELECT count(*), '', '' FROM public.{_ident(table)}"
    return (f"SELECT count(*), count(*) FILTER (WHERE write_date >= '{since}'), "
            f"coalesce(max(write_date)::date::text, '') FROM public.{_ident(table)}")


def print_name_prefix(expression: str) -> str:
    """The literal a document's PDF name starts with, from its ``print_report_name``
    (``'ACME invoice - %s' % (object.name)`` gives ``ACME invoice - ``); "" when the
    expression does not start with one, so no attachment is attributed by guesswork."""
    match = re.match(r"""\s*(['"])([^'"%]{6,})""", expression or "")
    return match.group(2) if match else ""


#: A request for a document, in an Odoo (werkzeug) or a proxy (combined) access log.
_PRINT_RE = re.compile(r'"(?:GET|POST) /report/(?:pdf|html)/([A-Za-z0-9_.]+)/')
#: How the web client downloads every PDF. The document's name is in the body, which no log has.
_DOWNLOAD_RE = re.compile(r'"(?:GET|POST) /report/download[ ?]')
_ODOO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}) ")
_COMBINED_DATE_RE = re.compile(r"\[(\d{2})/([A-Za-z]{3})/(\d{4}):")
_MONTHS = {m: i for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def _log_day(line: str) -> str:
    """The date of a line of an access log, or an empty text."""
    odoo = _ODOO_DATE_RE.match(line)
    if odoo:
        return odoo.group(1)
    combined = _COMBINED_DATE_RE.search(line)
    if combined and combined.group(2) in _MONTHS:
        return f"{combined.group(3)}-{_MONTHS[combined.group(2)]:02d}-{combined.group(1)}"
    return ""


def unnamed_downloads(log: str, since: str) -> int:
    """PDFs downloaded since the date, or undated, without a word of which document."""
    return sum((_log_day(line) or since) >= since for line in log.splitlines() if _DOWNLOAD_RE.search(line))


def report_prints(log: str, since: str) -> dict[str, tuple[int, int]]:
    """``{document: (prints since the date, undated prints)}`` from an access log.

    Odoo stores nothing when a document is printed, and a production log at
    ``log_level = warn`` records no request; a proxy's access log does. A line whose
    date cannot be read is counted apart rather than guessed."""
    out: dict[str, list[int]] = {}
    for line in log.splitlines():
        match = _PRINT_RE.search(line)
        if not match:
            continue
        counts = out.setdefault(match.group(1), [0, 0])
        day = _log_day(line)
        if not day:
            counts[1] += 1
        elif day >= since:
            counts[0] += 1
    return {name: (c[0], c[1]) for name, c in out.items()}


@dataclass(frozen=True)
class AuditRow:
    module: str
    kind: str       # field, model, wizard, m2m, related, document, dependent
    subject: str
    total: str = ""
    since: str = ""
    last: str = ""
    note: str = ""


def audit_label(rows: list[AuditRow], since: str) -> str:
    """What a module's evidence alone says about its use:

    - *in use*: a value, a row or a print dated since the date;
    - *in use, undated*: no dated use, but a wizard was opened or a many2many link is set.
      A sequence counts openings, not when, and a link table has no dates; hidden menus
      set years ago are in effect today;
    - *prints unknown*: nothing else says it is used, and the log has PDF downloads that do not
      name their document (``since`` is ``?``);
    - *not used since <date>*: it holds data, none of it written since;
    - *no data*: nothing it created holds anything. Files its code writes as attachments,
      rather than through a document, are not attributed to it."""
    def some(value: str) -> bool:
        return value not in ("", "0", "?")

    if any(r.kind in ("field", "model", "document") and some(r.since) for r in rows):
        return "in use"
    if any(r.kind in ("wizard", "m2m") and some(r.total) for r in rows):
        return "in use, undated"
    if any(r.kind == "document" and r.since == "?" for r in rows):
        return "prints unknown"
    if any(r.kind in ("field", "model", "document") and some(r.total) for r in rows):
        return f"not used since {since}"
    return "no data"


# --- bank statement lines imported twice (sources up to 13.0) ---------------------------

#: Up to 13.0 an unreconciled statement line has no journal item: whether a line is
#: reconciled is whether any journal item points at it.
_BANK_LINES_CTE = """
WITH rec AS (
    SELECT DISTINCT statement_line_id AS id FROM account_move_line
    WHERE statement_line_id IS NOT NULL
), fp AS (
    SELECT l.id, l.statement_id AS st, l.journal_id AS j, l.date, l.amount,
           md5(concat_ws('|', l.journal_id, l.date, l.amount, l.name, l.ref, l.note,
                         l.partner_name)) AS f,
           rec.id IS NOT NULL AS rec
    FROM account_bank_statement_line l LEFT JOIN rec ON rec.id = l.id
), sc AS (
    SELECT s.id AS st, round(s.balance_start + coalesce(sum(fp.amount), 0)
                             - s.balance_end_real, 2) = 0 AS ok
    FROM account_bank_statement s LEFT JOIN fp ON fp.st = s.id
    GROUP BY s.id, s.balance_start, s.balance_end_real
)"""

#: One row per copy beyond the kept one: ``kind, line, statement, journal, date,
#: amount, kept line``. One SELECT, because the reader may not create temporary tables.
BANK_DUPLICATES_SQL = _BANK_LINES_CTE + """, day AS (
    SELECT fp.st, fp.j, fp.date, md5(string_agg(fp.f, ',' ORDER BY fp.f)) AS s,
           sum(fp.amount) AS net
    FROM fp GROUP BY 1, 2, 3
), eod AS (
    SELECT day.*, round(s.balance_start + sum(day.net) OVER (PARTITION BY day.st
                                                             ORDER BY day.date), 2) AS bal
    FROM day JOIN account_bank_statement s ON s.id = day.st
), twice AS (
    SELECT DISTINCT a.st, a.date, a.s FROM eod a
    JOIN eod b ON b.j = a.j AND b.date = a.date AND b.s = a.s AND b.bal = a.bal AND b.st <> a.st
    JOIN sc sa ON sa.st = a.st AND sa.ok JOIN sc sb ON sb.st = b.st AND sb.ok
), occ AS (
    SELECT twice.s, fp.*, row_number() OVER (PARTITION BY fp.st, fp.f ORDER BY fp.id) AS k
    FROM twice JOIN fp ON fp.st = twice.st AND fp.date = twice.date
), ranked AS (
    SELECT occ.*,
           row_number() OVER w AS r,
           first_value(occ.id) OVER w AS kept
    FROM occ WINDOW w AS (PARTITION BY occ.j, occ.date, occ.s, occ.f, occ.k
                          ORDER BY occ.rec DESC, occ.id)
)
SELECT CASE WHEN ranked.rec THEN 'reconciled twice' ELSE 'duplicate' END, ranked.id, ranked.st,
       aj.code, ranked.date, ranked.amount, ranked.kept
FROM ranked JOIN account_journal aj ON aj.id = ranked.j
WHERE ranked.r > 1 ORDER BY ranked.date, ranked.id"""

#: ``statements, statements matching their file, lines, unreconciled lines,
#: unreconciled lines after their company's latest lock date``.
BANK_LINES_STATS_SQL = _BANK_LINES_CTE + """
SELECT (SELECT count(*) FROM sc), (SELECT count(*) FROM sc WHERE ok), count(*),
       count(*) FILTER (WHERE NOT fp.rec),
       count(*) FILTER (WHERE NOT fp.rec AND fp.date > coalesce(
           greatest(c.fiscalyear_lock_date, c.period_lock_date), '0001-01-01'))
FROM fp JOIN account_bank_statement s ON s.id = fp.st JOIN res_company c ON c.id = s.company_id"""


@dataclass(frozen=True)
class BankCopy:
    kind: str       # "duplicate" | "reconciled twice"
    line: int
    statement: int
    journal: str
    date: str
    amount: str
    kept: int


def parse_bank_copies(rows: list[list[str]]) -> list[BankCopy]:
    return [BankCopy(r[0], int(r[1]), int(r[2]), r[3], r[4], r[5], int(r[6]))
            for r in rows if len(r) >= 7]


def bank_duplicates_sql(copies: list[BankCopy]) -> str:
    """SQL that deletes the duplicates, for a working copy's first pre hook.

    Guarded line by line, so it is idempotent and harmless on a later copy: a line
    goes only while no journal item points at it and its kept twin still exists with
    the same content. A movement reconciled twice is never in it."""
    pairs = [(c.line, c.kept) for c in copies if c.kind == "duplicate"]
    if not pairs:
        return "-- No bank statement line imported twice.\n"
    values = ",\n    ".join(f"({line}, {kept})" for line, kept in pairs)
    return f"""-- Bank statement lines imported twice: {len(pairs)} unreconciled copies, each
-- proven by two statements that match the bank's balances and hold the same day with
-- the same end-of-day balance. Run on a working copy before the chain, never on the
-- reference or production.
DELETE FROM account_bank_statement_line d
USING (VALUES
    {values}
) AS v(line, kept), account_bank_statement_line k
WHERE d.id = v.line AND k.id = v.kept
  AND NOT EXISTS (SELECT 1 FROM account_move_line m WHERE m.statement_line_id = d.id)
  AND (k.journal_id, k.date, k.amount, k.name, k.ref, k.note, k.partner_name)
      IS NOT DISTINCT FROM (d.journal_id, d.date, d.amount, d.name, d.ref, d.note, d.partner_name);
"""


def _flat(column: str) -> str:
    """A text column on one line: psql's rows are split on tabs and newlines."""
    return rf"regexp_replace(coalesce({column}::text, ''), '[\t\n\r]+', ' ', 'g')"


#: ``line, journal, date, amount, label, reference, partner, note, statement, kept``:
#: the unreconciled lines dated on or before their company's lock date. ``kept`` is
#: ``t`` when the exact amount matches an open receivable or payable item of the same
#: partner: it may be money never registered, and stays.
BANK_LOCKED_SQL = _BANK_LINES_CTE + f""", lock AS (
    SELECT id, greatest(fiscalyear_lock_date, period_lock_date) AS day FROM res_company
), open_item AS (
    SELECT DISTINCT aml.partner_id, abs(aml.amount_residual) AS amount
    FROM account_move_line aml JOIN account_account aa ON aa.id = aml.account_id
    WHERE aa.internal_type IN ('receivable', 'payable') AND NOT aml.reconciled
      AND aml.amount_residual <> 0 AND aml.partner_id IS NOT NULL
)
SELECT l.id, aj.code, l.date, l.amount, {_flat("l.name")}, {_flat("l.ref")},
       {_flat("l.partner_name")}, {_flat("l.note")}, l.statement_id,
       EXISTS (SELECT 1 FROM open_item o WHERE o.partner_id = l.partner_id
               AND o.amount = abs(l.amount))
FROM fp JOIN account_bank_statement_line l ON l.id = fp.id
JOIN account_bank_statement s ON s.id = fp.st JOIN lock ON lock.id = s.company_id
JOIN account_journal aj ON aj.id = fp.j
WHERE NOT fp.rec AND lock.day IS NOT NULL AND fp.date <= lock.day
ORDER BY l.date, l.id"""


@dataclass(frozen=True)
class LockedLine:
    line: int
    journal: str
    date: str
    amount: str
    label: str
    ref: str
    partner: str
    note: str
    statement: int
    kept: bool


def parse_locked_lines(rows: list[list[str]], duplicates: set[int]) -> list[LockedLine]:
    """The closed-period unreconciled lines, less the certain duplicates (which go
    anyway). The query flattens tabs and newlines in the text columns."""
    return [LockedLine(int(r[0]), r[1], r[2], r[3], r[4], r[5], r[6], r[7], int(r[8]), r[9] == "t")
            for r in rows if len(r) == 10 and r[0].isdigit() and int(r[0]) not in duplicates]


def locked_lines_sql(lines: list[LockedLine]) -> str:
    """SQL that leaves the closed-period unreconciled lines behind, for a working copy's
    first pre hook, **only** on the client's accountant's decision. Guarded line by
    line: still no journal item, still on or before the company's lock date."""
    ids = [x.line for x in lines if not x.kept]
    if not ids:
        return "-- No unreconciled statement line of a closed period to leave behind.\n"
    listed = ",\n    ".join(", ".join(str(i) for i in ids[k:k + 12]) for k in range(0, len(ids), 12))
    return f"""-- OPTIONAL. Unreconciled bank statement lines of closed periods: {len(ids)} lines, delivered
-- to the client in bank-locked-unreconciled.tsv. Apply only if the client's accountant chose
-- not to carry them into the new version. Run on a working copy before the chain, never on
-- the reference or production.
DELETE FROM account_bank_statement_line d
USING account_bank_statement s, res_company c
WHERE d.id IN (
    {listed}
)
  AND s.id = d.statement_id AND c.id = s.company_id
  AND d.date <= greatest(c.fiscalyear_lock_date, c.period_lock_date)
  AND NOT EXISTS (SELECT 1 FROM account_move_line m WHERE m.statement_line_id = d.id);
"""


# --- journal codes the target refuses ------------------------------------------------------

#: ``id, company, code, name, type, active, entries, last entry``. The name is read as
#: text, whatever the version stores it as.
JOURNAL_CODES_SQL = f"""
SELECT j.id, j.company_id, j.code, {_flat("j.name")}, j.type, j.active, count(m.id), max(m.date)
FROM account_journal j LEFT JOIN account_move m ON m.journal_id = j.id
GROUP BY j.id, j.company_id, j.code, j.name, j.type, j.active ORDER BY j.company_id, j.code, j.id"""

JOURNAL_CODE_RE = re.compile(r"^[A-Za-z0-9]{1,5}$")


@dataclass(frozen=True)
class JournalCode:
    id: int
    company: int
    code: str
    name: str
    type: str
    active: bool
    entries: int
    last: str
    group: str       # "shared" (breaks the constraint) | "confusable" | "operator"
    proposed: str    # "" for the journal that keeps its code


def _proposal(code: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Z0-9]", "", code.upper()) or "J"
    for n in range(1, 1000):
        digits = str(n)
        candidate = base[: 5 - len(digits)] + digits
        if candidate.upper() not in used:
            used.add(candidate.upper())
            return candidate
    raise ValueError(f"no free code for {code!r}")  # pragma: no cover - 999 codes


def journal_code_plan(rows: list[list[str]], edits: dict[int, str] | None = None
                      ) -> tuple[list[JournalCode], list[str]]:
    """``(plan, problems)``: per company, the journals that share a code or whose codes
    differ only by case or spaces. The one with most entries keeps its code (lowest id
    on a tie); every other gets the operator's code from ``edits`` or a proposal.

    ``edits`` may also name any other journal, the one keeping a group's code included:
    a readable scheme is the operator's to choose. A code equal to the current one renames
    nothing, and a code another journal holds now is refused, because the guarded SQL
    renames one journal at a time and a chain would depend on the order."""
    edits = edits or {}
    journals = [(int(r[0]), int(r[1]), r[2], r[3], r[4], r[5] == "t", int(r[6] or 0), r[7])
                for r in rows if len(r) >= 8 and r[0].isdigit() and r[1].isdigit()]
    by_company: dict[int, list] = {}
    for j in journals:
        by_company.setdefault(j[1], []).append(j)
    plan: list[JournalCode] = []
    problems: list[str] = []

    def operator_code(journal) -> str:
        code = edits[journal[0]].strip()
        if code == journal[2]:
            return ""
        if not JOURNAL_CODE_RE.fullmatch(code):
            problems.append(f"journal {journal[0]}: {code!r} is not 1 to 5 letters or digits")
        return code

    for company, members in sorted(by_company.items()):
        used = {m[2].strip().upper() for m in members} | {
            e.strip().upper() for jid, e in edits.items() if any(m[0] == jid for m in members)}
        groups: dict[str, list] = {}
        for m in members:
            groups.setdefault(m[2].strip().upper(), []).append(m)
        renamed: dict[int, str] = {}
        grouped: set[int] = set()
        for key, group in sorted(groups.items()):
            if len(group) < 2:
                continue
            kind = "shared" if len({m[2] for m in group}) < len(group) else "confusable"
            keeper = sorted(group, key=lambda m: (-m[6], m[0]))[0]
            for m in sorted(group, key=lambda m: m[0]):
                grouped.add(m[0])
                if m[0] in edits:
                    proposed = operator_code(m)
                elif m is keeper:
                    proposed = ""
                else:
                    proposed = _proposal(key, used)
                if proposed:
                    renamed[m[0]] = proposed
                plan.append(JournalCode(m[0], company, m[2], m[3], m[4], m[5], m[6], m[7], kind,
                                        proposed))
        for m in sorted(members, key=lambda m: m[0]):
            if m[0] in grouped or m[0] not in edits:
                continue
            proposed = operator_code(m)
            if proposed:
                renamed[m[0]] = proposed
                plan.append(JournalCode(m[0], company, m[2], m[3], m[4], m[5], m[6], m[7],
                                        "operator", proposed))
        current = {m[0]: m[2].strip().upper() for m in members}
        final = {m[0]: renamed.get(m[0], m[2]).strip().upper() for m in members}
        for jid, code in renamed.items():
            holder = [other for other, c in current.items() if other != jid and c == code.upper()]
            if holder:
                problems.append(f"journal {jid}: {code!r} is journal {holder[0]}'s current code in "
                                f"company {company}; choose a code no journal has now")
                continue
            clash = [other for other, c in final.items() if other != jid and c == code.upper()]
            if clash:
                problems.append(f"journal {jid}: {code!r} is also journal {clash[0]}'s code in "
                                f"company {company}")
    return plan, problems


def journal_codes_sql(plan: list[JournalCode]) -> str:
    """SQL that renames the codes, for a working copy's first pre hook. It changes the
    column only, so no sequence and no entry number moves, and only while the journal
    still has its old code and no journal of its company has the new one."""
    moves = [j for j in plan if j.proposed]
    if not moves:
        return "-- No journal code to rename.\n"
    body = []
    for j in moves:
        old = j.code.replace("'", "''")
        body.append(f"UPDATE account_journal SET code = '{j.proposed}' WHERE id = {j.id} "
                    f"AND code = '{old}'\n  AND NOT EXISTS (SELECT 1 FROM account_journal o "
                    f"WHERE o.company_id = {j.company} AND o.code = '{j.proposed}');")
    return (f"-- Journal codes the target refuses: {len(moves)} renamed, so the 15.0 step can add\n"
            "-- unique (company_id, code). The code column only: no sequence or entry number moves.\n"
            + "\n".join(body) + "\n")
