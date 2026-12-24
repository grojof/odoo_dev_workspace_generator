"""Domain model: workspaces, instances, and version facts.

Pure data + validation, no I/O and no execution (that lives in ``system``). A
``WorkspaceConfig`` is loaded from / saved to a JSON profile; everything derived
(paths, ports, per-version Python) is computed here so ``planners`` stay pure.

Version facts live in one authoritative support matrix (``ODOO_SUPPORT`` plus
``SUPPORTED_HOSTS``), where every bound carries the evidence behind it. See
``docs/reference/support-matrix.md`` for the sources and the procedure that re-derives
them.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from .i18n import tf

if TYPE_CHECKING:
    from .intake import IntakeRecord

# Workspace/client name: a short lowercase identifier reused for dirs, DB names,
# and instance names, so it must be filesystem- and PostgreSQL-safe.
WORKSPACE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

# The development PostgreSQL role shared by workspaces and migration environments,
# and the one `provision apply` creates by default. Loopback auth is `trust`, so a
# role per workspace would isolate nothing and only need another `sudo` step.
DEFAULT_DB_ROLE = "odoo"
# A role is interpolated into SQL and written through shell heredocs, so only a
# plain unquoted identifier is accepted (lowercase: unquoted names fold to it;
# 63 bytes: NAMEDATALEN - 1).
DB_ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
# A database name as Odoo's own database manager accepts it (DBNAME_PATTERN in
# addons/web/controllers/main.py on 14, database.py on 19).
DB_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")

# An Odoo module (add-on) directory name: a Python identifier, as Odoo imports it.
MODULE_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")
# An OCA repository name as it appears in github.com/OCA/<repo>: never a path.
OCA_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# A PostgreSQL host: a DNS name or an IPv4/IPv6 literal, nothing a shell or an
# odoo.conf line could misread.
#: A git address: https, ssh in either form, or a path on this host. No user or password in an https one:
#: git would keep it in the clone's configuration, and this tool would show it in the plan.
GIT_URL_RE = re.compile(
    r"^(https://[A-Za-z0-9.-]+(:\d+)?/|ssh://([\w.-]+@)?[A-Za-z0-9.-]+(:\d+)?/|[\w][\w.-]*@[A-Za-z0-9.-]+:|/)"
    r"[\w./~+-]*[\w~+-]/?$", re.ASCII)
#: Before a git command that reaches a server. The tool runs it with its output captured, so a question about
#: a password or an unknown host would wait for ever for an answer nobody was asked for.
GIT_NEVER_ASKS = 'GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh} -o BatchMode=yes"'
#: What ``git check-ref-format`` accepts, less what a branch of modules never needs.
GIT_BRANCH_RE = re.compile(r"^(?!.*(\.\.|//|\.lock$))[A-Za-z0-9][\w./-]*[\w-]$", re.ASCII)
DB_HOST_RE = re.compile(r"^([A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?|[0-9A-Fa-f:.]{2,45})$")

# OpenUpgrade changed layout at 14: up to 13 the checkout is a full Odoo fork
# whose migration scripts live inside each add-on; from 14 it is an add-on
# collection with scripts under openupgrade_scripts/scripts.
LEGACY_LAYOUT_MAX_MAJOR = 13

# The OpenUpgrade migration chain runs one step per version, in order, no skips.
MIGRATION_CHAIN: tuple[str, ...] = (
    "12.0", "13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0",
)

# What a workspace hosts: one version more, which OpenUpgrade does not migrate to yet
# (its 20.0 branch has no scripts for base, account or stock on 2026-12-24).
WORKSPACE_VERSIONS: tuple[str, ...] = (*MIGRATION_CHAIN, "20.0")


def version_error(version: object, supported: tuple[str, ...] = WORKSPACE_VERSIONS) -> str | None:
    """Why ``version`` is not a supported Odoo version string, or None.

    Exactly one of the ``supported`` ``NN.0`` strings: a version ends up in paths,
    generated scripts and ``odoo.conf``, so anything looser (``18``,
    ``18.0$(…)``) is refused here rather than quoted everywhere downstream."""
    if isinstance(version, str) and version in supported:
        return None
    return tf("Invalid Odoo version: {!r} (supported: {}).", version, ", ".join(supported))


def _port_error(label: str, value: object, highest: int = 65535) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= highest:
        return None
    return tf("Invalid {}: {!r} (a whole number from 1 to {}).", label, value, highest)

#: PostgreSQL's own default port: what a server is assumed to listen on when the
#: host's cluster layout cannot tell.
DEFAULT_DB_PORT = 5432


def parse_pg_lsclusters(text: str) -> list[tuple[int, int, bool]]:
    """``[(major, port, online), …]`` from ``pg_lsclusters --no-header``."""
    clusters = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit() and parts[2].isdigit():
            clusters.append((int(parts[0]), int(parts[2]), parts[3].startswith("online")))
    return clusters


def local_cluster_port(clusters: list[tuple[int, int, bool]] | None) -> int:
    """The port of the host's own cluster. On WSL 2 every distribution shares one
    network, so loopback 5432 may be another distribution's server, and Ubuntu
    then gives a new cluster the next free port: the host's layout is asked, not
    the network. One cluster: its port, online or not. Several: the one online,
    when exactly one is. Otherwise PostgreSQL's default."""
    if not clusters:
        return DEFAULT_DB_PORT
    if len(clusters) == 1:
        return clusters[0][1]
    online = [port for _major, port, is_online in clusters if is_online]
    return online[0] if len(online) == 1 else DEFAULT_DB_PORT


def odoo_major(version: str) -> int:
    """Parse the major from an Odoo version string (``18.0`` → ``18``)."""
    match = re.search(r"\d+", version or "")
    if not match:
        raise ValueError(f"Unparseable Odoo version: {version!r}")
    return int(match.group(0))


# Odoo <= 16 imports ``pkg_resources`` at startup (odoo/modules/module.py), which
# setuptools removed in 81. Which setuptools a venv ends up with depends on the
# interpreter: Python 3.8 resolves 75.x and works by luck, while 3.10+ resolves
# 81+ and Odoo dies with ModuleNotFoundError before it starts. Every venv built for
# such a version — workspace or migration — pins it; setuptools itself recommends
# "pin to Setuptools<81" for pkg_resources users.
PKG_RESOURCES_LAST_MAJOR = 16
SETUPTOOLS_PIN = "setuptools<81"
# Odoo <= 13 requires ``vatnumber==1.2``, whose setup.py still passes ``use_2to3``,
# which setuptools removed in 58; it builds against the venv's own setuptools.
USE_2TO3_LAST_MAJOR = 13
SETUPTOOLS_2TO3_PIN = "setuptools<58"


def setuptools_requirement(version: str) -> str:
    """The setuptools requirement a workspace venv for ``version`` installs."""
    major = odoo_major(version)
    if major <= USE_2TO3_LAST_MAJOR:
        return SETUPTOOLS_2TO3_PIN
    if major <= PKG_RESOURCES_LAST_MAJOR:
        return SETUPTOOLS_PIN
    return "setuptools"


