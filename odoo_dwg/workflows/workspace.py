"""Section 2 — Workspaces (create / manage). The core value of the tool.

Wires the pure planners (`odoo_dwg.planners`) to the terminal via the
plan → preview → confirm → apply contract. Create is create-only (it refuses to
clobber an existing workspace); manage acts on an existing workspace and gates a
destructive step behind an exact-phrase confirmation.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from .. import planners, preflight, templates
from ..i18n import t, tf
from ..intake import pip_requirements
from ..models import (
    CORE_LABELS,
    GIT_BRANCH_RE,
    GIT_URL_RE,
    OCA_REPO_RE,
    Command,
    InterpreterChoice,
    WorkspaceConfig,
    interpreter_from_pyvenv,
    odoo_major,
    resolve_interpreter,
    version_error,
)
from ..prompts import (
    ask_bool,
    ask_text,
    choose,
    choose_interpreter,
    confirm_with_phrase,
    select_file_path,
)
from ..system import (
    apply_commands,
    detect_python_version,
    find_custom_addons,
    git_branches,
    list_dirs,
    local_db_port,
    preview_commands,
    run,
    uv_python_minors,
)
from ..ui import level_text
from .common import apply_if_confirmed as _apply_if_confirmed
from .common import (
    capture_mail,
    check_mail,
    check_neutralisation,
    neutralise_database,
    restore_mail,
    restore_production,
)


def _exists(path: Path) -> bool:
    return path.exists()




def _resolve_interpreters(versions: list[str]) -> dict[str, InterpreterChoice] | None:
    """Resolve the interpreter for every version, asking only where the host's
    ``python3`` is outside the version's supported range. ``None`` means the
    operator cancelled."""
    host_python = detect_python_version()
    uv_minors = uv_python_minors()
    resolved: dict[str, InterpreterChoice] = {}
    for version in versions:
        choice = choose_interpreter(version, host_python, uv_minors)
        if choice is None:
            print(level_text("INFO", t("Cancelled.")))
            return None
        resolved[version] = choice
        print(
            level_text(
                "INFO", tf("Odoo {} venv will use Python {}.", version, choice.describe())
            )
        )
    return resolved


# --- create ---------------------------------------------------------------


def _quick_profile() -> WorkspaceConfig | None:
    name = ask_text("Workspace name", required=True)
    versions_raw = ask_text("Odoo versions (comma-separated)", "18.0", required=True)
    versions = [v.strip() for v in versions_raw.split(",") if v.strip()]
    label = choose("Odoo's code: Odoo is the official one, OCB is OCA's branch of it with backported fixes",
                   list(CORE_LABELS.values()), default_index=0)
    if not label:
        return None
    oca_raw = ask_text("OCA repositories (comma-separated, optional)", "")
    oca = [r.strip() for r in oca_raw.split(",") if r.strip()]
    # The host's own cluster: on WSL 2 loopback 5432 may be another distribution's.
    return WorkspaceConfig(name=name, versions=versions, core=label.lower(), oca_repos=oca, db_port=local_db_port())


def _load_profile() -> WorkspaceConfig | None:
    path = select_file_path(requested_label=t("workspace profile"), allowed_extensions=(".json",))
    if not path:
        return None
    return _load_valid(Path(path))


def _load_valid(path: Path) -> WorkspaceConfig | None:
    """Load, normalize and validate a profile; report why when it cannot be used.
    A profile may come from anyone, and its values reach paths, generated
    scripts and odoo.conf."""
    try:
        cfg = WorkspaceConfig.load(path)
        cfg.normalize_defaults()
        cfg.validate()
    # RecursionError (a RuntimeError) is json's answer to a deeply nested file:
    # the menu loop would catch it, but without naming the profile that caused it.
    except (OSError, ValueError, TypeError, RecursionError) as error:
        print(level_text("ERROR", tf("Cannot use the profile {}: {}", str(path), error)))
        # Every action for this workspace goes through here, including the one
        # that would repair it, so the way out has to be said rather than found.
        print(level_text("INFO", tf("Edit {} and run this again.", str(path))))
        return None
    return cfg


def _create_workspace() -> None:
    source = choose(
        "New workspace", ["New (quick)", "From a profile file", "Cancel"], default_index=None
    )
    if source in ("", "Cancel"):
        return
    cfg = _quick_profile() if source == "New (quick)" else _load_profile()
    if cfg is None:
        return

    cfg.normalize_defaults()
    try:
        cfg.validate()
    except ValueError as error:
        print(level_text("ERROR", str(error)))
        return

    # Create-only: never clobber an existing workspace.
    if cfg.root.exists():
        print(
            level_text(
                "WARN",
                tf("Workspace {} already exists — use manage to modify it.", str(cfg.root)),
            )
        )
        return

    interpreters = _resolve_interpreters(list(cfg.versions))
    if interpreters is None:
        return

    commands = planners.plan_generate_workspace(cfg, exists=_exists, interpreters=interpreters)
    preview_commands(commands)
    if ask_bool("Apply this plan now?", False):
        apply_commands(commands)
        print(level_text("OK", tf("Workspace {} created.", cfg.name)))


# --- manage ---------------------------------------------------------------


def _discover_workspaces() -> list[str]:
    # list_dirs already excludes dotted entries, so the .repos cache is skipped.
    return list_dirs(str(Path(WorkspaceConfig.base_dir).expanduser()))


def _load_existing(name: str) -> WorkspaceConfig | None:
    marker = WorkspaceConfig(name=name).profile_file
    if not marker.exists():
        print(level_text("WARN", tf("No workspace.json in {} — cannot manage it.", str(marker.parent))))
        return None
    cfg = _load_valid(marker)
    if cfg is not None and cfg.name != name:
        print(level_text("ERROR", tf("{} names another workspace ({}).", str(marker), cfg.name)))
        return None
    return cfg


def _stamp() -> str:
    """Suffix for this run's backups, so a later refresh never overwrites one."""
    # Microseconds: two runs inside the same second shared a name, and the
    # second copy overwrote the first's backup.
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def _mode(path: Path) -> int | None:
    """The file's permission bits, or None when it is absent."""
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        return None


