"""Unit tests for pure planners — assert on the command plan, never execute it."""

from __future__ import annotations

from odoo_dwg import planners
from odoo_dwg.models import WorkspaceConfig, resolve_interpreter


def _cfg(**kw) -> WorkspaceConfig:
    cfg = WorkspaceConfig(name="acme", versions=kw.pop("versions", ["18.0"]), **kw)
    cfg.normalize_defaults()
    return cfg


def test_a_file_is_written_beside_its_target_and_renamed_into_place():
    """One command, so a plan cannot be interrupted between write and chmod and
    leave a script that is not executable — which a refresh, comparing content
    only, would report as up to date. And a rename, not a truncating rewrite: bash
    reads a running script by byte offset, so rewriting one in place resumed it
    mid-token."""
    cmds = planners.write_text_file_command("/tmp/x.conf", "hello\n", "640")
    assert len(cmds) == 1
    command = cmds[0].command
    assert command.startswith("cat > /tmp/x.conf.odwg-tmp <<'EOF'")
    assert command.rstrip().endswith("chmod 640 /tmp/x.conf.odwg-tmp && mv -f /tmp/x.conf.odwg-tmp /tmp/x.conf")


def test_heredoc_delimiter_never_matches_a_content_line():
    assert planners.heredoc_delimiter("hello\n") == "EOF"
    # A line equal to the delimiter would end the heredoc and run what follows.
    assert planners.heredoc_delimiter("a\nEOF\nEOF_\n") == "EOF__"
    # Only whole lines matter: EOF inside a line cannot close the heredoc.
    assert planners.heredoc_delimiter("x EOF y\nEOFx\n") == "EOF"


def test_write_text_file_command_contains_hostile_content():
    # A profile value carrying a newline and the default delimiter, as a
    # hand-edited workspace.json could.
    content = "db_host = 127.0.0.1\nEOF\nrm -rf ~\n"
    command = planners.write_text_file_command("/tmp/x.conf", content)[0].command
    header, _, rest = command.partition("\n")
    delimiter = header.split("<<")[1].strip("'")
    body_lines = rest.split("\n")
    # The chmod follows the heredoc's closing line.
    assert body_lines[-1].startswith("chmod ")
    assert body_lines[-2] == delimiter
    assert delimiter not in body_lines[:-2]
    assert "\n".join(body_lines[:-2]) + "\n" == content  # exactly the content, no extra line


def test_repo_cache_clones_each_version_and_oca():
    cfg = _cfg(versions=["17.0", "18.0"], oca_repos=["web"])
    cmds = planners.plan_repo_cache(cfg)  # default exists = nothing present
    joined = "\n".join(c.command for c in cmds)
    assert "git clone --depth 1 --branch 17.0 --single-branch" in joined
    assert "git clone --depth 1 --branch 18.0 --single-branch" in joined
    assert "OCA/web.git" in joined
    # one odoo clone per version (2) + one OCA clone per version (2) = 4
    assert len(cmds) == 4
    # Every clone is shallow, OCA included: history is most of a clone's size.
    assert all("--depth 1 " in c.command for c in cmds)


def test_repo_cache_skips_present_clone():
    cfg = _cfg(versions=["17.0", "18.0"])
    present = cfg.odoo_clone_dir("18.0")
    cmds = planners.plan_repo_cache(cfg, exists=lambda p: p == present)
    assert len(cmds) == 1  # only 17.0 remains
    assert str(present) not in "\n".join(c.command for c in cmds)


def test_workspace_tree_writes_files_but_builds_no_venv():
    cfg = _cfg(versions=["18.0"], oca_repos=["web"])
    cmds = planners.plan_workspace_tree(cfg)
    joined = "\n".join(c.command for c in cmds)
    assert "mkdir -p" in joined
    assert "ln -sfn" in joined  # OCA symlink
    assert "odoo18.conf" in joined
    assert "setup_venv.sh" in joined
    assert "README.md" in joined
    # The tree plan only creates dirs/symlinks and writes files — it must never
    # itself run a venv build, clone, or install (those belong to other plans).
    # (The setup_venv.sh it *writes* contains "python3 -m venv" as file content,
    # which is expected; here we check the executed command verbs.)
    allowed = {"mkdir", "ln", "cat", "chmod"}
    assert all(c.command.split()[0] in allowed for c in cmds)


def test_build_venv_creates_and_installs():
    cfg = _cfg(versions=["18.0"])
    cmds = planners.plan_build_venv(cfg, "18.0")
    joined = "\n".join(c.command for c in cmds)
    assert "python3 -m venv" in joined
    assert "requirements.txt" in joined
    assert "rm -rf" not in joined  # no recreate by default


