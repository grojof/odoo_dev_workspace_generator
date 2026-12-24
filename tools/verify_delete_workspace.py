#!/usr/bin/env python3
"""Delete a workspace and a database, for real: what must go goes, and what exists nowhere else stays.

With git repositories, a workspace and a PostgreSQL cluster of its own, all in a temporary directory.

    python3 tools/verify_delete_workspace.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

from verify_client_repositories import apply, git, repository  # noqa: E402
from verify_mail_capture import Cluster, _bindir  # noqa: E402

from odoo_dwg import planners  # noqa: E402
from odoo_dwg.models import WorkspaceConfig  # noqa: E402
from odoo_dwg.system import client_work, running_from  # noqa: E402

failures: list[str] = []


def check(what: str, good: bool, detail: object = "") -> None:
    print(f"[{'OK' if good else 'FAIL'}] {what}" + (f"\n       {detail}" if not good else ""))
    if not good:
        failures.append(what)


def _workspace(top: Path) -> WorkspaceConfig:
    """A workspace as the tool makes it, with a client's repository per version and an OCA one."""
    cfg = WorkspaceConfig(name="acme", versions=["17.0", "18.0"], oca_repos=["web"])
    cfg.normalize_defaults()
    code, output = apply(planners.plan_repo_cache(cfg, exists=Path.exists) + planners.plan_workspace_links(cfg)
                         + planners.plan_client_repository(cfg, (top / "client").as_uri(), "client",
                                                           {"17.0": "17.0", "18.0": "18.0"})
                         + planners.plan_refresh_files(cfg, None, lambda path: None))
    if code:
        raise SystemExit(f"fixture failed: {output}")
    venv = cfg.venv_dir("18.0") / "bin"
    venv.mkdir(parents=True)
    shutil.copy2("/bin/sleep", venv / "python")
    (cfg.root / "logs").mkdir()
    (cfg.root / "logs" / "restore-acme.stderr").write_text("")
    Path(f"{cfg.config_file('18.0')}.bak-1").write_text("old")
    return cfg


def workspaces(top: Path) -> None:
    WorkspaceConfig.base_dir = str(top / "workspaces")
    WorkspaceConfig.oca_url_base = (top / "OCA").as_uri()
    WorkspaceConfig.odoo_repo_url = (top / "odoo").as_uri()
    versions = {"17.0": ["module_a"], "18.0": ["module_a"]}
    repository(top / "odoo", {"17.0": ["addons/sale"], "18.0": ["addons/sale"]})
    repository(top / "OCA" / "web.git", versions)
    partner = repository(top / "partner", {"18.0": ["partner_x"]})
    repository(top / "client", versions, submodule=partner)
    # Git refuses submodules in local files unless told. For these processes only.
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")

    cfg = _workspace(top)
    custom, clone = cfg.addons_custom_dir, cfg.client_repo_dir("client", "18.0")
    clones, only_here = client_work(custom)
    check("a clone as it came can go, with its submodule", len(clones) == 2 and not only_here
          and (clone / "vendor/partner/partner_x").is_dir(), (clones, only_here))

    def kept(what: str, where: Path, prepare, undo) -> None:
        prepare()
        found = client_work(custom)[1]
        check(f"{what} stops it, and is named", list(found) == [where], found)
        undo()

    note = clone / "module_a" / "note.py"
    kept("a file without a commit", clone, lambda: note.write_text("x"), note.unlink)
    kept("a change kept with git stash", clone, lambda: (note.write_text("x"), git(clone, "stash", "-u")),
         lambda: git(clone, "stash", "drop"))

    def commit() -> None:
        git(clone, "checkout", "-q", "-b", "work")
        note.write_text("x")
        git(clone, "add", "-A")
        git(clone, "commit", "-q", "-m", "work")
        git(clone, "checkout", "-q", "18.0")

    kept("a commit in another branch that was not pushed", clone, commit, lambda: git(clone, "push", "-q", "origin", "work"))
    check("and once pushed, it does not", not client_work(custom)[1], client_work(custom)[1])

    inner = clone / "vendor/partner"

    def commit_inside() -> None:
        (inner / "more.py").write_text("x")
        git(inner, "add", "-A")
        git(inner, "commit", "-q", "-m", "more")

    commit_inside()
    check("a commit inside a submodule stops it", inner in client_work(custom)[1], client_work(custom)[1])
    git(inner, "reset", "-q", "--hard", "HEAD~1")

    def ignored() -> None:
        with (clone / ".git/info/exclude").open("a") as exclude:
            exclude.write("local.cfg\n__pycache__/\n")
        (clone / "module_a/__pycache__").mkdir()
        (clone / "module_a/__pycache__/x.pyc").write_text("")

    ignored()
    check("what Python compiles does not count", not client_work(custom)[1], client_work(custom)[1])
    kept("a file that git ignores", clone, lambda: (clone / "local.cfg").write_text("x"), (clone / "local.cfg").unlink)
    loose = custom / "acme_fix"
    kept("a module in no repository", loose, lambda: (loose.mkdir(), (loose / "__manifest__.py").write_text("{}")),
         lambda: shutil.rmtree(loose))

    server = subprocess.Popen([cfg.venv_dir("18.0") / "bin" / "python", "30"])
    check("a server running from the workspace is found", any(str(server.pid) in line for line in running_from(cfg.root)))
    server.kill()
    server.wait()
    check("and nothing else is", not running_from(cfg.root), running_from(cfg.root))

    # One OCA repository out: its links go, the shared clone stays.
    code, output = apply(planners.plan_unlink_oca(cfg, "web"))
    check("the links to an OCA repository go, and its clone stays", code == 0
          and not cfg.oca_symlink_dir("web", "18.0").is_symlink() and cfg.oca_clone_dir("web", "18.0").is_dir(), output)
    apply(planners.plan_workspace_links(cfg))

    (cfg.root / "notes.txt").write_text("mine")
    (cfg.root / "config" / "nginx.conf").write_text("mine")
    code, output = apply(planners.plan_delete_workspace(cfg, client_work(custom)[0]))
    left = sorted(str(p.relative_to(cfg.root)) for p in cfg.root.rglob("*") if not p.is_dir())
    check("the workspace goes, and the files the tool did not make stay", code == 0
          and left == ["config/nginx.conf", "notes.txt"], (output, left))
    check("the shared clones stay", cfg.oca_clone_dir("web", "18.0").is_dir() and cfg.odoo_clone_dir("18.0").is_dir())
    shutil.rmtree(cfg.root)
    cfg = _workspace(top)
    code, output = apply(planners.plan_delete_workspace(cfg, client_work(cfg.addons_custom_dir)[0]))
    check("with nothing else in it, its directory goes too", code == 0 and not cfg.root.exists(), output)