def _read(path: Path) -> str | None:
    """Current text of a generated file, or None when there is none to compare.
    Undecodable bytes are replaced, so such a file counts as changed."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _existing_interpreters(cfg: WorkspaceConfig) -> dict[str, InterpreterChoice]:
    """The interpreter each present venv was built with (from its ``pyvenv.cfg``),
    so regenerated files describe and rebuild what is really there. A version
    without a venv gets the default the tool would pick for this host."""
    host_python = detect_python_version()
    resolved: dict[str, InterpreterChoice] = {}
    for version in cfg.versions:
        pyvenv = _read(cfg.venv_dir(version) / "pyvenv.cfg")
        choice = interpreter_from_pyvenv(version, pyvenv) if pyvenv else None
        if choice is not None and choice.out_of_range:
            # Describing the venv on disk is right, but rebuilding it from these
            # files would bake an unsupported interpreter back in — say so here,
            # since this is the only moment the operator sees it.
            print(level_text("WARN", tf(
                "The venv for Odoo {} on disk was built with Python {}, outside the supported range "
                "({}). The refreshed files describe and rebuild it as it is.",
                version,
                choice.python,
                choice.crossed.describe() if choice.crossed else "",
            )))
        resolved[version] = choice or resolve_interpreter(version, host_python=host_python)
    return resolved


def _look_for_addons(cfg: WorkspaceConfig) -> None:
    """Read what ``addons-custom`` holds now, before writing the files that name it."""
    cfg.custom_addons = {
        version: find_custom_addons(cfg.addons_custom_dir, odoo_major(version)) for version in cfg.versions
    }


def _refresh_files(cfg: WorkspaceConfig) -> None:
    _look_for_addons(cfg)
    # This refresh writes every OCA repo of the profile into the addons_path without
    # cloning or linking it, which would leave Odoo pointed at nothing.
    unlinked = sorted(
        {repo for repo in cfg.oca_repos for version in cfg.versions
         if not cfg.oca_symlink_dir(repo, version).exists()}
    )
    if unlinked:
        print(level_text("WARN", tf(
            "These OCA repos are in the profile but not on disk: {}. The refreshed files name them "
            "in addons_path; run Refresh shared repos to clone and link them.",
            ", ".join(unlinked),
        )))
    commands = planners.plan_refresh_files(
        cfg, _existing_interpreters(cfg), _read, _stamp(), mode_of=_mode
    )
    if not commands:
        print(level_text("OK", t("Every generated file is already up to date.")))
        return
    print(
        level_text(
            "INFO",
            t("Only files that change are written; each existing one is kept as <file>.bak-<date> first."),
        )
    )
    _apply_if_confirmed(commands)




def _regenerate_venv(cfg: WorkspaceConfig) -> None:
    version = choose("Which version", list(cfg.versions) + ["Cancel"], default_index=None)
    if version in ("", "Cancel"):
        return
    if not confirm_with_phrase(
        tf("This removes and rebuilds .venv/odoo{}.", odoo_major(version)), "REBUILD"
    ):
        print(level_text("INFO", t("Cancelled.")))
        return
    interpreters = _resolve_interpreters([version])
    if interpreters is None:
        return
    _apply_if_confirmed(
        planners.plan_build_venv(
            cfg, version, recreate=True, interpreter=interpreters[version]
        )
    )


def _plan_libraries(cfg: WorkspaceConfig, versions: list[str]) -> list[Command]:
    """What the add-ons ask for now, into the venvs that are there. A build does it for the others."""
    return [planners.plan_addon_libraries(cfg, version) for version in versions
            if cfg.venv_ready_marker(version).exists()]


def _refresh_repos(cfg: WorkspaceConfig) -> None:
    _apply_if_confirmed(planners.plan_refresh_repos(cfg, exists=_exists) + _plan_libraries(cfg, cfg.versions))


def _cached_oca_homes(cfg: WorkspaceConfig, module: str, version: str) -> list[str]:
    """The OCA repositories of the shared cache, of any workspace, that have ``module`` in that version."""
    suffix = f"-{version}"
    return [clone.removesuffix(suffix) for clone in list_dirs(str(cfg.repos_dir / "oca"))
            if clone.endswith(suffix) and (cfg.repos_dir / "oca" / clone / module).is_dir()]


def _check_client_modules(cfg: WorkspaceConfig) -> None:
    """Say what the client's modules need and the workspace does not have, before Odoo does one at a time."""
    _look_for_addons(cfg)
    for version in cfg.versions:
        directories = [*cfg.addons_dirs(version), cfg.odoo_clone_dir(version) / "odoo" / "addons"]
        needed, missing = preflight.modules_needed(cfg.custom_addons[version], directories)
        if not needed:
            print(level_text("INFO", tf("Odoo {}: there are no modules in addons-custom.", version)))
            continue
        for module, who in missing.items():
            print(level_text("WARN", tf("Odoo {}: {} needs the module {}, which is in none of its add-ons directories.",
                                        version, ", ".join(who), module)))
            homes = _cached_oca_homes(cfg, module, version)
            if homes:
                print(level_text("INFO", tf("OCA has it in {}: add that repository to the workspace.",
                                            ", ".join(homes))))
        if not cfg.venv_ready_marker(version).exists():
            print(level_text("WARN", tf("Odoo {} has no finished venv: its Python libraries were not checked.",
                                        version)))
            continue
        asked = run(templates.module_libraries_command(cfg, version, needed))
        lacks = re.findall(r"^\[python\] (\S+) needs (.+) for \S+: (.*)$", asked.stderr, re.MULTILINE)
        if asked.returncode != 0 and not lacks:
            print(level_text("ERROR", tf("Odoo {}: the Python libraries could not be checked: {}", version,
                                         asked.stderr.strip()[-300:])))
            continue
        for module, library, why in lacks:
            print(level_text("WARN", tf("Odoo {}: {} needs the Python library {}: {}", version, module, library, why)))
        if not missing and not lacks:
            print(level_text("OK", tf("Odoo {}: what the client's modules need is all here.", version)))
        install = pip_requirements([library for _module, library, why in lacks if why == "not installed"])
        if install:
            _apply_if_confirmed([planners.plan_module_libraries(cfg, version, install)])