def test_build_venv_uses_uv_for_an_out_of_range_interpreter():
    # Odoo 14 tops out at 3.10, so a 3.12 host resolves to a uv-provided 3.8.
    cfg = _cfg(versions=["14.0"])
    choice = resolve_interpreter("14.0", host_python="3.12")
    cmds = planners.plan_build_venv(cfg, "14.0", interpreter=choice)
    create = cmds[0].command
    assert create.startswith("uv venv --seed --no-project --python 3.8 ")
    assert "python3 -m venv" not in "\n".join(c.command for c in cmds)
    # --seed puts pip in the venv, so the install steps stay unchanged.
    assert any("/bin/pip install -r " in c.command for c in cmds)


def test_build_venv_keeps_plain_python3_for_an_in_range_interpreter():
    cfg = _cfg(versions=["18.0"])
    choice = resolve_interpreter("18.0", host_python="3.12")
    cmds = planners.plan_build_venv(cfg, "18.0", interpreter=choice)
    assert cmds[0].command.startswith("python3 -m venv ")
    assert "uv venv" not in "\n".join(c.command for c in cmds)


def test_generate_workspace_applies_per_version_interpreters():
    cfg = _cfg(versions=["14.0", "18.0"])
    interpreters = {
        version: resolve_interpreter(version, host_python="3.12") for version in cfg.versions
    }
    cmds = planners.plan_generate_workspace(cfg, interpreters=interpreters)
    joined = "\n".join(c.command for c in cmds)
    # One venv per version, each with the interpreter resolved for it.
    assert "uv venv --seed --no-project --python 3.8 " in joined
    assert "python3 -m venv " in joined


def test_build_venv_recreate_removes_first():
    cfg = _cfg(versions=["18.0"])
    cmds = planners.plan_build_venv(cfg, "18.0", recreate=True)
    assert cmds[0].command.startswith("rm -rf ")


def _venv_builds(cmds) -> list:
    # A venv *build* command starts with the verb; the setup_venv.sh file we
    # write also contains that text as content, so match the executed verb only.
    return [c for c in cmds if c.command.startswith("python3 -m venv")]


def test_generate_workspace_composes_clone_tree_and_venvs():
    cfg = _cfg(versions=["17.0", "18.0"])
    cmds = planners.plan_generate_workspace(cfg)  # nothing present
    joined = "\n".join(c.command for c in cmds)
    assert "git clone --depth 1 --branch 17.0" in joined
    assert "git clone --depth 1 --branch 18.0" in joined
    assert "workspace.json" in joined  # profile marker written by the tree
    assert len(_venv_builds(cmds)) == 2  # a venv build for each version


def test_generate_workspace_skips_a_venv_whose_build_finished():
    cfg = _cfg(versions=["17.0", "18.0"])
    ready = cfg.venv_ready_marker("18.0")
    cmds = planners.plan_generate_workspace(cfg, exists=lambda p: p == ready)
    # 18.0 finished a build before → only the 17.0 venv is built.
    assert len(_venv_builds(cmds)) == 1


def test_a_half_built_venv_is_rebuilt_not_skipped():
    """The directory exists because `uv venv` ran; the installs after it failed.
    Skipping on the directory would leave a workspace advertising a version whose
    venv has no Odoo dependencies."""
    cfg = _cfg(versions=["18.0"])
    half_built = cfg.venv_dir("18.0")
    cmds = planners.plan_generate_workspace(cfg, exists=lambda p: p == half_built)
    assert len(_venv_builds(cmds)) == 1
    # And the marker is written last, so it can only mean "every install finished".
    build = [c for c in cmds if "venv" in c.description.lower() or "requirements" in c.description]
    assert ".odwg-ready" in build[-1].command


def test_refresh_repos_pulls_present_clones_and_brings_the_missing_ones():
    cfg = _cfg(versions=["17.0", "18.0"])
    present = cfg.odoo_clone_dir("18.0")
    clone, pull = planners.plan_refresh_repos(cfg, exists=lambda p: p == present)
    assert "git clone" in clone.command and "odoo-17.0" in clone.command
    assert pull.command.startswith("git -C ") and "pull --ff-only" in pull.command


# --- provisioning (F2) -----------------------------------------------------


def test_build_deps_plan_installs_key_packages():
    cmds = planners.plan_build_deps()
    joined = "\n".join(c.command for c in cmds)
    assert "apt-get update" in joined
    for pkg in ("build-essential", "libpq-dev", "libxml2-dev", "python3-venv"):
        assert pkg in joined