def databases(top: Path, bindir: Path) -> None:
    cluster = Cluster(top, bindir)
    cluster.start()
    try:
        cfg = WorkspaceConfig(name="acme", versions=["18.0"], db_host=str(cluster.sock), db_port=cluster.port,
                              db_user="postgres")
        cfg.normalize_defaults()

        def exists(name: str) -> bool:
            return cluster.value(f"SELECT count(*) FROM pg_database WHERE datname = '{name}'", "postgres") == "1"

        for name, hidden in (("acme-18", "false"), ("half", "true")):
            cluster.sql(f'CREATE DATABASE "{name}" IS_TEMPLATE {hidden}')
            store = top / "filestore" / name
            (store / "ab").mkdir(parents=True)
            code, output = apply(planners.plan_delete_database(cfg, name, [store]))
            check(f"the database {name} goes with its files", code == 0 and not exists(name) and not store.exists(), output)

        cluster.sql("CREATE DATABASE used")
        store = top / "filestore" / "used"
        store.mkdir()
        client = subprocess.Popen([bindir / "psql", "-h", str(cluster.sock), "-p", str(cluster.port), "-U", "postgres",
                                   "-d", "used", "-c", "SELECT pg_sleep(20)"], stdout=subprocess.DEVNULL)
        while cluster.value("SELECT count(*) FROM pg_stat_activity WHERE datname = 'used'", "postgres") == "0":
            pass
        code, output = apply(planners.plan_delete_database(cfg, "used", [store]))
        check("one in use stays, with its files", code != 0 and exists("used") and store.is_dir(), output)
        client.kill()
        client.wait()
    finally:
        cluster.stop()


def main() -> int:
    bindir = _bindir()
    if bindir is None:
        print("PostgreSQL is not installed.")
        return 2
    with tempfile.TemporaryDirectory(prefix="odwg-delete-") as folder:
        top = Path(folder)
        workspaces(top)
        databases(top, bindir)
    print(f"\n{len(failures)} check(s) failed." if failures else
          "\nWhat the tool made goes, and what exists nowhere else stays.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