# Requirements a workspace venv installs in place of one its Odoo branch pins,
# as ``{major: (dropped project, replacement requirement)}``. Odoo 12 pins
# ``pyldap==2.4.28``, a fork PyPI marks "DEPRECATED; use python-ldap instead"
# (merged back as python-ldap 3.0) that does not build on uv's Python 3.8: its
# setup.py passes runtime_library_dirs, which distutils renders as ``-R`` for
# that interpreter's ``cc``. python-ldap 3.1.0 is what Odoo 13 pins for the same
# ``ldap`` module.
REQUIREMENT_SUBSTITUTES: dict[int, tuple[str, str]] = {
    12: ("pyldap", "python-ldap==3.1.0"),
}


def requirement_substitute(version: str) -> tuple[str, str] | None:
    """``(dropped project, replacement)`` for a version's requirements, if any."""
    return REQUIREMENT_SUBSTITUTES.get(odoo_major(version))


# An interpreter an operator may name: CPython 3.N, as uv and the venv tools take it.
PYTHON_VERSION_RE = re.compile(r"^3\.[0-9]{1,2}$")


def python_version_error(python: object) -> str | None:
    """Why ``python`` is not a ``3.N`` interpreter version, or None."""
    if isinstance(python, str) and PYTHON_VERSION_RE.fullmatch(python):
        return None
    return tf("Invalid Python version: {!r} (expected e.g. 3.10).", python)


def python_tuple(python: str) -> tuple[int, ...]:
    """``"3.10"`` → ``(3, 10)``, so Python versions compare numerically rather
    than as strings (where ``"3.9" > "3.10"``)."""
    try:
        return tuple(int(part) for part in str(python).split(".") if part != "")
    except ValueError as exc:
        raise ValueError(f"Unparseable Python version: {python!r}") from exc


# --- support matrix ---------------------------------------------------------
# The single authoritative declaration of what this tool supports. Every
# operator-facing surface reads its bounds from here and none restates them, so
# changing a bound here changes every surface. Each bound carries the evidence
# backing it, because only Odoo 19 states a Python *maximum* outright: the rest
# are derived from each branch's own requirements, and output must never pass a
# derived bound off as an official Odoo requirement.
#
# The sources, their precedence and the procedure that re-derives them live in
# docs/reference/support-matrix.md; tools/verify_support_matrix.py checks this data
# against them.

OFFICIAL = "official"  # stated outright by Odoo or by the distribution
DERIVED = "derived"    # deduced from an official artifact (e.g. requirements.txt)
UNTESTED = "untested"  # no source states it and this project has not validated it

EVIDENCE_TIERS: tuple[str, ...] = (OFFICIAL, DERIVED, UNTESTED)

# Source URL shapes. The documentation layout changed twice across the supported
# range, which is why the era is resolved rather than assumed — and why the
# repository, not the manual, is the primary source (13.0's page is a stub).
ODOO_SETUP_PY_URL = "https://raw.githubusercontent.com/odoo/odoo/{version}/setup.py"
ODOO_RELEASE_PY_URL = "https://raw.githubusercontent.com/odoo/odoo/{version}/odoo/release.py"
# 15.0-18.0 declare MIN_PY_VERSION / MAX_PY_VERSION here; 19.0 moved them to release.py.
ODOO_INIT_PY_URL = "https://raw.githubusercontent.com/odoo/odoo/{version}/odoo/__init__.py"
ODOO_REQUIREMENTS_URL = "https://raw.githubusercontent.com/odoo/odoo/{version}/requirements.txt"
_DOCS_SETUP_ERA = "https://www.odoo.com/documentation/{version}/setup/install.html"
_DOCS_INSTALL_ERA = "https://www.odoo.com/documentation/{version}/administration/install/source.html"
_DOCS_ON_PREMISE_ERA = (
    "https://www.odoo.com/documentation/{version}/administration/on_premise/source.html"
)


def odoo_docs_url(version: str) -> str:
    """The official source-install page for an Odoo version, picking the URL
    layout of its era (12/13, 14, then 15+)."""
    major = odoo_major(version)
    if major <= 13:
        template = _DOCS_SETUP_ERA
    elif major == 14:
        template = _DOCS_INSTALL_ERA
    else:
        template = _DOCS_ON_PREMISE_ERA
    return template.format(version=version)


@dataclass(frozen=True)
class Bound:
    """A support bound plus the evidence behind it. ``value is None`` means no
    source states the bound at all (tier ``untested``)."""

    value: str | None
    tier: str
    source: str

    @property
    def is_official(self) -> bool:
        return self.tier == OFFICIAL

    def describe(self) -> str:
        """Operator-facing text. A derived or untested bound always says so, so
        it cannot read as something Odoo requires."""
        if self.value is None:
            return f"not stated — {self.source}"
        if self.tier == OFFICIAL:
            return self.value
        return f"{self.value} ({self.tier}: {self.source})"


@dataclass(frozen=True)
class VersionSupport:
    """What the project supports for one Odoo version: the Python range Odoo
    declares (or that its own requirements imply), the interpreter this project
    recommends and has built with, and the PostgreSQL floor."""

    version: str
    python_min: Bound
    python_max: Bound
    postgres_min: Bound
    recommended_python: str | None
    acquisition: str  # "uv" — every version runs on a uv-provided interpreter

    @property
    def major(self) -> int:
        return odoo_major(self.version)

    @property
    def is_native(self) -> bool:
        return self.acquisition == "uv"

    def python_range_text(self) -> str:
        """e.g. ``3.10 – 3.14 (official)`` or ``3.7 – 3.12 (derived: …)``."""
        upper = self.python_max.describe() if self.python_max.value else "no maximum stated"
        return f"{self.python_min.describe()} – {upper}"

    def python_in_range(self, python: str) -> bool:
        """Whether a concrete interpreter falls inside the declared range. An
        unstated maximum bounds nothing, so only the floor applies."""
        candidate = python_tuple(python)
        if self.python_min.value and candidate < python_tuple(self.python_min.value):
            return False
        if self.python_max.value and candidate > python_tuple(self.python_max.value):
            return False
        return True


def _official_docs(version: str) -> str:
    return f"Odoo {version} source install — {odoo_docs_url(version)}"


def _official_setup(version: str) -> str:
    return f"odoo/odoo@{version} setup.py python_requires"


def _declared_max(version: str) -> str:
    return f"odoo/odoo@{version} odoo/__init__.py MAX_PY_VERSION"


def _derived_requirements(version: str, distro: str) -> str:
    return (
        f"odoo/odoo@{version} requirements.txt — newest interpreter bucket targets {distro}"
    )