def _add_oca_repos(cfg: WorkspaceConfig) -> None:
    raw = ask_text("OCA repositories to add (comma-separated)", required=True)
    new = [repo for repo in dict.fromkeys(r.strip() for r in raw.split(",")) if repo and repo not in cfg.oca_repos]
    if not new:
        print(level_text("INFO", t("They are already in the workspace.")))
        return
    # Planned on a copy, like an added version: a declined or failed plan adds nothing.
    candidate = replace(cfg, oca_repos=[*cfg.oca_repos, *new])
    try:
        candidate.validate()
    except ValueError as error:
        print(level_text("ERROR", str(error)))
        return
    _look_for_addons(candidate)
    commands = planners.plan_repo_cache(candidate, exists=_exists) + planners.plan_workspace_links(candidate)
    commands += _plan_libraries(candidate, candidate.versions)
    # The files last, with the profile: a repository that cannot be cloned is not left in them.
    commands += planners.plan_refresh_files(candidate, _existing_interpreters(candidate), _read, _stamp())
    if _apply_if_confirmed(commands):
        cfg.oca_repos = candidate.oca_repos


def _ask_branches(cfg: WorkspaceConfig, repo: str, branches: list[str]) -> dict[str, str]:
    """The branch of the client's repository for each version, or none for a version it is not for."""
    chosen: dict[str, str] = {}
    for version in cfg.versions:
        if cfg.client_repo_dir(repo, version).exists():
            print(level_text("INFO", tf("{} is already there.", str(cfg.client_repo_dir(repo, version)))))
            continue
        likely = next((b for b in branches if b == version), None) or next(
            (b for b in branches if version in b), None) or (branches[0] if len(cfg.versions) == 1 else "-")
        branch = ask_text(tf("Branch for Odoo {} (- for none)", version), likely)
        if branch == "-":
            continue
        if branch not in branches or not GIT_BRANCH_RE.fullmatch(branch):
            print(level_text("ERROR", tf("{} has no branch {}. It has: {}", repo, branch, ", ".join(branches[:20]))))
            return {}
        chosen[version] = branch
    return chosen