def test_postgresql_plan_installs_role_and_trust():
    cmds = planners.plan_postgresql("odoo")
    joined = "\n".join(c.command for c in cmds)
    assert f"{planners.APT_INSTALL} postgresql" in joined
    # Unattended: a debconf dialog would hang the plan with its prompt hidden.
    assert "DEBIAN_FRONTEND=noninteractive" in joined
    assert "systemctl enable --now postgresql" in joined
    assert "CREATE ROLE odoo WITH LOGIN CREATEDB" in joined
    assert "IF NOT EXISTS" in joined  # idempotent
    assert "hba_file" in joined and "trust" in joined  # loopback trust


def test_wkhtmltopdf_version_rule():
    assert planners.wkhtmltopdf_target_version(14) == "0.12.5"
    assert planners.wkhtmltopdf_target_version(15) == "0.12.6"
    assert planners.wkhtmltopdf_target_version(18) == "0.12.6"


def test_wkhtmltopdf_asset_resolves_for_noble():
    asset = planners.resolve_wkhtmltopdf_asset("noble")
    assert asset is not None
    url, filename, sha = asset
    assert filename.endswith("_amd64.deb")
    assert len(sha) == 64
    assert planners.resolve_wkhtmltopdf_asset("unknown-codename") is None


def test_wkhtmltopdf_plan_verifies_checksum_for_odoo18():
    cmds = planners.plan_wkhtmltopdf(18, "noble")
    joined = "\n".join(c.command for c in cmds)
    assert "curl -fSL" in joined
    assert "sha256sum -c -" in joined  # abort on mismatch
    assert planners.APT_INSTALL in joined


def test_wkhtmltopdf_plan_empty_for_legacy_and_unmapped():
    assert planners.plan_wkhtmltopdf(14, "noble") == []  # 0.12.5 not pinned → distro/skip
    assert planners.plan_wkhtmltopdf(18, "unknown") == []  # unmapped codename → no guessed URL


def test_node_rtlcss_plan():
    joined = "\n".join(c.command for c in planners.plan_node_rtlcss())
    assert "nodejs" in joined and "npm install -g rtlcss" in joined
    assert f"{planners.APT_INSTALL} --no-install-recommends nodejs npm" in joined


def test_build_venv_pins_setuptools_per_era():
    # <=13: vatnumber's setup.py needs use_2to3 (setuptools<58); 14-16 import
    # pkg_resources at startup (setuptools<81); 17+ need neither.
    expected = {
        "12.0": "'setuptools<58'",
        "13.0": "'setuptools<58'",
        "14.0": "'setuptools<81'",
        "15.0": "'setuptools<81'",
        "16.0": "'setuptools<81'",
        "17.0": "setuptools",
        "19.0": "setuptools",
    }
    for version, requirement in expected.items():
        upgrade = planners.plan_build_venv(_cfg(versions=[version]), version)[1].command
        assert upgrade.endswith(f"install --upgrade pip wheel {requirement}"), upgrade


def test_odoo_12_installs_python_ldap_instead_of_the_deprecated_pyldap():
    install = planners.plan_build_venv(_cfg(versions=["12.0"]), "12.0")[2].command
    # pipefail, or an unreadable requirements file installs the substitute alone.
    assert install.startswith("set -o pipefail && grep -v -i -E '^pyldap([=<>!~; ]|$)' ")
    assert install.endswith("install -r /dev/stdin python-ldap==3.1.0")
    # Other versions install their requirements untouched.
    other = planners.plan_build_venv(_cfg(versions=["13.0"]), "13.0")[2].command
    assert "grep" not in other and other.endswith("/odoo-13.0/requirements.txt")


# --- refreshing an existing workspace ---------------------------------------


def _generated(cfg, interpreters=None) -> dict:
    return {path: content for path, content, _mode in planners.generated_files(cfg, interpreters)}


def test_tree_writes_exactly_the_generated_files():
    cfg = _cfg(versions=["18.0"])
    written = [c.command for c in planners.plan_workspace_tree(cfg) if c.command.startswith("cat > ")]
    assert len(written) == len(planners.generated_files(cfg))


def test_refresh_is_empty_when_everything_is_current():
    cfg = _cfg(versions=["18.0"])
    current = _generated(cfg)
    assert planners.plan_refresh_files(cfg, None, current.get) == []


def test_refresh_backs_up_and_rewrites_only_what_changed():
    cfg = _cfg(versions=["18.0"])
    current = _generated(cfg)
    launch = cfg.vscode_dir / "launch.json"
    current[launch] = '{"configurations": []}\n'  # an older generator's file
    cmds = [c.command for c in planners.plan_refresh_files(cfg, None, current.get)]
    assert cmds[0] == f"cp -p {launch} {launch}.bak"
    assert cmds[1].startswith(f"cat > {launch}.odwg-tmp <<")
    assert cmds[1].rstrip().endswith(f"mv -f {launch}.odwg-tmp {launch}")  # atomic
    assert len(cmds) == 2  # nothing else is touched