# Python minima are the documented floors (all confirmed against each branch's
# setup.py). Maxima are the ones Odoo declares (MAX_PY_VERSION: odoo/__init__.py in
# 15.0-18.0, odoo/release.py in 19.0); only 14.0, which declares none, takes the
# newest interpreter bucket of its requirements.txt, read through the distribution
# its comment names. Where both exist the declared value wins: 16.0's requirements
# reach Debian 13's 3.13 while it declares 3.12 (above it Odoo only logs a warning). Recommended
# interpreters are the ones this project has actually built and run (measured on
# WSL Ubuntu 24.04, where uv's installable floor is 3.8), so they are inside the
# range but not always at its top.
ODOO_SUPPORT: dict[int, VersionSupport] = {
    12: VersionSupport(
        version="12.0",
        python_min=Bound("3.5", OFFICIAL, _official_docs("12.0")),
        python_max=Bound(None, UNTESTED, "no requirements bucket names a distribution"),
        postgres_min=Bound(None, UNTESTED, 'docs say only "the latest version of PostgreSQL"'),
        # Nominal: no chain ever runs Odoo 12 (it is the database's starting
        # point, restored and migrated away from), so this is never exercised.
        recommended_python="3.8",
        acquisition="uv",
    ),
    13: VersionSupport(
        version="13.0",
        python_min=Bound("3.6", OFFICIAL, _official_setup("13.0")),
        python_max=Bound(None, UNTESTED, "no requirements bucket names a distribution"),
        postgres_min=Bound(None, UNTESTED, "the 13.0 install page states no floor"),
        # Above its documented 3.6 floor, but uv's floor is 3.8 and the branch's
        # requirements install and run there (measured on WSL, 2026-09-17), which
        # is what lets this step run natively instead of in a container.
        recommended_python="3.8",
        acquisition="uv",
    ),
    14: VersionSupport(
        version="14.0",
        # The docs say 3.7 while setup.py declares >=3.6; the stricter,
        # documented floor is the one carried here.
        python_min=Bound("3.7", OFFICIAL, _official_docs("14.0") + " (setup.py says >=3.6)"),
        python_max=Bound("3.10", DERIVED, _derived_requirements("14.0", "Ubuntu 22.04 Jammy")),
        postgres_min=Bound("12.0", OFFICIAL, _official_docs("14.0")),
        recommended_python="3.8",
        acquisition="uv",
    ),
    15: VersionSupport(
        version="15.0",
        python_min=Bound("3.7", OFFICIAL, _official_docs("15.0")),
        python_max=Bound("3.12", OFFICIAL, _declared_max("15.0")),
        postgres_min=Bound("12.0", OFFICIAL, _official_docs("15.0")),
        recommended_python="3.8",
        acquisition="uv",
    ),
    16: VersionSupport(
        version="16.0",
        python_min=Bound("3.7", OFFICIAL, _official_docs("16.0")),
        python_max=Bound("3.12", OFFICIAL, _declared_max("16.0")),
        postgres_min=Bound("12.0", OFFICIAL, _official_docs("16.0")),
        recommended_python="3.10",
        acquisition="uv",
    ),
    17: VersionSupport(
        version="17.0",
        python_min=Bound("3.10", OFFICIAL, _official_docs("17.0")),
        python_max=Bound("3.14", OFFICIAL, _declared_max("17.0")),
        postgres_min=Bound("12.0", OFFICIAL, _official_docs("17.0")),
        recommended_python="3.10",
        acquisition="uv",
    ),
    18: VersionSupport(
        version="18.0",
        python_min=Bound("3.10", OFFICIAL, _official_docs("18.0")),
        python_max=Bound("3.14", OFFICIAL, _declared_max("18.0")),
        postgres_min=Bound("12.0", OFFICIAL, _official_docs("18.0")),
        recommended_python="3.12",
        acquisition="uv",
    ),
    19: VersionSupport(
        version="19.0",
        python_min=Bound("3.10", OFFICIAL, "odoo/odoo@19.0 odoo/release.py MIN_PY_VERSION"),
        python_max=Bound("3.14", OFFICIAL, "odoo/odoo@19.0 odoo/release.py MAX_PY_VERSION"),
        postgres_min=Bound("13.0", OFFICIAL, _official_docs("19.0")),
        recommended_python="3.12",
        acquisition="uv",
    ),
    20: VersionSupport(
        version="20.0",
        python_min=Bound("3.12", OFFICIAL, "odoo/odoo@20.0 odoo/release.py MIN_PY_VERSION"),
        python_max=Bound("3.14", OFFICIAL, "odoo/odoo@20.0 odoo/release.py MAX_PY_VERSION"),
        postgres_min=Bound("16.0", OFFICIAL, _official_docs("20.0")),
        recommended_python="3.12",
        acquisition="uv",
    ),
}


@dataclass(frozen=True)
class HostSupport:
    """A Linux host release this project supports, with the facts that follow
    from the release (its system Python and PostgreSQL major)."""

    name: str
    os_id: str
    version_id: str
    codename: str
    system_python: str
    postgres_major: str
    reference: bool = False


# One host, and only one: the release every end-to-end acceptance runs on.
# Debian and then Ubuntu 22.04 were dropped rather than implying support that
# was never validated. The row's system Python and PostgreSQL come from
# packages.ubuntu.com for that codename.
SUPPORTED_HOSTS: tuple[HostSupport, ...] = (
    HostSupport("Ubuntu 24.04 LTS", "ubuntu", "24.04", "noble", "3.12", "16", reference=True),
)

# The tool's own floor: the supported host's system Python. Kept in step with
# ``requires-python`` in pyproject.toml.
TOOL_PYTHON_MINIMUM = "3.12"


def supported_host(os_id: str, version_id: str) -> HostSupport | None:
    """The matching supported host release, or ``None`` when the host is not one
    this project supports."""
    for host in SUPPORTED_HOSTS:
        if host.os_id == (os_id or "").lower() and host.version_id == (version_id or ""):
            return host
    return None


def supported_hosts_text() -> str:
    return " / ".join(host.name for host in SUPPORTED_HOSTS)


def version_support(version: str) -> VersionSupport:
    """The matrix row for an Odoo version. Raises for a version outside the
    matrix rather than guessing a bound for it."""
    major = odoo_major(version)
    support = ODOO_SUPPORT.get(major)
    if support is None:
        supported = ", ".join(str(v) for v in sorted(ODOO_SUPPORT))
        raise ValueError(f"Unsupported Odoo version: {version} (supported majors: {supported}).")
    return support


def version_support_or_none(version: str) -> VersionSupport | None:
    """Like ``version_support`` but returns ``None`` instead of raising, for
    surfaces that report an unsupported version rather than failing on it."""
    try:
        return version_support(version)
    except ValueError:
        return None


def python_minimum_for(version: str) -> str:
    """Documented minimum Python for an Odoo version."""
    minimum = version_support(version).python_min.value
    # Every row in the matrix declares a floor; guard so a future gap is loud.
    if minimum is None:
        raise ValueError(f"No Python minimum declared for Odoo {version}.")
    return minimum


def python_maximum_for(version: str) -> str | None:
    """Maximum Python for an Odoo version, or ``None`` when no source states
    one. Check ``version_support(version).python_max.tier`` before presenting
    it: only Odoo 19 declares its maximum officially."""
    return version_support(version).python_max.value


def python_in_range(version: str, python: str) -> bool:
    """Whether an interpreter falls inside an Odoo version's declared range."""
    return version_support(version).python_in_range(python)


def postgres_minimum_for(version: str) -> str | None:
    """Minimum PostgreSQL for an Odoo version, or ``None`` when not stated."""
    return version_support(version).postgres_min.value


def postgres_floor_for(versions: list[str] | tuple[str, ...]) -> tuple[str, str] | None:
    """The highest PostgreSQL floor across several Odoo versions, as
    ``(floor, version requiring it)`` — what a single shared server must meet.
    ``None`` when none of them states a floor."""
    floors = [
        (support.postgres_min.value, support.version)
        for support in (version_support_or_none(v) for v in versions)
        if support is not None and support.postgres_min.value
    ]
    if not floors:
        return None
    floor, version = max(floors, key=lambda item: python_tuple(item[0]))
    return floor, version


# Interpreter sources: where the Python running an Odoo version comes from.
HOST_PYTHON = "host"  # the host's own python3
UV_PYTHON = "uv"      # an interpreter uv provides