def _add_client_repo(cfg: WorkspaceConfig) -> None:
    url = ask_text("Address of the client's repository (https or ssh)", required=True)
    if not GIT_URL_RE.fullmatch(url):
        print(level_text("ERROR", t("That is not a git address this tool can use: https://…, ssh://… or "
                                    "git@host:…, without a user or a password in an https one.")))
        return
    repo = url.rstrip("/").replace(":", "/").rsplit("/", 1)[-1].removesuffix(".git")
    if not OCA_REPO_RE.fullmatch(repo) or ".." in repo:
        print(level_text("ERROR", tf("{} is not a name for a directory.", repo)))
        return
    branches, problem = git_branches(url)
    if not branches:
        print(level_text("ERROR", tf("Cannot read {}: {}", url, problem or t("it has no branches"))))
        print(level_text("INFO", tf("This tool never asks for a password. Try it yourself first: git ls-remote {}", url)))
        return
    chosen = _ask_branches(cfg, repo, branches)
    if not chosen or not _apply_if_confirmed(
            planners.plan_client_repository(cfg, url, repo, chosen) + _plan_libraries(cfg, list(chosen))):
        return
    for version in chosen:
        home = cfg.client_repo_dir(repo, version)
        if not any(home == path or home in path.parents
                   for path in find_custom_addons(cfg.addons_custom_dir, odoo_major(version))):
            print(level_text("WARN", tf("No Odoo module found in {}.", str(home))))
    print(level_text("INFO", t("Now the files that name the add-ons directories:")))
    _refresh_files(cfg)
    _check_client_modules(cfg)


def _change_core(cfg: WorkspaceConfig) -> None:
    """Official Odoo to OCB, or back, for every version. The databases stay as they are."""
    candidate = replace(cfg, core="odoo" if cfg.core == "ocb" else "ocb")
    print(level_text("INFO", tf("{} runs on {}. This changes it to {}, for all its versions.",
                                cfg.name, cfg.core_label, candidate.core_label)))
    _look_for_addons(candidate)
    commands = planners.plan_repo_cache(candidate, exists=_exists)
    commands += planners.plan_core_requirements(
        candidate, [v for v in candidate.versions if candidate.venv_ready_marker(v).exists()])
    commands += planners.plan_refresh_files(candidate, _existing_interpreters(candidate), _read, _stamp())
    if _apply_if_confirmed(commands):
        cfg.core = candidate.core
        print(level_text("INFO", t("Stop the instances you have running. In each database you keep, update every "
                                   "module once (-u all): its views and data are still the other core's.")))


def _add_version(cfg: WorkspaceConfig) -> None:
    version = ask_text("New Odoo version (e.g. 19.0)", required=True)
    error = version_error(version)
    if error:
        print(level_text("ERROR", error))
        return
    if version in cfg.versions:
        print(level_text("WARN", tf("{} is already in the workspace.", version)))
        return
    # Plan on a copy: the loaded profile changes only once the plan has run, so
    # a declined or failed plan leaves nothing half-added for later actions.
    candidate = replace(cfg, versions=[*cfg.versions, version])
    candidate.normalize_defaults()
    try:
        candidate.validate()
    except ValueError as error:
        print(level_text("ERROR", str(error)))
        return
    # Ports are derived from a version's rank among the configured ones, so
    # adding an older major renumbers every version above it. That is only
    # visible in the heredoc bodies of the preview, and a running instance keeps
    # the port its config no longer names.
    moved = [
        (existing, cfg.http_port_for(existing), candidate.http_port_for(existing))
        for existing in cfg.versions
        if cfg.http_port_for(existing) != candidate.http_port_for(existing)
    ]
    if moved:
        print(level_text("WARN", tf(
            "Adding {} moves the port of every later version: {}. Stop any instance you have "
            "running before applying, and use the new port afterwards.",
            version,
            ", ".join(f"{existing} {before} -> {after}" for existing, before, after in moved),
        )))
    if _plan_added_version(candidate, version):
        cfg.versions = candidate.versions


