#!/usr/bin/env python3
"""Run what installs the add-ons' Python libraries in a workspace, with a real virtualenv and pip.

The libraries are wheels made here. What must hold: each version gets its own repositories' libraries, a
library that would change what Odoo asks for is said and not installed, and does not stop the others.

    python tools/verify_addon_libraries.py

Needs python3 with venv, and bash. No network, nothing written outside its temporary directory.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odoo_dwg import planners, templates  # noqa: E402
from odoo_dwg.models import WorkspaceConfig  # noqa: E402
from odoo_dwg.system import find_custom_addons, run  # noqa: E402

failures: list[str] = []


def check(what: str, good: bool, detail: str = "") -> None:
    print(f"[{'OK' if good else 'FAIL'}] {what}" + (f"\n       {detail.strip()}" if not good and detail else ""))
    if not good:
        failures.append(what)


def wheel(folder: Path, name: str, version: str) -> None:
    info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as archive:
        archive.writestr(f"{name}.py", f"__version__ = '{version}'\n")
        archive.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nGenerator: x\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(f"{info}/RECORD", "")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="odwg-addon-libraries-") as folder:
        top = Path(folder)
        wheels = top / "wheels"
        wheels.mkdir()
        for name, version in (("pinned", "1.0"), ("pinned", "2.0"), ("alpha", "1.0"), ("beta", "1.0"),
                              ("gamma", "1.0"), ("delta", "1.0"), ("other", "1.0")):
            wheel(wheels, name, version)
        os.environ.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=str(wheels), PIP_DISABLE_PIP_VERSION_CHECK="1")
        WorkspaceConfig.base_dir = str(top / "workspaces")
        cfg = WorkspaceConfig(name="acme", versions=["17.0", "18.0"], oca_repos=["web"])
        cfg.normalize_defaults()
        venv = cfg.venv_dir("18.0")
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        pip = venv / "bin" / "pip"
        subprocess.run([str(pip), "install", "-q", "pinned==1.0"], check=True)

        clone = cfg.oca_clone_dir("web", "18.0")
        write(clone / "requirements.txt", "# generated from manifests external_dependencies\nalpha\npinned>=2 # new\nmissing\n")
        cfg.oca_symlink_dir("web", "18.0").parent.mkdir(parents=True)
        cfg.oca_symlink_dir("web", "18.0").symlink_to(clone)
        custom = cfg.addons_custom_dir
        write(custom / "odoo18" / "client" / "requirements.txt", 'beta ; python_version >= "3"')
        write(custom / "odoo18-shared" / "requirements.txt", "gamma\n")
        write(custom / "odoo17" / "client" / "requirements.txt", "other\n")

        ran = run(planners.plan_addon_libraries(cfg, "18.0").command)
        output = ran.stdout + ran.stderr
        check("the step ends although two libraries cannot be installed", ran.returncode == 0, output)
        frozen = subprocess.run([str(pip), "freeze"], capture_output=True, text=True, check=True).stdout.split()
        check("each repository of the version gives its libraries, and what Odoo asked for stays",
              frozen == ["alpha==1.0", "beta==1.0", "gamma==1.0", "pinned==1.0"], str(frozen))
        check("the two are said, with the file and the reason",
              all(f"[WARN] {name}, of {cfg.addons_oca_dir}/odoo18/web/requirements.txt, is not installed: ERROR" in output
                  for name in ("pinned>=2", "missing")), output)

        module = custom / "odoo18" / "client" / "acme_edi"
        write(module / "__manifest__.py", "{'external_dependencies': {'python': ['alpha', 'delta', 'pinned>=2']}}")
        cfg.custom_addons["18.0"] = find_custom_addons(custom, 18)
        asked = run(templates.module_libraries_command(cfg, "18.0", ["acme_edi"]))
        check("the venv says which of a module's libraries it lacks",
              asked.returncode == 1 and asked.stderr.split("\n")[:2] == [
                  "[python] acme_edi needs delta for 18.0: not installed",
                  "[python] acme_edi needs pinned>=2 for 18.0: 1.0 installed"], asked.stderr)
        ran = run(planners.plan_module_libraries(cfg, "18.0", ("delta",)).command)
        check("the missing one goes in", ran.returncode == 0 and "Successfully installed delta" in ran.stdout, ran.stderr)
        ran = run(planners.plan_module_libraries(cfg, "18.0", ("pinned>=2",)).command)
        check("one that would change what Odoo asked for fails by name",
              ran.returncode != 0 and "pinned" in ran.stderr, ran.stderr)
    print(f"\n{len(failures)} failure(s)" if failures else "\nEverything as expected.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