@dataclass(frozen=True)
class InterpreterChoice:
    """The interpreter an environment will be built with, and whether that
    crosses one of the version's declared bounds. Pure derivation: deciding is
    separate from probing the host and from running anything."""

    version: str
    python: str | None
    source: str
    out_of_range: bool = False
    crossed: Bound | None = None

    @property
    def needs_uv(self) -> bool:
        return self.source == UV_PYTHON

    def describe(self) -> str:
        label = f"{self.python} ({self.source})"
        if self.out_of_range:
            return tf("{} — outside the supported range", label)
        return label


def resolve_interpreter(
    version: str,
    host_python: str | None = None,
    operator_choice: str | None = None,
) -> InterpreterChoice:
    """Decide which interpreter builds an Odoo version's environment.

    The host ``python3`` wins whenever it is inside the version's declared range,
    so nothing changes for the common case. Outside the range, the matrix's
    recommendation is offered instead (provisioned by ``uv``). A range with no
    stated maximum (Odoo 12/13) is no evidence that a newer host works — on 3.12
    their pinned ``gevent`` does not even build — so there the host is the default
    only up to the recommendation. An
    ``operator_choice`` always takes precedence — that is how a migration is
    rehearsed on the exact Python a client runs — and is reported, not silently
    accepted, when it falls outside the range.
    """
    support = version_support(version)
    if operator_choice:
        chosen = operator_choice
        source = HOST_PYTHON if host_python and chosen == host_python else UV_PYTHON
    elif host_python and _host_is_a_safe_default(support, host_python):
        chosen, source = host_python, HOST_PYTHON
    elif support.recommended_python:
        chosen, source = support.recommended_python, UV_PYTHON
    else:  # pragma: no cover - every native row recommends an interpreter
        chosen, source = host_python or "", HOST_PYTHON

    in_range = support.python_in_range(chosen)
    return InterpreterChoice(
        support.version,
        chosen,
        source,
        out_of_range=not in_range,
        crossed=None if in_range else _crossed_bound(support, chosen),
    )


def interpreter_from_pyvenv(version: str, pyvenv_cfg: str) -> InterpreterChoice | None:
    """The interpreter an existing venv was built with, read from its
    ``pyvenv.cfg``: ``uv`` writes a ``uv = <version>`` key and ``version_info``,
    the stdlib ``venv`` writes ``version``. ``None`` when it cannot be told."""
    keys: dict[str, str] = {}
    for line in pyvenv_cfg.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            keys[key.strip()] = value.strip()
    match = re.match(r"(\d+\.\d+)", keys.get("version_info") or keys.get("version", ""))
    if not match:
        return None
    python = match.group(1)
    source = UV_PYTHON if "uv" in keys else HOST_PYTHON
    support = version_support(version)
    in_range = support.python_in_range(python)
    return InterpreterChoice(
        support.version,
        python,
        source,
        out_of_range=not in_range,
        crossed=None if in_range else _crossed_bound(support, python),
    )


def _host_is_a_safe_default(support: VersionSupport, host_python: str) -> bool:
    """In range, and — when no maximum is stated — no newer than the recommendation."""
    if not support.python_in_range(host_python):
        return False
    if support.python_max.value or not support.recommended_python:
        return True
    return python_tuple(host_python) <= python_tuple(support.recommended_python)


def _crossed_bound(support: VersionSupport, python: str) -> Bound | None:
    """Which declared bound a chosen interpreter falls outside of."""
    candidate = python_tuple(python)
    if support.python_max.value and candidate > python_tuple(support.python_max.value):
        return support.python_max
    if support.python_min.value and candidate < python_tuple(support.python_min.value):
        return support.python_min
    return None


def migration_interpreter(version: str) -> tuple[str | None, str]:
    """``(python, method)`` for running an Odoo version during migration —
    e.g. ``("3.8", "uv")``. The Python is the matrix's recommendation for that
    version."""
    support = version_support(version)
    return support.recommended_python, support.acquisition


def migration_chain(source: str, target: str) -> list[str]:
    """Ascending list of target versions from just-after ``source`` up to
    ``target`` (sequential, no skips), e.g. ``13.0``→``18.0`` ⇒ 14,15,16,17,18."""
    for version in (source, target):
        error = version_error(version, MIGRATION_CHAIN)
        if error:
            raise ValueError(error)
    lo, hi = odoo_major(source), odoo_major(target)
    if lo >= hi:
        raise ValueError(tf("The source ({}) must be older than the target ({}).", source, target))
    if lo < 12 or hi > 19:
        raise ValueError("migration is supported within the 12.0–19.0 range.")
    return [f"{major}.0" for major in range(lo + 1, hi + 1)]


@dataclass
class Command:
    """One step of a plan: what it does, and the shell command that does it.
    Planners build these (pure); only ``system`` runs them."""

    description: str
    command: str


@dataclass
class InstanceConfig:
    """A single Odoo version inside a workspace (its own venv, conf, and port)."""

    workspace: str
    version: str

    @property
    def major(self) -> int:
        return odoo_major(self.version)

    @property
    def name(self) -> str:
        """Instance name, e.g. workspace ``acme`` + ``18.0`` → ``odoo18acme``."""
        return f"odoo{self.major}{self.workspace}"

    @property
    def venv_name(self) -> str:
        return f"odoo{self.major}"

    @property
    def conf_name(self) -> str:
        return f"odoo{self.major}.conf"

    @property
    def python_minimum(self) -> str:
        return python_minimum_for(self.version)


