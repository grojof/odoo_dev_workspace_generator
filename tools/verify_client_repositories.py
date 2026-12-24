#!/usr/bin/env python3
"""Run the plans that put repositories into a workspace, against git repositories made here.

What a unit test cannot show: that git does what the commands expect. An OCA repository without the version's
branch must leave the workspace without it and say so, one that does not exist must stop the plan, and a
client's repository must end where Odoo is told to look for its modules, also when a submodule cannot be read.

    python tools/verify_client_repositories.py

Needs git and bash. No network, no PostgreSQL, nothing written outside its temporary directory.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odoo_dwg import planners, templates  # noqa: E402
from odoo_dwg.models import WorkspaceConfig  # noqa: E402
from odoo_dwg.system import find_custom_addons, git_branches, run  # noqa: E402

failures: list[str] = []


def check(what: str, good: bool, detail: str = "") -> None:
    print(f"[{'OK' if good else 'FAIL'}] {what}" + (f"\n       {detail.strip()}" if not good and detail else ""))
    if not good:
        failures.append(what)


def git(where: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "protocol.file.allow=always", *args], check=True, capture_output=True)


def repository(path: Path, branches: dict[str, list[str]], submodule: Path | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q")
    for number, (branch, modules) in enumerate(branches.items()):
        git(path, "checkout", "-q", "--orphan", branch)
        if number:
            git(path, "rm", "-rfq", ".")
        for module in modules:
            (path / module).mkdir(parents=True, exist_ok=True)
            (path / module / "__manifest__.py").write_text("{'name': 'x'}\n")
        if submodule:
            git(path, "submodule", "--quiet", "add", "--force", str(submodule), "vendor/partner")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", branch)
    return path


def apply(commands: list) -> tuple[int, str]:
    output = ""
    for command in commands:
        result = run(command.command)
        output += result.stdout + result.stderr
        if result.returncode:
            return result.returncode, output
    return 0, output


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="odwg-client-repos-") as folder:
        top = Path(folder)
        WorkspaceConfig.base_dir = str(top / "workspaces")
        WorkspaceConfig.oca_url_base = (top / "OCA").as_uri()
        WorkspaceConfig.odoo_repo_url = (top / "odoo").as_uri()
        repository(top / "odoo", {"17.0": ["addons/sale"], "18.0": ["addons/sale"]})
        repository(top / "OCA" / "web.git", {"18.0": ["web_responsive"]})
        partner = repository(top / "partner", {"18.0": ["partner_x"]})
        client = repository(top / "odoo-addons", {"17.0": ["acme_old"], "18.0": ["acme_new", "extra/acme_more"]},
                            submodule=partner)

        cfg = WorkspaceConfig(name="acme", versions=["17.0", "18.0"], oca_repos=["web"])
        cfg.normalize_defaults()
        plan = planners.plan_repo_cache(cfg, exists=Path.exists) + planners.plan_workspace_links(cfg)
        code, output = apply(plan)
        check("a workspace with an OCA repository without one of the versions is made", code == 0, output)
        check("it says which version goes without it",
              "[WARN] OCA web has no 17.0 branch: Odoo 17.0 goes without it" in output, output)
        check("the version that has the branch gets its modules",
              (cfg.oca_symlink_dir("web", "18.0") / "web_responsive").is_dir())
        check("the other gets no link to nothing", not os.path.lexists(cfg.oca_symlink_dir("web", "17.0")))

        cfg.oca_repos = ["web", "nowhere"]
        code, output = apply(planners.plan_repo_cache(cfg, exists=Path.exists))
        check("a repository OCA does not have stops the plan and is named",
              code != 0 and "does OCA have a repository nowhere?" in output, f"{code} {output}")
        cfg.oca_repos = ["web"]

        # OCA creates the branch later.
        git(top / "OCA" / "web.git", "branch", "17.0", "18.0")
        code, output = apply(planners.plan_refresh_repos(cfg, exists=Path.exists))
        check("refreshing the shared repos brings a branch created later",
              code == 0 and (cfg.oca_symlink_dir("web", "17.0") / "web_responsive").is_dir(), output)

        branches, problem = git_branches(str(client))
        check("the client's branches are read", sorted(branches) == ["17.0", "18.0"], problem)
        none, problem = git_branches(str(top / "missing"))
        check("a repository that is not there says why", not none and "missing" in problem, problem)

        # git refuses a local submodule by default: the way a private one without a key fails.
        code, output = apply(planners.plan_client_repository(cfg, str(client), "odoo-addons", {"17.0": "17.0"}))
        check("a submodule that cannot be read does not lose the rest",
              code == 0 and "[WARN] A submodule of odoo-addons could not be read" in output, f"{code} {output}")
        os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")
        code, output = apply(planners.plan_client_repository(cfg, str(client), "odoo-addons", {"18.0": "18.0"}))
        check("a client's repository is cloned with its submodules", code == 0 and "[WARN]" not in output, output)

        for version, modules in {"17.0": {"acme_old"}, "18.0": {"acme_new", "acme_more", "partner_x"}}.items():
            cfg.custom_addons[version] = find_custom_addons(cfg.addons_custom_dir, int(version[:2]))
            line = next(row for row in templates.render_odoo_conf(cfg, version).splitlines()
                        if row.startswith("addons_path = "))
            seen = {m.parent.name for path in line.removeprefix("addons_path = ").split(",")
                    for m in Path(path).glob("*/__manifest__.py")}
            check(f"Odoo {version} is told where its modules are, and only its own",
                  {m for m in seen if m not in ("sale", "web_responsive")} == modules, str(seen))
    print(f"\n{len(failures)} failure(s)" if failures else "\nEverything as expected.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