def _plan_added_version(cfg: WorkspaceConfig, version: str) -> bool:
    # Clone if needed, link and refresh the generated files (new conf/scripts,
    # updated profile; hand-edited files kept as .bak), and build the new
    # version's venv unless a previous build finished (its ready marker) — every
    # other version keeps the interpreter its venv was really built with.
    _look_for_addons(cfg)
    interpreters = _existing_interpreters(cfg)
    if not cfg.venv_ready_marker(version).exists():
        chosen = _resolve_interpreters([version])
        if chosen is None:
            return False
        interpreters.update(chosen)
    commands = planners.plan_repo_cache(cfg, exists=_exists) + planners.plan_workspace_links(cfg)
    # The venv is built before the files are refreshed, so a failed build leaves
    # the workspace's profile listing only the versions it really has.
    if not cfg.venv_ready_marker(version).exists():
        commands += planners.plan_build_venv(cfg, version, interpreter=interpreters[version])
    commands += planners.plan_refresh_files(cfg, interpreters, _read, _stamp())
    return _apply_if_confirmed(commands)


def _manage_workspace() -> None:
    names = _discover_workspaces()
    if not names:
        print(level_text("INFO", t("No workspaces found.")))
        return
    name = choose("Existing workspaces", names + ["Back"], default_index=None)
    if name in ("", "Back"):
        return
    cfg = _load_existing(name)
    if cfg is None:
        return

    while True:
        action = choose(
            tf("Manage {}", cfg.name),
            [
                "Refresh generated files",
                "Regenerate a venv",
                "Refresh shared repos",
                "Add a version",
                "Change between Odoo and OCB",
                "Add OCA repositories",
                "Add a client's repository",
                "Check what the client's modules need",
                "Capture a database's mail in Mailpit",
                "Restore a database's mail configuration",
                "Check whether a database can mail out",
                "Neutralise a database",
                "Give a neutralised database its production settings back",
                "Check whether a database can act on the outside",
                "Back",
            ],
            default_index=None,
        )
        if action in ("", "Back"):
            return
        if action == "Refresh generated files":
            _refresh_files(cfg)
        elif action == "Regenerate a venv":
            _regenerate_venv(cfg)
        elif action == "Refresh shared repos":
            _refresh_repos(cfg)
        elif action == "Add a version":
            _add_version(cfg)
        elif action == "Change between Odoo and OCB":
            _change_core(cfg)
        elif action == "Add OCA repositories":
            _add_oca_repos(cfg)
        elif action == "Add a client's repository":
            _add_client_repo(cfg)
        elif action == "Check what the client's modules need":
            _check_client_modules(cfg)
        elif action == "Capture a database's mail in Mailpit":
            capture_mail(cfg.db_host, cfg.db_port, cfg.db_user)
        elif action == "Restore a database's mail configuration":
            restore_mail(cfg.db_host, cfg.db_port, cfg.db_user)
        elif action == "Check whether a database can mail out":
            check_mail(cfg.db_host, cfg.db_port, cfg.db_user)
        elif action == "Neutralise a database":
            neutralise_database(cfg.db_host, cfg.db_port, cfg.db_user,
                                f"http://127.0.0.1:{cfg.http_port_for(cfg.versions[0])}")
        elif action == "Give a neutralised database its production settings back":
            restore_production(cfg.db_host, cfg.db_port, cfg.db_user)
        elif action == "Check whether a database can act on the outside":
            check_neutralisation(cfg.db_host, cfg.db_port, cfg.db_user)


# --- entry ----------------------------------------------------------------


def workspace_menu() -> None:
    while True:
        action = choose(
            "\nWorkspaces",
            ["Create a workspace", "Manage an existing workspace", "Back"],
            default_index=None,
        )
        if action in ("", "Back"):
            return
        if action == "Create a workspace":
            _create_workspace()
        elif action == "Manage an existing workspace":
            _manage_workspace()