@dataclass
class WorkspaceConfig:
    """A per-client development workspace described by a JSON profile."""

    # Base directory that holds every workspace and the shared repo cache.
    base_dir: ClassVar[str] = "~/odoo-workspaces"
    # Port assigned per instance is ``http_port_base + port_step`` per major.
    port_step: ClassVar[int] = 10
    # Upstream sources (official Odoo repo; OCA org for community addons).
    odoo_repo_url: ClassVar[str] = "https://github.com/odoo/odoo"
    oca_url_base: ClassVar[str] = "https://github.com/OCA"

    name: str
    versions: list[str] = field(default_factory=lambda: ["18.0"])
    http_port_base: int = 8069
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_user: str = ""
    # OCA repository names (e.g. "web", "server-tools"), cloned per version and
    # symlinked into the workspace's ``addons-oca``. Empty by default — no
    # opinionated preset; fully profile-configurable.
    oca_repos: list[str] = field(default_factory=list)
    #: Odoo's code for every version: ``odoo``, the official one, or ``ocb``, OCA's branch with backported fixes.
    core: str = "odoo"
    #: What ``addons-custom`` holds for each version (``system.find_custom_addons``). Read from the disk
    #: each time and never kept in the profile, which would go on naming what is no longer there.
    custom_addons: dict[str, list[Path]] = field(default_factory=dict, repr=False, compare=False)

    # --- derived ----------------------------------------------------------

    @property
    def root(self) -> Path:
        return Path(self.base_dir).expanduser() / self.name

    @property
    def repos_dir(self) -> Path:
        """Shared, read-only Odoo/OCA repo cache (one clone per version)."""
        return Path(self.base_dir).expanduser() / ".repos"

    def instances(self) -> list[InstanceConfig]:
        return [InstanceConfig(self.name, version) for version in self.versions]

    def http_port_for(self, version: str) -> int:
        """Deterministic per-version port: base + step per major above the lowest."""
        majors = sorted(odoo_major(v) for v in self.versions)
        offset = majors.index(odoo_major(version)) * self.port_step
        return self.http_port_base + offset

    # --- workspace tree paths --------------------------------------------

    @property
    def addons_custom_dir(self) -> Path:
        return self.root / "addons-custom"

    @property
    def addons_oca_dir(self) -> Path:
        return self.root / "addons-oca"

    def client_repo_dir(self, repo: str, version: str) -> Path:
        """Where a client's repository is cloned: under its version, whose branch it is on."""
        return self.addons_custom_dir / f"odoo{odoo_major(version)}" / repo

    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def scripts_dir(self) -> Path:
        return self.root / "scripts"

    @property
    def vscode_dir(self) -> Path:
        return self.root / ".vscode"

    @property
    def code_workspace_file(self) -> Path:
        return self.root / f"{self.name}.code-workspace"

    @property
    def readme_file(self) -> Path:
        return self.root / "README.md"

    @property
    def odools_file(self) -> Path:
        """The official Odoo language server's configuration, at the workspace
        root where OdooLS looks for it."""
        return self.root / "odools.toml"

    @property
    def profile_file(self) -> Path:
        """The saved profile marker inside the workspace, so it can be re-loaded
        for management."""
        return self.root / "workspace.json"

    def venv_dir(self, version: str) -> Path:
        return self.root / ".venv" / f"odoo{odoo_major(version)}"

    def venv_ready_marker(self, version: str) -> Path:
        """Written once a venv's installs finish. Its absence means the venv is
        missing *or* half-built, so a failed build is redone rather than skipped
        the next time the version is added."""
        return self.venv_dir(version) / ".odwg-ready"

    def config_file(self, version: str) -> Path:
        return self.config_dir / f"odoo{odoo_major(version)}.conf"

    # --- shared repo cache paths -----------------------------------------

    @property
    def core_url(self) -> str:
        return f"{self.oca_url_base}/OCB" if self.core == "ocb" else self.odoo_repo_url

    @property
    def core_label(self) -> str:
        """How a plan names the core: ``Odoo`` or ``OCB``."""
        return CORE_LABELS[self.core]

    def odoo_clone_dir(self, version: str) -> Path:
        return self.repos_dir / f"{self.core}-{version}"

    def oca_clone_dir(self, repo: str, version: str) -> Path:
        return self.repos_dir / "oca" / f"{repo}-{version}"

    def oca_symlink_dir(self, repo: str, version: str) -> Path:
        """Per-version symlink under ``addons-oca`` pointing at the shared OCA
        checkout for that version — a stable, in-workspace path used in
        ``addons_path``. Per version because OCA addons must match the Odoo major."""
        return self.addons_oca_dir / f"odoo{odoo_major(version)}" / repo

    def addons_dirs(self, version: str, include_core: bool = True) -> list[Path]:
        """The add-on directories for a version, in precedence order: the
        workspace's custom addons (every directory of them that holds modules,
        since Odoo looks one level deep in each), each configured OCA repo (via its in-workspace
        per-version symlink), then — unless ``include_core`` is false — the shared
        Odoo ``addons``. All paths stay inside the workspace or the shared cache.

        ``include_core=False`` is what a tool that loads core from the Odoo source
        itself needs (the OdooLS ``odools.toml``); both views come from this one
        list, so they cannot disagree."""
        parts: list[Path] = list(self.custom_addons.get(version) or [self.addons_custom_dir])
        parts += [self.oca_symlink_dir(repo, version) for repo in self.oca_repos]
        if include_core:
            parts.append(self.odoo_clone_dir(version) / "addons")
        return parts

    def addons_path(self, version: str) -> str:
        """Composed ``addons_path`` for a version's ``odoo.conf``."""
        return ",".join(str(part) for part in self.addons_dirs(version))

    # --- normalization / validation --------------------------------------

    def normalize_defaults(self) -> None:
        if not self.db_user:
            self.db_user = DEFAULT_DB_ROLE
        # De-duplicate and order versions for stable port assignment. Malformed
        # values are left for validate() to report, not raised here.
        if isinstance(self.versions, list) and all(
            version_error(v) is None for v in self.versions
        ):
            self.versions = sorted(set(self.versions), key=odoo_major)

    def validate(self) -> None:
        errors: list[str] = []
        if not (isinstance(self.name, str) and WORKSPACE_NAME_RE.fullmatch(self.name)):
            errors.append(tf("Invalid workspace name: start with a lowercase letter, only [a-z0-9_], "
                             "max 32 chars."))
        if not (isinstance(self.db_user, str) and DB_ROLE_RE.fullmatch(self.db_user)):
            errors.append(tf("Invalid db_user: {!r} (a PostgreSQL role: lowercase letters, "
                             "digits and underscores, max 63 chars).", self.db_user))
        if not isinstance(self.versions, list) or not self.versions:
            errors.append(tf("At least one Odoo version is required."))
        else:
            errors += [e for e in map(version_error, self.versions) if e]
        if self.core not in tuple(CORE_FLAVOURS):
            errors.append(tf("Invalid core: {!r} (one of {}).", self.core, ", ".join(CORE_FLAVOURS)))
        if not isinstance(self.oca_repos, list):
            errors.append(tf("oca_repos must be a list of OCA repository names."))
        else:
            errors += [
                tf("Invalid OCA repository name: {!r}.", repo)
                for repo in self.oca_repos
                if not (isinstance(repo, str) and OCA_REPO_RE.fullmatch(repo) and ".." not in repo)
            ]
        if not (isinstance(self.db_host, str) and DB_HOST_RE.fullmatch(self.db_host)):
            errors.append(tf("Invalid db_host: {!r} (a host name or IP address).", self.db_host))
        # The highest instance port plus the bus offset (+1000) must stay valid.
        errors += [e for e in (_port_error("db_port", self.db_port),
                               _port_error("http_port_base", self.http_port_base, 64000)) if e]
        if errors:
            raise ValueError(" ".join(errors))

    # --- JSON round-trip --------------------------------------------------

    def to_json(self) -> str:
        data = {key: value for key, value in asdict(self).items() if key != "custom_addons"}
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    def save(self, path: str | Path) -> None:
        Path(path).expanduser().write_text(self.to_json(), encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict) -> WorkspaceConfig:
        """Build a config from a parsed JSON dict, ignoring unknown keys so old
        profiles keep loading (forward-compatible)."""
        if not isinstance(data, dict):
            raise ValueError(tf("A workspace profile must be a JSON object, not {}.",
                                type(data).__name__))
        known = {f.name for f in fields(cls)} - {"custom_addons"}
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def load(cls, path: str | Path) -> WorkspaceConfig:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        return cls.from_dict(data)