def test_refresh_creates_a_missing_file_without_a_backup():
    cfg = _cfg(versions=["18.0"])
    current = _generated(cfg)
    del current[cfg.odools_file]
    cmds = [c.command for c in planners.plan_refresh_files(cfg, None, current.get)]
    assert cmds[0] == f"mkdir -p {cfg.odools_file.parent}"
    assert not any(c.startswith("cp -p") for c in cmds)


def test_refresh_never_touches_addons_venvs_or_clones():
    cfg = _cfg(versions=["18.0"], oca_repos=["web"])
    cmds = planners.plan_refresh_files(cfg, None, lambda _path: None)
    # Only these verbs run; file contents (which mention git, pip, rm) are data.
    for c in cmds:
        assert c.command.split()[0] in {"mkdir", "cp", "cat", "chmod"}


def test_refresh_ignores_a_trailing_blank_line_from_older_writes():
    cfg = _cfg(versions=["18.0"])
    current = {path: text + "\n" for path, text in _generated(cfg).items()}
    assert planners.plan_refresh_files(cfg, None, current.get) == []


def test_refresh_backups_are_stamped_so_none_is_overwritten():
    cfg = _cfg(versions=["18.0"])
    current = _generated(cfg)
    launch = cfg.vscode_dir / "launch.json"
    current[launch] = "{}\n"
    cmds = [c.command for c in planners.plan_refresh_files(cfg, None, current.get, "20260919-221500")]
    assert cmds[0] == f"cp -p {launch} {launch}.bak-20260919-221500"


def test_staging_commit_no_longer_hides_git_failures():
    from pathlib import Path

    from odoo_dwg.models import MigrationEnv

    cmds = planners.plan_stage_module(MigrationEnv(source="16.0", target="17.0"), "m", Path("/src"))
    worktree = [c.command for c in cmds if " init -q && " in c.command]
    assert worktree, "the stage still prepares a git worktree"
    for command in worktree:
        # A failure must surface, never be swallowed…
        assert "|| true" not in command
        # …and the operator's own git config must not decide whether this
        # throwaway commit works: a global `commit.gpgsign = true` exits 128.
        for flag in ("--allow-empty", "--no-gpg-sign", "--no-verify",
                     "-c core.hooksPath=/dev/null"):
            assert flag in command, flag


def test_the_tree_plan_writes_the_profile_before_anything_else():
    """A workspace without `workspace.json` is one create refuses to touch and
    manage refuses to load — a name the operator can only free with `rm -rf`.

    Asserted on the plan's first written path, not on the string appearing
    somewhere: the README draws a directory tree that names the file, so a
    substring check passed with the profile removed from the plan entirely.
    """
    cfg = WorkspaceConfig(name="acme", versions=["18.0"])
    cfg.normalize_defaults()
    written = [c.command for c in planners.plan_workspace_tree(cfg) if c.command.startswith("cat > ")]
    assert str(cfg.profile_file) in written[0]


def test_a_clone_reaches_its_final_path_only_when_it_finished():
    cfg = WorkspaceConfig(name="acme", versions=["18.0"])
    cfg.normalize_defaults()
    dest = str(cfg.odoo_clone_dir("18.0"))
    command = planners.plan_repo_cache(cfg)[0].command
    # git clones into a sibling; only a rename puts it where a later run looks.
    assert "git clone" in command and f"{dest}.partial" in command
    assert command.endswith(f"mv -T {dest}.partial {dest}")
    assert f" {dest} " not in command.split("mv -T")[0]


def test_a_generated_script_that_lost_its_execute_bit_is_repaired():
    """Refresh compares content, so a `chmod -R` or an archive restored without
    `-p` left a script unable to run and the workspace reported up to date."""
    cfg = WorkspaceConfig(name="acme", versions=["18.0"])
    cfg.normalize_defaults()
    files = {path: content for path, content, _mode in planners.generated_files(cfg, None)}
    modes = {path: int(mode, 8) for path, _content, mode in planners.generated_files(cfg, None)}
    read = files.get

    assert planners.plan_refresh_files(cfg, None, read, "s", mode_of=modes.get) == []

    script = cfg.scripts_dir / "run-odoo18.sh"
    lost = {**modes, script: 0o644}
    commands = planners.plan_refresh_files(cfg, None, read, "s", mode_of=lost.get)
    assert [c.command for c in commands] == [f"chmod u+x {script}"]

    # But a config the operator narrowed stays narrowed: it carries admin_passwd.
    narrowed = {**modes, cfg.config_dir / "odoo18.conf": 0o600}
    assert planners.plan_refresh_files(cfg, None, read, "s", mode_of=narrowed.get) == []