@dataclass(frozen=True)
class ModuleDecision:
    """What was decided about a module no step can resolve, and what it was
    decided against.

    The fates of Odoo and OCA modules are *facts*, derived from that step's
    checkout and ``apriori.py`` whenever they are asked. This records the one
    thing no source states: what the operator decided to do about a module that
    resolves nowhere and has no declared successor.

    ``evidence`` is what was true when the decision was made. A decision is never
    believed over the sources: when they now say otherwise — an OCA module since
    ported, a successor OpenUpgrade now declares — it is reported as stale rather
    than applied.
    """

    module: str
    source: str
    target: str
    decision: str
    reason: str = ""
    evidence: dict = field(default_factory=dict)
    #: The module(s) that carry this one at the target: one for ``renamed``, one or
    #: more for ``replaced``. Kept as read, so a wrong ``to`` is reported, not lost.
    to: tuple[str, ...] = ()
    #: ``before-chain`` on a ``dropped`` or ``replaced`` decision: retired right after the source
    #: restore; a ``replaced`` one has its ``to`` installed at the target.
    when: str = ""

    def key(self) -> tuple[str, str, str]:
        return (self.module, self.source, self.target)

    def to_dict(self) -> dict:
        return {
            "module": self.module,
            "source": self.source,
            "target": self.target,
            "decision": self.decision,
            "reason": self.reason,
            "evidence": dict(self.evidence),
            **({"to": self.to[0] if len(self.to) == 1 else list(self.to)} if self.to else {}),
            **({"when": self.when} if self.when else {}),
        }

    @classmethod
    def from_dict(cls, data: object) -> ModuleDecision | None:
        """One decision, or None when the entry cannot be read. The file is the
        operator's and is edited by hand, so a malformed entry is skipped rather
        than allowed to end a preflight."""
        if not isinstance(data, dict):
            return None
        needed = ("module", "source", "target", "decision")
        if not all(isinstance(data.get(key), str) and data.get(key) for key in needed):
            return None
        evidence = data.get("evidence")
        to = data.get("to")
        return cls(
            module=data["module"],
            source=data["source"],
            target=data["target"],
            decision=data["decision"],
            reason=data.get("reason") if isinstance(data.get("reason"), str) else "",
            evidence=evidence if isinstance(evidence, dict) else {},
            to=(to,) if isinstance(to, str) else tuple(str(t) for t in to)
            if isinstance(to, list) else (),
            when=data.get("when") if isinstance(data.get("when"), str) else "",
        )


def decisions_from_json(text: str) -> list[ModuleDecision]:
    """Read a decisions file. Anything unreadable yields none: the file is the
    operator's record, carried between clients and edited by hand, and a typo in
    it must not stop a preflight from running."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    entries = data.get("decisions") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return []
    read = (ModuleDecision.from_dict(entry) for entry in entries)
    return [decision for decision in read if decision is not None]


def decisions_to_json(decisions: list[ModuleDecision]) -> str:
    return json.dumps(
        {"decisions": [decision.to_dict() for decision in decisions]}, indent=2
    ) + "\n"


@dataclass
class PromotedModules:
    """Where reviewed module code is kept, one directory per version.

    A migration is rehearsed several times and run once, and the corrections a
    rehearsal produces live in the environment's ``addons/odoo<major>/custom`` —
    which cleaning removes and re-staging replaces. This is the operator's own
    place for the ones they have reviewed, deliberately outside every migration
    environment so no action of this tool can reach it.

    It is plain directories. A git repository over them, a branch per version, is
    what the documentation recommends and what makes ``git diff 13.0..14.0`` the
    answer to "what did that hop change" — but nothing here requires one.
    """

    base_dir: str

    def version_dir(self, version: str) -> Path:
        return Path(self.base_dir).expanduser() / version

    def module_dir(self, version: str, module: str) -> Path:
        return self.version_dir(version) / module

    def validate(self) -> None:
        """Refuse a location this tool's own actions could delete."""
        errors: list[str] = []
        if not str(self.base_dir).strip():
            errors.append(tf("A location for reviewed modules is required."))
        else:
            base = Path(self.base_dir).expanduser()
            environments = Path(MigrationEnv.base_dir).expanduser()
            if base == environments or environments in base.parents:
                errors.append(tf(
                    "{} is inside the migration environments ({}), which cleaning deletes. "
                    "Choose a location outside it.",
                    str(base), str(environments),
                ))
        if errors:
            raise ValueError(" ".join(errors))


# The cores a step can run on: official Odoo, or OCA's backports branch. OCB is the
# same code with a handful of changes, the one that matters to a migration being
# that it turns ``auto_install`` off for a list of modules.
CORE_FLAVOURS = {
    "odoo": "https://github.com/odoo/odoo",
    "ocb": "https://github.com/OCA/OCB",
}
CORE_LABELS = {"odoo": "Odoo", "ocb": "OCB"}


_CONFIG_CORE_RE = re.compile(r"/(odoo|ocb)-\d+\.0/addons\s*(?:,|$)", re.M)


def chain_core_from_config(text: str) -> str:
    """The core a generated step config runs on, from its ``addons_path``: the
    core clone's ``addons`` directory is named ``<core>-<version>``. Empty when the
    text names neither, as for a config generation has not written yet."""
    for line in text.splitlines():
        if line.replace(" ", "").startswith("addons_path="):
            match = _CONFIG_CORE_RE.search(line)
            return match.group(1) if match else ""
    return ""


@dataclass
class MigrationEnv:
    """An OpenUpgrade migration environment for a ``source`` → ``target`` chain."""

    base_dir: ClassVar[str] = "~/odoo-migrations"
    openupgrade_url: ClassVar[str] = "https://github.com/OCA/OpenUpgrade"

    source: str
    target: str
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_user: str = DEFAULT_DB_ROLE
    # Empty means "derive it from the chain": every environment sharing one name
    # let a second driver drop the first one's database between its steps, and the
    # first then upgraded — and checkpointed — the second's data as if it were its
    # own. Set it explicitly only to point a run at a database you named.
    working_db: str = ""
    # Per-step interpreter overrides, ``{version: python}``. Empty means every
    # step uses the matrix's recommendation. An override exists so a migration
    # can be rehearsed on the exact Python a client runs.
    interpreter_overrides: dict[str, str] = field(default_factory=dict)
    # OCA repositories this chain resolves modules from, cloned per version
    # like the workspace surface does. Without them `addons/odoo<major>/oca` is
    # filled by hand, and whether a module is ported to a step's version — a
    # fact the branch states — is answered by whoever last copied something in.
    oca_repos: list[str] = field(default_factory=list)
    # What taking in a client copy established (``intake.json``), loaded by the
    # workflow — this module does no I/O. None: the source is official Odoo at the
    # branch head, as for a demo seed.
    intake: IntakeRecord | None = None
    # The core the steps from 14.0 run on, ``odoo`` or ``ocb``. Empty follows the
    # core the intake identified. Every step installs the modules whose
    # ``auto_install`` dependencies are met, and OCB turns that off for a list of
    # them: a client on OCB migrated on official Odoo gains modules it never had.
    # Recorded only in the step configs generation writes (see ``step_core``).
    chain_core: str = ""

    # --- derived ----------------------------------------------------------

    @property
    def step_core(self) -> str:
        """The core the steps from 14.0 run on: the operator's choice, else the
        client's, else official Odoo."""
        if self.chain_core:
            return self.chain_core
        if self.intake is not None and self.intake.core is not None:
            return self.intake.core.flavour
        return "odoo"

    @property
    def step_core_url(self) -> str:
        return CORE_FLAVOURS[self.step_core]

    @property
    def step_core_label(self) -> str:
        """How a plan names the core: ``Odoo`` or ``OCB``."""
        return CORE_LABELS[self.step_core]

    @property
    def root(self) -> Path:
        return Path(self.base_dir).expanduser() / f"{odoo_major(self.source)}-to-{odoo_major(self.target)}"

    @property
    def intake_file(self) -> Path:
        return self.root / "intake.json"

    @property
    def client_src_dir(self) -> Path:
        """Where the client's add-ons archive is unpacked, read-only, as delivered."""
        return self.root / "client-src"

    @property
    def data_dir(self) -> Path:
        """Odoo's ``data_dir`` for this environment's databases: the filestore lives
        in ``filestore/<database>`` under it."""
        return self.root / "data"

    @property
    def history_dir(self) -> Path:
        """Blobless histories of Odoo and OCB, shared by every environment: trees
        without file contents, enough to compare a client's core by content hash."""
        return self.repos_dir / "history"

    @property
    def source_clone_dir(self) -> Path:
        """The source Odoo: the core the intake identified, pinned at its commit
        (the directory name carries the commit, so nothing moves it), else plain
        Odoo at the branch head."""
        if self.intake is not None and self.intake.core is not None:
            core = self.intake.core
            return self.repos_dir / f"{core.flavour}-{self.source}-{core.commit[:12]}"
        return self.odoo_clone_dir(self.source)

    @property
    def repos_dir(self) -> Path:
        return Path(self.base_dir).expanduser() / ".repos"

    @property
    def conf_dir(self) -> Path:
        return self.root / "conf"

    @property
    def checkpoints_dir(self) -> Path:
        return self.root / "checkpoints"

    @property
    def steps_file(self) -> Path:
        """The driver's own record: one appended line per event of every run."""
        return self.logs_dir / "steps.tsv"

    @property
    def hooks_dir(self) -> Path:
        """The operator's SQL around steps: ``<version>-pre.sql``, ``<version>-post.sql``."""
        return self.root / "hooks"

    @property
    def decisions_file(self) -> Path:
        """Where this environment records what was decided about modules no step
        can resolve.

        A known path, because the *driver* has to read it too. Without one the
        record was only ever read by the preflight menu action, so an operator
        could decide a module was dropped, see the preflight accept it, and still
        be refused by the driver with no way past — which made the whole record
        inert exactly where it mattered.
        """
        return self.root / "decisions.json"

    @property
    def source_dump_file(self) -> Path:
        """Where a seeded source database is dumped, in the format the driver
        takes (``pg_dump -Fc``). Named for its version, so a 12.0 seed and a 13.0
        seed in the same environment do not overwrite each other."""
        return self.root / f"source-{self.source}-demo.dump"

    @property
    def source_database(self) -> str:
        """The database a seed builds. Distinct from ``database``, which is the
        one the chain upgrades: the seed is dumped and the driver restores it into
        the working database, exactly as it would a client's dump.

        Named for the whole chain, not just the source. Two chains from the same
        source — a 12 → 14 and a 12 → 19 — would otherwise want the same database,
        and the second refuses to seed until the first's is dropped, for no reason
        except the name.
        """
        return f"seed_{odoo_major(self.source)}_to_{odoo_major(self.target)}"

    @property
    def source_odoo_bin(self) -> Path:
        """The ``odoo-bin`` a demo seed runs, from the plain Odoo clone.

        Not ``odoo_bin(self.source)``: that answers for a migration *step*, and
        for a <= 13 step it names the OpenUpgrade fork. There is no OpenUpgrade
        12.0 at all, so the seed's precondition failed on a path that could never
        exist — while the clone it needed was right there.
        """
        return self.source_clone_dir / "odoo-bin"

    @property
    def source_addons_path(self) -> str:
        """``addons_path`` for the **source** version, which is plain Odoo.

        Not ``addons_path(self.source)``: that answers for a migration *step*, and
        for a <= 13 step it names the OpenUpgrade fork's add-ons. There is no
        OpenUpgrade for a source that is only ever restored from, and for 12.0
        there is no OpenUpgrade branch at all — the 12 to 13 step runs OpenUpgrade
        13. A seed needs the plain clone.
        """
        odoo = self.source_clone_dir
        if self.intake is not None and self.intake.core is not None:
            # What the client runs: their directories in their order, then the core.
            archive = self.root / self.intake.archive_root
            client = tuple(archive / d for d in self.intake.addons_dirs)
            return ",".join(str(p) for p in (*client, odoo / "addons", odoo / "odoo" / "addons"))
        parts = (
            self.addons_custom_dir(self.source),
            *self.oca_dirs(self.source),
            odoo / "addons",
            odoo / "odoo" / "addons",
        )
        return ",".join(str(p) for p in parts)

    @property
    def reports_dir(self) -> Path:
        """Where generated reports go. Inside the environment, so they belong to
        this chain and cleaning names them among what it deletes."""
        return self.root / "reports"

    @property
    def findings_dir(self) -> Path:
        """What this migration has found: the ledger and the tables it cites."""
        return self.root / "findings"

    @property
    def findings_ledger(self) -> Path:
        return self.findings_dir / "findings.json"

    @property
    def findings_data_dir(self) -> Path:
        return self.findings_dir / "data"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def requirements_dir(self) -> Path:
        return self.root / "requirements"

    def chain(self) -> list[str]:
        return migration_chain(self.source, self.target)

    @property
    def database(self) -> str:
        """The database this environment upgrades — its own, unless one was set."""
        if self.working_db:
            return self.working_db
        return f"migration_{odoo_major(self.source)}_to_{odoo_major(self.target)}"

    def interpreter_choice(self, version: str) -> InterpreterChoice:
        """The resolved interpreter for one chain step, applying an override when
        the operator set one. Migration venvs are always ``uv``-provided, so the
        host ``python3`` is deliberately not offered here."""
        return resolve_interpreter(
            version,
            host_python=None,
            operator_choice=self.interpreter_overrides.get(version),
        )

    def interpreter(self, version: str) -> tuple[str | None, str]:
        """``(python, method)`` for a chain step — the override if one is set,
        otherwise the matrix's recommendation."""
        choice = self.interpreter_choice(version)
        return choice.python, choice.source

    def set_interpreter_override(self, version: str, python: str) -> InterpreterChoice:
        """Pin one chain step to an interpreter. Refuses a version outside the
        chain. Returns the resolved choice, which reports whether it is out of
        range."""
        chain = self.chain()
        if version not in chain:
            raise ValueError(tf("{} is not a step in this chain ({}).", version, ", ".join(chain)))
        error = python_version_error(python)
        if error:
            raise ValueError(error)
        choice = resolve_interpreter(version, operator_choice=python)
        self.interpreter_overrides[version] = python
        return choice

    def clear_interpreter_override(self, version: str) -> None:
        self.interpreter_overrides.pop(version, None)

    def odoo_clone_dir(self, version: str) -> Path:
        """A step's core clone, ``<repos>/<core>-<version>``: ``odoo-16.0`` or
        ``ocb-16.0``. A <= 13 step runs its OpenUpgrade fork instead."""
        return self.repos_dir / f"{self.step_core}-{version}"

    def openupgrade_clone_dir(self, version: str) -> Path:
        return self.repos_dir / f"openupgrade-{version}"

    def venv_dir(self, version: str) -> Path:
        return self.root / ".venv" / f"odoo{odoo_major(version)}"

    def venv_ready_marker(self, version: str) -> Path:
        """Written after a venv's installs finish; its absence means the venv is
        missing *or* half-built and must be (re)built on the next generation."""
        return self.venv_dir(version) / ".odwg-ready"

    def overrides_file(self, version: str) -> Path:
        return self.requirements_dir / f"overrides-{version}.txt"

    @property
    def tools_dir(self) -> Path:
        """Shared tool venvs (one per host tool), serving every environment."""
        return Path(self.base_dir).expanduser() / ".tools"

    @property
    def staging_tool_venv(self) -> Path:
        return self.tools_dir / "module-migrator"

    @property
    def staging_dir(self) -> Path:
        return self.root / "staging"

    def staging_log_file(self, module: str, version: str) -> Path:
        return self.staging_dir / f"log-{module}-{version}.txt"

    def staging_report_file(self, module: str) -> Path:
        return self.staging_dir / f"report-{module}.md"

    def config_file(self, version: str) -> Path:
        return self.conf_dir / f"odoo{odoo_major(version)}.conf"

    def upgrade_scripts_dir(self, version: str) -> Path:
        """OpenUpgrade scripts path (>= 14.0 module layout)."""
        return self.openupgrade_clone_dir(version) / "openupgrade_scripts" / "scripts"

    def addons_custom_dir(self, version: str) -> Path:
        """Where the operator places each custom module's *migrated branch* for
        this target version (populated by hand or by the staging workflow)."""
        return self.root / "addons" / f"odoo{odoo_major(version)}" / "custom"

    def addons_oca_dir(self, version: str) -> Path:
        return self.root / "addons" / f"odoo{odoo_major(version)}" / "oca"

    def oca_clone_dir(self, repo: str, version: str) -> Path:
        """The shared cache entry for one OCA repository at one version. Shared
        with every environment under the same base, like the Odoo clones."""
        return self.repos_dir / "oca" / f"{repo}-{version}"

    def oca_link_dir(self, repo: str, version: str) -> Path:
        """Where that checkout is linked inside the step's `oca` directory, so the
        step's ``addons_path`` names a stable in-environment path."""
        return self.addons_oca_dir(version) / repo

    def addons_path(self, version: str) -> str:
        """Operator code first (custom → OCA — first match wins in Odoo's module
        lookup), then the OpenUpgrade checkout, then core.

        Two layouts. For Odoo >= 14 the checkout is an add-on collection beside a
        separate Odoo clone, and its *root* is listed so ``openupgrade_framework``
        and ``openupgrade_scripts`` both resolve. For Odoo <= 13 the checkout *is*
        Odoo (a full fork) and every migration script lives inside its own add-on,
        so the path names the fork's ``addons`` directory — listing anything else
        leaves those scripts unreachable and the step silently skips them."""
        openupgrade = self.openupgrade_clone_dir(version)
        if odoo_major(version) <= LEGACY_LAYOUT_MAX_MAJOR:
            parts = (
                self.addons_custom_dir(version),
                *self.oca_dirs(version),
                openupgrade / "addons",
            )
        else:
            odoo = self.odoo_clone_dir(version)
            parts = (
                self.addons_custom_dir(version),
                *self.oca_dirs(version),
                openupgrade,
                odoo / "addons",
                odoo / "odoo" / "addons",
            )
        return ",".join(str(p) for p in parts)

    def oca_dirs(self, version: str) -> list[Path]:
        """The OCA entries of a version's add-ons path.

        Two kinds, and both are needed. The directory itself, for a module the
        operator dropped in by hand — it predates naming repositories and
        ``docs`` still describes it. And **one entry per named repository**,
        because a repository's modules live *inside* it and Odoo scans an
        add-ons path entry exactly one level deep.

        Listing only the parent is how a generated environment linked four OCA
        repositories that no step could load and coverage reported every one of
        their modules as somebody else's to supply. The workspace surface has
        always listed each repository (``addons_dirs``); this is the same rule.
        """
        base = self.addons_oca_dir(version)
        return [base] + [base / repo for repo in self.oca_repos]

    def coverage_dirs(self, version: str) -> list[Path]:
        """Every directory a step resolves modules from, in lookup order: its
        ``addons_path`` plus the core add-ons ``odoo-bin`` always adds itself
        (``<odoo>/odoo/addons``). For a <= 13 step that is the fork's own
        ``odoo/addons``, where ``base`` lives; no separate Odoo clone exists."""
        dirs = [Path(part) for part in self.addons_path(version).split(",")]
        if self.uses_legacy_layout(version):
            dirs.append(self.openupgrade_clone_dir(version) / "odoo" / "addons")
        return dirs

    def apriori_file(self, version: str) -> Path:
        """Where a step's OpenUpgrade declares module renames and merges: inside
        ``openupgrade_records`` in a <= 13 fork, ``openupgrade_scripts`` from 14."""
        openupgrade = self.openupgrade_clone_dir(version)
        if self.uses_legacy_layout(version):
            return openupgrade / "odoo" / "addons" / "openupgrade_records" / "lib" / "apriori.py"
        return openupgrade / "openupgrade_scripts" / "apriori.py"

    def uses_legacy_layout(self, version: str) -> bool:
        """True where OpenUpgrade keeps migrations inside each add-on (<= 13),
        rather than under an upgrade path."""
        return odoo_major(version) <= LEGACY_LAYOUT_MAX_MAJOR

    def odoo_bin(self, version: str) -> Path:
        """The ``odoo-bin`` a step runs: the fork's own for the <= 13 layout,
        where the checkout is a full Odoo, and the Odoo clone's otherwise."""
        if self.uses_legacy_layout(version):
            return self.openupgrade_clone_dir(version) / "odoo-bin"
        return self.odoo_clone_dir(version) / "odoo-bin"

    def constraints_file(self, version: str) -> Path:
        """Build constraints for a step whose dependencies a current toolchain
        cannot build as pinned (see ``templates.render_migration_constraints``)."""
        return self.requirements_dir / f"constraints-{version}.txt"

    def validate(self) -> None:
        # migration_chain enforces source < target and the 12–19 range.
        self.chain()
        # The connection fields reach the generated driver and step configs
        # (``DB=``, ``dropdb``, ``db_host =``), so they are checked like a
        # workspace profile's — an environment may be hand-edited on disk.
        errors: list[str] = []
        if self.working_db and not (
            isinstance(self.working_db, str) and DB_NAME_RE.fullmatch(self.working_db)
        ):
            errors.append(tf("Invalid working_db: {!r}.", self.working_db))
        if not (isinstance(self.db_user, str) and DB_ROLE_RE.fullmatch(self.db_user)):
            errors.append(tf("Invalid db_user: {!r} (a PostgreSQL role).", self.db_user))
        if not (isinstance(self.db_host, str) and DB_HOST_RE.fullmatch(self.db_host)):
            errors.append(tf("Invalid db_host: {!r} (a host name or IP address).", self.db_host))
        port_error = _port_error("db_port", self.db_port)
        if port_error:
            errors.append(port_error)
        errors += [e for e in (python_version_error(p) for p in self.interpreter_overrides.values()) if e]
        if self.chain_core and self.chain_core not in CORE_FLAVOURS:
            errors.append(tf("Invalid chain core: {!r} (one of {}).", self.chain_core,
                             ", ".join(CORE_FLAVOURS)))
        if not isinstance(self.oca_repos, list):
            errors.append(tf("oca_repos must be a list of OCA repository names."))
        else:
            bad = [
                repo for repo in self.oca_repos
                if not (isinstance(repo, str) and OCA_REPO_RE.fullmatch(repo) and ".." not in repo)
            ]
            if bad:
                errors.append(tf("Invalid OCA repository name(s): {}.", ", ".join(map(str, bad))))
        if errors:
            raise ValueError(" ".join(errors))
