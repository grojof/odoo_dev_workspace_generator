#!/usr/bin/env python3
"""Execute the generated ``run_migration.sh`` against stub binaries.

The unit suite asserts the driver's *text* (it may not shell out), which is how a
checkpoint that reported success after a failed ``pg_dump`` survived two hardening
rounds. This tool runs the real script instead: it renders a 16.0 → 18.0
environment into a throwaway directory, puts stub ``psql``/``pg_dump``/
``pg_restore``/``dropdb``/``createdb``/``uv`` and per-step interpreters on PATH,
and checks what the driver actually does.

    python tools/verify_migration_driver.py

Host-only (needs bash), no network, no PostgreSQL, nothing outside its temp
directory. Exits non-zero on the first case that does not behave as documented.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odoo_dwg import declarations, sourcetaxes, templates  # noqa: E402
from odoo_dwg.models import (  # noqa: E402
    MigrationEnv,
    ModuleDecision,
    decisions_to_json,
)

SOURCE, TARGET = "16.0", "18.0"
# A chain that crosses the <= 13 layout, so the legacy step command and its own
# preconditions are executed too, not only the upgrade-path ones.
LEGACY_SOURCE, LEGACY_TARGET = "12.0", "14.0"
# The first target whose steps show a 12.0 source's grouped invoice items as lines.
GROUPED_TARGET = "16.0"


def _stub(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _build(
    root: Path,
    *,
    failing_pg_dump: bool = False,
    failing_step: str | None = None,
    source: str = SOURCE,
    target: str = TARGET,
    absorbed: tuple[str, str] | None = None,
    kept_taxes: bool = False,
    statement_fix: bool = True,
) -> tuple[Path, MigrationEnv]:
    """Render the driver and the stub host it runs against."""
    MigrationEnv.base_dir = str(root / "envs")
    env = MigrationEnv(source=source, target=target)
    script = root / "run_migration.sh"
    script.write_text(templates.render_run_migration_sh(env), encoding="utf-8")

    stubs = root / "bin"
    # One installed module authored by Odoo: coverage warns, never blocks.
    listing = 'printf "base\\tOdoo S.A.\\n"'
    if absorbed:
        # One module of somebody else's, which the first step absorbs into
        # another. Odoo's own modules are only ever warned about.
        #
        # The database *changes* as the chain runs: once the first step has
        # migrated, the module answers to its successor's name. A stub that
        # answered the same thing at every step could not represent that, and
        # made the per-step coverage check look wrong when it was right.
        listing += (
            f'; if [ -e "$STATE/{env.chain()[0]}" ]; '
            f'then printf "{absorbed[1]}\\tACME\\n"; '
            f'else printf "{absorbed[0]}\\tACME\\n"; fi'
        )
    # Whether the source checkpoint holds the source's journal-item taxes the 13.0 step reads.
    kept = "t" if kept_taxes else "f"
    _stub(stubs / "psql",
          f'if [[ "$*" == *{sourcetaxes.KEPT_TABLE}* || "$*" == *{declarations.KEPT_LINKS}* ]]; '
          f'then echo {kept}; '
          f'elif [[ "$*" == *base* && "$*" == *latest_version* ]]; then echo {source}.1.0; '
          # The statement lines stored as reconciled after the 14.0 step: none, unless asked.
          f'elif [[ "$*" == *suspense_account_id* ]]; then echo "${{ODWG_STALE:-0}}"; '
          # Whether a repair's table is there: every module is installed, unless asked.
          f'elif [[ "$*" == *to_regclass* ]]; then echo "${{ODWG_TABLES:-t}}"; '
          f'elif [[ "$*" == *"FROM l10n_es_edi"* ]]; then echo "${{ODWG_CERTIFICATES:-0}}"; '
          # The modules a step left half-upgraded: none, unless asked.
          f'elif [[ "$*" == *"= \'to upgrade\'"* ]]; then cat {root}/pending 2>/dev/null || true; '
          f'else {listing}; fi')
    for name in ("pg_restore", "dropdb", "createdb", "uv"):
        _stub(stubs / name, "exit 0")
    _stub(stubs / "pg_dump", "exit 1" if failing_pg_dump else 'echo "dump of $*"')
    # The step's library check runs the same interpreter with a script on stdin
    # (`python - …`): answered as satisfied, so it is not taken for the step.
    library_check = 'if [ "${1:-}" = "-" ]; then cat >/dev/null; exit 0; fi\n'
    for version in env.chain():
        # A step's interpreter, and one that fails after writing to its log.
        if version == failing_step:
            _stub(
                env.venv_dir(version) / "bin" / "python",
                library_check + f'echo "traceback" >> {env.logs_dir}/{version}.log; exit 1',
            )
        else:
            # Each step records that it ran, so the psql stub can answer as a
            # database that the chain has changed.
            _stub(env.venv_dir(version) / "bin" / "python",
                  library_check + f'mkdir -p "$STATE" && touch "$STATE/{version}"; exit 0')
        odoo_bin = Path(env.odoo_bin(version))
        odoo_bin.parent.mkdir(parents=True, exist_ok=True)
        odoo_bin.write_text("", encoding="utf-8")
        # The step's own OpenUpgrade code, which the driver requires on disk.
        for directory in _openupgrade_dirs(env, version):
            directory.mkdir(parents=True, exist_ok=True)
        if version == templates.STATEMENT_LINES_REPAIR_STEP:
            # The account migration, with or without OCA/OpenUpgrade#6005's flush.
            account = Path(env.upgrade_scripts_dir(version)) / templates.STATEMENT_LINES_FIX_FILE
            account.parent.mkdir(parents=True, exist_ok=True)
            account.write_text(templates.STATEMENT_LINES_FIX_MARKER if statement_fix else "",
                               encoding="utf-8")
    for directory in (env.conf_dir, env.logs_dir, env.checkpoints_dir):
        Path(directory).mkdir(parents=True, exist_ok=True)
    if absorbed:
        old_name, new_name = absorbed
        first, rest = env.chain()[0], env.chain()[1:]
        # The first step declares the merge; no later step mentions the old name,
        # because by then it does not exist to mention.
        for version in env.chain():
            apriori = Path(env.apriori_file(version))
            apriori.parent.mkdir(parents=True, exist_ok=True)
            merged = f'{{"{old_name}": "{new_name}"}}' if version == first else "{}"
            apriori.write_text(
                f"renamed_modules = {{}}\nmerged_modules = {merged}\n", encoding="utf-8"
            )
        # The successor is on disk for every step; the original for none.
        for version in [first, *rest]:
            (Path(env.addons_custom_dir(version)) / new_name).mkdir(parents=True, exist_ok=True)
    (root / "source.dump").write_text("source", encoding="utf-8")
    return script, env


def _openupgrade_dirs(env: MigrationEnv, version: str) -> list[Path]:
    """What the step needs on disk, per OpenUpgrade layout."""
    checkout = Path(env.openupgrade_clone_dir(version))
    if env.uses_legacy_layout(version):
        return [checkout / "addons"]
    return [Path(env.upgrade_scripts_dir(version)), checkout / "openupgrade_framework"]


def _run(root: Path, script: Path, dump: str = "source.dump") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), dump],
        cwd=root,
        capture_output=True,
        text=True,
        env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
             # Where a step records that it ran, so the psql stub can answer as
             # a database the chain has changed.
             "STATE": str(root / "steps-run")},
    )


def _checkpoints(env: MigrationEnv) -> list[str]:
    return sorted(p.name for p in Path(env.checkpoints_dir).iterdir())


def main() -> int:
    failures: list[str] = []

    def check(label: str, condition: bool, detail: str = "") -> None:
        print(f"{'ok  ' if condition else 'FAIL'}  {label}")
        if not condition:
            failures.append(f"{label}: {detail}")

    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)

        first = _run(root, script)
        check("a fresh run migrates the whole chain", first.returncode == 0, first.stderr)
        check("every step is checkpointed",
              _checkpoints(env) == ["00_source.dump", "17.0.dump", "18.0.dump", "source.sha256"],
              str(_checkpoints(env)))

        if not (Path(env.checkpoints_dir) / f"{TARGET}.dump").exists():
            print("\nFAILED: the first run left no checkpoints — the cases below need them.")
            return 1

        # The cutover on other code than the rehearsal: the clones are shared, and somebody refreshed one.
        fork = Path(env.openupgrade_clone_dir(TARGET))
        for command in ("init -q", "-c user.name=t -c user.email=t@example.com commit -q --allow-empty -m one"):
            subprocess.run(["git", "-C", fork, *command.split()], check=True)
        shutil.rmtree(env.checkpoints_dir)
        again = _run(root, script)
        check("a step on other code than its last run says which repository, then and now",
              again.returncode == 0 and "[warn] 18.0: this is not the code" in again.stderr
              and again.stderr.count(str(fork)) == 2 and "[warn] 17.0" not in again.stderr, again.stderr)
        shutil.rmtree(env.checkpoints_dir)
        same = _run(root, script)
        check("and on the same code it says nothing", same.returncode == 0 and "not the code" not in same.stderr,
              same.stderr)

        # Two at once.
        steps_log = Path(env.logs_dir) / "steps.tsv"
        before = steps_log.read_text()
        with subprocess.Popen(["bash", "-c", 'exec 9< "$0"; flock 9; exec sleep 30', env.logs_dir]) as other:
            time.sleep(0.3)
            second = _run(root, script)
            other.kill()
        check("a second run of the environment is refused, and leaves no trace", second.returncode == 1
              and "another run of this environment" in second.stderr and steps_log.read_text() == before, second.stderr)

        # A disk without room for the checkpoints.
        _stub(root / "bin" / "df", "printf 'Filesystem 1M-blocks Used Available\\nx 9 9 0\\n'")
        with (root / "source.dump").open("ab") as dump:
            dump.truncate(1 << 20)
        shutil.rmtree(env.checkpoints_dir)
        tight = _run(root, script)
        check("too little space is said before the first step, with both figures",
              "may take 4 MB" in tight.stderr and "has 0 MB free" in tight.stderr, tight.stderr)
        (root / "bin" / "df").unlink()

        # Resume: the last step's checkpoint is gone, the ones before it are not.
        (Path(env.checkpoints_dir) / f"{TARGET}.dump").unlink()
        resumed = _run(root, script)
        check("a re-run resumes from the last checkpoint",
              "[init] restoring checkpoint 17.0" in resumed.stdout
              and "[skip] 17.0 already migrated" in resumed.stdout
              and "[step] upgrading to 18.0" in resumed.stdout,
              resumed.stdout)

        # Gap: an intermediate checkpoint is missing while a later one exists.
        (Path(env.checkpoints_dir) / "17.0.dump").unlink()
        gapped = _run(root, script)
        check("a gap is re-run instead of skipped",
              "[init] restoring checkpoint 00_source" in gapped.stdout
              and "[step] upgrading to 17.0" in gapped.stdout
              and "[step] upgrading to 18.0" in gapped.stdout,
              gapped.stdout)

        # A different source dump must not resume onto these checkpoints.
        (root / "other.dump").write_text("other", encoding="utf-8")
        other = _run(root, script, "other.dump")
        check("checkpoints from another dump are refused",
              other.returncode != 0 and "another source dump" in other.stderr,
              other.stderr)

        # A checkpoint directory with no recorded dump is not one from another
        # dump, and saying so told the operator to delete a chain that may be
        # seven completed steps of a customer's database.
        (env.checkpoints_dir / "source.sha256").unlink()
        legacy = _run(root, script)
        check("checkpoints with no recorded dump are not called another dump's",
              legacy.returncode != 0
              and "do not record which dump they came from" in legacy.stderr
              and "another source dump" not in legacy.stderr,
              legacy.stderr)
        check("and the operator is told how to adopt them",
              "sha256sum" in legacy.stderr and "source.sha256" in legacy.stderr,
              legacy.stderr)
        # Following that instruction must actually resume the chain.
        digest = hashlib.sha256((root / "source.dump").read_bytes()).hexdigest()
        (env.checkpoints_dir / "source.sha256").write_text(digest, encoding="utf-8")
        adopted = _run(root, script)
        check("adopting them resumes instead of restoring from scratch",
              adopted.returncode == 0 and "[init] restoring source dump" not in adopted.stdout,
              adopted.stdout + adopted.stderr)

    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, failing_pg_dump=True)
        failed = _run(root, script)
        check("a checkpoint that cannot be written stops the run",
              failed.returncode != 0 and "[fail] checkpoint 00_source" in failed.stderr,
              failed.stdout + failed.stderr)
        check("no step ran after the failed checkpoint",
              "[step] upgrading to" not in failed.stdout and "[done]" not in failed.stdout,
              failed.stdout)
        check("no half-written checkpoint is left behind",
              not any(name.endswith(".tmp") or name.endswith(".dump")
                      for name in _checkpoints(env)),
              str(_checkpoints(env)))

    # A step whose OpenUpgrade code is not on disk must not be checkpointed:
    # Odoo finds no scripts and says nothing, so the driver has to look itself.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        shutil.rmtree(_openupgrade_dirs(env, TARGET)[0])
        missing = _run(root, script)
        check(
            "a missing OpenUpgrade checkout stops the step",
            missing.returncode != 0 and f"[fail] {TARGET}" in missing.stderr,
            missing.stdout + missing.stderr,
        )
        check(
            f"the chain does not claim to be complete without {TARGET}",
            "[done]" not in missing.stdout
            and not (Path(env.checkpoints_dir) / f"{TARGET}.dump").exists(),
            missing.stdout,
        )

    # The legacy (<= 13) layout: its own step command, and its own precondition.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, source=LEGACY_SOURCE, target=LEGACY_TARGET)
        legacy = _run(root, script)
        check(
            f"a {LEGACY_SOURCE} to {LEGACY_TARGET} chain migrates through the legacy layout",
            legacy.returncode == 0 and "[done]" in legacy.stdout,
            legacy.stdout + legacy.stderr,
        )
        steps = Path(env.steps_file).read_text(encoding="utf-8")
        check(
            "the 14.0 step checks the statement lines' flag and carries the SII file, before its"
            " checkpoint",
            "\t14.0\tcheck\tstatement-lines-is-reconciled" in steps
            and "\t14.0\trepair\tsii-certificate-file" in steps
            and steps.index("\t14.0\trepair") < steps.index("\t14.0\tok"),
            steps,
        )
        check(
            f"a {LEGACY_SOURCE} to {LEGACY_TARGET} chain does not repair grouped invoice items",
            "grouped-invoice-items" not in steps,
            steps,
        )
        check(
            "the source restore keeps the journal items' taxes, and a 13.0 step without them "
            "skips taking back and records it",
            "\t-\tkeep\tsource-move-line-taxes" in steps
            and "\t13.0\trepair\tmove-line-taxes-skipped" in steps
            and steps.index("\t13.0\trepair\tmove-line-taxes") < steps.index("\t13.0\tok"),
            steps,
        )
    # A chain from 12.0 that reaches 16.0: its target step repairs grouped invoice items.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, source=LEGACY_SOURCE, target=GROUPED_TARGET, kept_taxes=True)
        grouped = _run(root, script)
        steps = Path(env.steps_file).read_text(encoding="utf-8")
        check(
            f"a {LEGACY_SOURCE} to {GROUPED_TARGET} chain gives grouped invoice items back to "
            "their lines in its target step, before its checkpoint",
            grouped.returncode == 0
            and f"\t{GROUPED_TARGET}\trepair\tgrouped-invoice-items" in steps
            and steps.index(f"\t{GROUPED_TARGET}\trepair") < steps.index(f"\t{GROUPED_TARGET}\tok")
            and templates.grouped_items_left_file(env).exists()
            and "grouped-invoice-items" not in steps.split(f"\t{GROUPED_TARGET}\tstart")[0],
            grouped.stdout + grouped.stderr + steps,
        )
        check(
            "with the source's taxes and declarations kept, the 13.0 step takes the additions "
            "back and the target puts filed declarations back before the grouped items",
            "\t13.0\trepair\tmove-line-taxes\n" in steps
            and "move-line-taxes-skipped" not in steps
            and f"\t{GROUPED_TARGET}\trepair\tfiled-declarations\n" in steps
            and steps.index("\trepair\tfiled-declarations")
                < steps.index("\trepair\tgrouped-invoice-items")
            and templates.declarations_put_back_file(env).exists()
            and steps.index("\t13.0\trepair\tmove-line-taxes") < steps.index("\t13.0\tok")
            and templates.taxes_taken_back_file(env).exists(),
            steps,
        )
    # Fresh state, or the completed checkpoints above would skip the step.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, source=LEGACY_SOURCE, target=LEGACY_TARGET)
        first_step = env.chain()[0]
        shutil.rmtree(_openupgrade_dirs(env, first_step)[0])
        legacy_missing = _run(root, script)
        # Either signal is correct — coverage sees the empty sources first, the
        # step's own precondition would catch it otherwise. What matters is that
        # the run stops and names the step, instead of migrating nothing.
        stopped = legacy_missing.stdout + legacy_missing.stderr
        check(
            "a missing OpenUpgrade fork stops the legacy step",
            legacy_missing.returncode != 0
            and first_step in stopped
            and "[done]" not in legacy_missing.stdout,
            stopped,
        )

    # A module the chain absorbs mid-way must not be reported as missing at every
    # step after the one that absorbed it. A real 12 -> 14 demo run stopped here:
    # `account_coa_menu` merges into `account_menu` at 13.0, and 14.0's apriori
    # says nothing about the old name, so preflight asked the operator to supply
    # code that should not exist.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_old_module", "acme_new_module"))
        absorbed_run = _run(root, script)
        check(
            "a module absorbed at the first step does not block the later ones",
            absorbed_run.returncode == 0 and "[done]" in absorbed_run.stdout,
            absorbed_run.stdout + absorbed_run.stderr,
        )
        check(
            "and it is never named as missing",
            "acme_old_module missing" not in absorbed_run.stderr,
            absorbed_run.stderr,
        )

    # A module nobody accounts for must still block, or the carry-forward would
    # have made everything resolve.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_orphan", "acme_absent"))
        for version in env.chain():
            shutil.rmtree(Path(env.addons_custom_dir(version)) / "acme_absent")
        orphan = _run(root, script)
        check(
            "a module whose successor is nowhere still blocks",
            orphan.returncode != 0 and "acme_orphan missing" in orphan.stderr,
            orphan.stdout + orphan.stderr,
        )

    # A module nobody accounts for blocks — unless the operator recorded what
    # they decided about it. Without this the record was read only by the
    # preflight menu action, so a decision was accepted there and refused here,
    # which left it inert exactly where it mattered. Found on a real 12 -> 19 run
    # stopped by an OCA module never ported to 16.0.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_orphan", "acme_absent"))
        for version in env.chain():
            shutil.rmtree(Path(env.addons_custom_dir(version)) / "acme_absent")
        # Written the way the tool itself writes it — a wrapper object, not a
        # bare list. A fixture using the other shape passed against a driver
        # that could not read the real file at all.
        Path(env.decisions_file).write_text(
            decisions_to_json([ModuleDecision(
                module="acme_orphan", source=SOURCE, target=TARGET,
                decision="dropped", reason="OCA never ported it",
            )]),
            encoding="utf-8",
        )
        ours = Path(env.decisions_file).read_text(encoding="utf-8")
        Path(env.decisions_file).write_text(ours.replace(f'"{TARGET}"', '"19.0"'), encoding="utf-8")
        other = _run(root, script)
        check("a decision for another pair of versions does not count",
              other.returncode != 0 and "acme_orphan" in other.stderr and "as you recorded" not in other.stderr,
              other.stderr)
        Path(env.decisions_file).write_text(ours, encoding="utf-8")
        decided = _run(root, script)
        check(
            "a recorded decision lets the run past a module nobody supplies",
            decided.returncode == 0 and "[done]" in decided.stdout,
            decided.stdout + decided.stderr,
        )
        check(
            "and the decision is named, not applied silently",
            "acme_orphan: dropped" in decided.stderr
            and "OCA never ported it" in decided.stderr,
            decided.stderr,
        )

    # A module the chain installs *along the way*. The preflight reads the
    # source database once, so it cannot see one: `partner_firstname_portal`
    # appeared in an OCA repository at 18.0, was auto-installed there, and had
    # vanished from that repository by 19.0 — installed, with no code, and
    # nothing had asked. Each step re-reads the live database for exactly this.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        first, last = env.chain()[0], env.chain()[-1]
        # The stub database grows a module once the first step has run.
        _stub(
            Path(root) / "bin" / "psql",
            f'if [[ "$*" == *base* && "$*" == *latest_version* ]]; then echo {SOURCE}.1.0; '
            'elif [[ "$*" == *"= \'to upgrade\'"* ]]; then :; '
            'else printf "base\\tOdoo S.A.\\n"; '
            # `if`, not `&&`: a trailing test that fails becomes this stub's exit
            # status, and the host preflight reads that as "PostgreSQL not
            # reachable".
            f'if [ -e "$STATE/{first}" ]; then printf "acme_appeared\\tACME\\n"; fi; fi',
        )
        appeared = _run(root, script)
        check(
            "a module installed after the preflight, resolving nowhere, stops the run",
            appeared.returncode != 0 and "acme_appeared missing" in appeared.stderr,
            appeared.stdout + appeared.stderr,
        )
        check(
            "and it stops at the step that found it, keeping the work before it",
            f"[checkpoint] {first}" in appeared.stdout and "[done]" not in appeared.stdout
            and "since the preflight" in appeared.stderr,
            appeared.stdout + appeared.stderr,
        )
        # Supplying it is enough; nothing else changes.
        for version in env.chain():
            (Path(env.addons_custom_dir(version)) / "acme_appeared").mkdir(
                parents=True, exist_ok=True)
        supplied = _run(root, script)
        check(
            "and supplying it lets the chain finish",
            supplied.returncode == 0 and "[done]" in supplied.stdout,
            supplied.stdout + supplied.stderr,
        )
        assert last  # the chain reached its end

    # A module whose directory is there, marked `installable: False` as OCA leaves one nobody
    # has ported: Odoo skips it with a warning and ends the step well, its scripts never run.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_unported", "acme_unported"))
        first, last = env.chain()[0], env.chain()[-1]
        for version, installable in ((first, True), (last, False)):
            module = Path(env.addons_custom_dir(version)) / "acme_unported"
            module.mkdir(parents=True, exist_ok=True)
            (module / "__manifest__.py").write_text(
                f"{{'name': 'x', 'installable': {installable}}}", encoding="utf-8")
        unported = _run(root, script)
        check(
            "a module marked not installable stops the run before any step, saying why",
            unported.returncode != 0 and f"acme_unported missing for {last}" in unported.stderr
            and "marked installable: False" in unported.stderr
            and "[step] upgrading to" not in unported.stdout,
            unported.stdout + unported.stderr,
        )
        env.decisions_file.write_text(decisions_to_json([ModuleDecision(
            "acme_unported", SOURCE, TARGET, "dropped", "nobody ported it")]), encoding="utf-8")
        (root / "pending").write_text("acme_unported\nacme_gone\n", encoding="utf-8")
        for version in env.chain():
            (Path(env.addons_custom_dir(version)) / "acme_unported" / "__manifest__.py").write_text(
                "{'name': 'x', 'installable': False}", encoding="utf-8")
        decided = _run(root, script)
        check(
            "once decided it does not, and a step that leaves it pending goes on",
            decided.returncode == 0 and "[done]" in decided.stdout, decided.stdout + decided.stderr,
        )

    # Odoo ends a step well and leaves "to upgrade" a module it could load.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        first = env.chain()[0]
        for name in ("acme_skipped", "acme_other"):
            (Path(env.addons_custom_dir(first)) / name).mkdir(parents=True, exist_ok=True)
        (root / "pending").write_text("acme_gone\nacme_other\nacme_skipped\n", encoding="utf-8")
        skipped = _run(root, script)
        check(
            "a step that leaves modules it could load to upgrade fails, naming them",
            skipped.returncode != 0 and "without upgrading acme_other acme_skipped" in skipped.stderr
            and f"[checkpoint] {first}" not in skipped.stdout,
            skipped.stdout + skipped.stderr,
        )

    # A module that resolves but whose manifest names something that does not.
    # Odoo refuses to upgrade it at load time, so coverage saying "everything
    # resolves" was not the same as the step running: a real 12 -> 19 chain
    # failed at step 16 on `account_statement_import_base` needing
    # `account_statement_base`, which lives in another OCA repository.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_needy", "acme_needy"))
        for version in env.chain():
            module = Path(env.addons_custom_dir(version)) / "acme_needy"
            module.mkdir(parents=True, exist_ok=True)
            (module / "__manifest__.py").write_text(
                "{'name': 'needy', 'depends': ['base', 'never_cloned']}", encoding="utf-8"
            )
            # `base` is present, as it is in any real environment — the Odoo
            # clone provides it. Only the second dependency is missing, so the
            # message names what is actually absent.
            (Path(env.addons_custom_dir(version)) / "base").mkdir(exist_ok=True)
        needy = _run(root, script)
        check(
            "a module whose dependency resolves nowhere stops the run",
            needy.returncode != 0 and "acme_needy needs never_cloned" in needy.stderr,
            needy.stdout + needy.stderr,
        )
        check(
            "and it is stopped before any step runs",
            "[step] upgrading to" not in needy.stdout,
            needy.stdout,
        )
        # Supplying it is enough.
        for version in env.chain():
            (Path(env.addons_custom_dir(version)) / "never_cloned").mkdir(exist_ok=True)
        supplied = _run(root, script)
        check(
            "and supplying the dependency lets the run through",
            supplied.returncode == 0 and "[done]" in supplied.stdout,
            supplied.stdout + supplied.stderr,
        )

    # A decisions file that cannot be read must not let everything through.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, absorbed=("acme_orphan", "acme_absent"))
        for version in env.chain():
            shutil.rmtree(Path(env.addons_custom_dir(version)) / "acme_absent")
        Path(env.decisions_file).write_text("{not json", encoding="utf-8")
        broken = _run(root, script)
        check(
            "an unreadable decisions file decides nothing",
            broken.returncode != 0 and "acme_orphan missing" in broken.stderr,
            broken.stdout + broken.stderr,
        )

    # A failing step must name itself and its log, not die silently on set -e.
    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, failing_step=TARGET)
        failed_step = _run(root, script)
        check(
            "a failing step names itself and its log",
            failed_step.returncode != 0
            and f"step {TARGET} failed" in failed_step.stderr
            and f"{TARGET}.log" in failed_step.stderr,
            failed_step.stdout + failed_step.stderr,
        )

        # The step log the cumulative report and the live view both read. One
        # line per event, appended and never rewritten, so a run killed
        # mid-step still leaves a readable record.
        events = [
            line.split("\t")
            for line in (Path(env.logs_dir) / "steps.tsv").read_text(encoding="utf-8").splitlines()
        ]
        last = events[-1] if events else ["", "", "", "", ""]
        check(
            "a failing step is recorded with the code it failed with",
            [last[2], last[3], last[4]] == [TARGET, "fail", "1"],
            str(events[-3:]),
        )
        check(
            "its start was recorded before it ran",
            [TARGET, "start"] in [[event[2], event[3]] for event in events],
            str(events),
        )
        check(
            "and a run that failed writes no run-ok",
            not any(event[3] == "run-ok" for event in events),
            str(events),
        )
        check(
            "every line carries a timestamp journalctl can take",
            all(
                re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", event[0])
                for event in events
            ),
            str([event[0] for event in events]),
        )

    # Whatever stops the run is recorded, not only Odoo's own failure: without it the step
    # read as running for ever.
    def last_event(env: MigrationEnv) -> list[str]:
        lines = (Path(env.logs_dir) / "steps.tsv").read_text(encoding="utf-8").splitlines()
        return lines[-1].split("\t")[2:]

    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        step = env.chain()[0]
        hook = Path(env.hooks_dir) / f"{step}-pre.sql"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("SELECT 1;\n", encoding="utf-8")
        psql = (root / "bin" / "psql").read_text(encoding="utf-8")
        _stub(root / "bin" / "psql", f'[[ "$*" != *{hook.name}* ]] || exit 3\n' + psql.split("\n", 1)[1])
        stopped = _run(root, script)
        check("a hook that fails is recorded as the step's failure, with its reason",
              stopped.returncode == 1 and last_event(env)[:2] == [step, "fail"]
              and "hook" in last_event(env)[2], str(last_event(env)))
        hook.unlink()
        resumed = _run(root, script)
        check("and the run that resumes it ends well", resumed.returncode == 0
              and last_event(env)[1] == "run-ok", str(last_event(env)) + resumed.stderr[-300:])

    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root, failing_pg_dump=True)
        _run(root, script)
        check("a checkpoint that fails before any step is recorded outside the steps",
              last_event(env) == ["-", "fail", "checkpoint 00_source could not be written"],
              str(last_event(env)))

    with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        _stub(root / "bin" / "createdb", "exit 4")
        cut = _run(root, script)
        check("a command that stops the script on its own is recorded with its code",
              cut.returncode == 4 and last_event(env) == ["-", "fail", "4"],
              f"{cut.returncode} {last_event(env)}")

    # Ctrl-C reaches the whole foreground group; closing the terminal, or `kill`, the same way.
    for number in (signal.SIGINT, signal.SIGTERM):
        with tempfile.TemporaryDirectory(prefix="odwg-driver-") as tmp:
            root = Path(tmp)
            script, env = _build(root)
            step = env.chain()[0]
            _stub(env.venv_dir(step) / "bin" / "python",
                  'if [ "${1:-}" = "-" ]; then cat >/dev/null; exit 0; fi\n'
                  f'touch {root}/running; exec sleep 30')
            driver = subprocess.Popen(
                ["bash", str(script), "source.dump"], cwd=root, start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root), "STATE": str(root / "ran")})
            for _ in range(200):
                if (root / "running").exists():
                    break
                time.sleep(0.05)
            os.killpg(driver.pid, number)
            code = driver.wait(timeout=20)
            check(f"a run stopped by {number.name} records its step as failed",
                  code != 0 and last_event(env) == [step, "fail", "interrupted"], f"{code} {last_event(env)}")

    # --- neutralisation: every database the driver leaves behind, and every start ---
    with tempfile.TemporaryDirectory(prefix="odwg-neutral-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        missing = _run(root, script)
        check("without neutralise.sql the driver says the database is NOT neutralised",
              missing.returncode == 0 and "is NOT neutralised" in missing.stderr,
              missing.stderr[-400:])

    with tempfile.TemporaryDirectory(prefix="odwg-neutral-driver-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        for name, text in ((templates.NEUTRALISE_FILE, templates.render_neutralise_sql()),
                           (templates.NEUTRAL_CHECK_FILE, templates.render_neutral_check_sql())):
            (env.root / name).write_text(text, encoding="utf-8")
        # Every -f the driver hands psql is logged, in order; the check can be made
        # to fail, as it does on a database something can still act from.
        log = root / "psql-files.log"
        _stub(root / "bin" / "psql",
              f'for a in "$@"; do case "$a" in *.sql) echo "$(basename "$a")" >> {log};; '
              'esac; done; '
              'if [[ "$*" == *neutralise_check.sql* && -n "${FAIL_CHECK:-}" ]]; then '
              'echo "can still act on the outside: crons (3)" >&2; exit 1; fi; '
              'if [[ "$*" == *base* && "$*" == *latest_version* ]]; then '
              f'echo {SOURCE}.1.0; else printf "base\\tOdoo S.A.\\n"; fi')
        run = _run(root, script)
        calls = log.read_text().split() if log.exists() else []
        expected = [templates.NEUTRALISE_FILE, templates.NEUTRAL_CHECK_FILE] * (1 + len(env.chain()))
        check("the driver neutralises and checks after the source and after every step",
              run.returncode == 0 and calls == expected, f"{calls}\n{run.stderr[-300:]}")
        events = [line.split("\t") for line in Path(env.steps_file).read_text().splitlines()]
        check("each neutralisation is in the step log, as no step of its own",
              [e[4] for e in events if e[3] == "neutralised"] == ["00_source", *env.chain()]
              and all(e[2] == "-" for e in events if e[3] == "neutralised"), str(events))
        generated = "\n".join([templates.render_run_migration_sh(env),
                                templates.render_neutralise_sql(),
                                templates.render_neutral_check_sql(),
                                templates.render_open_for_testing_sh(env)])
        check("nothing the environment runs can give production's settings back",
              "no neutralisation is recorded" not in generated
              and "jsonb_populate_record(NULL::%I" not in generated)

        for path in Path(env.checkpoints_dir).iterdir():
            path.unlink()
        log.unlink()
        refused = subprocess.run(
            ["bash", str(script), "source.dump"], cwd=root, capture_output=True, text=True,
            env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                 "STATE": str(root / "steps-run"), "FAIL_CHECK": "1"})
        check("a database that stays armed stops the run before its checkpoint",
              refused.returncode != 0 and "can still act on the outside" in refused.stderr
              and not (Path(env.checkpoints_dir) / "00_source.dump").exists(),
              refused.stderr[-300:])

        # The start script: re-neutralise, check, then Odoo with no cron thread.
        opener = root / "open_for_testing.sh"
        opener.write_text(templates.render_open_for_testing_sh(env), encoding="utf-8")
        started = root / "odoo-started.log"
        _stub(env.venv_dir(TARGET) / "bin" / "python", f'echo "$*" > {started}')
        Path(env.config_file(TARGET)).write_text("[options]\n", encoding="utf-8")

        def open_(*args: str, fail: bool = False) -> subprocess.CompletedProcess[str]:
            extra = {"FAIL_CHECK": "1"} if fail else {}
            return subprocess.run(["bash", str(opener), *args], cwd=root, capture_output=True,
                                  text=True, env={"PATH": f"{root / 'bin'}:/usr/bin:/bin",
                                                  "HOME": str(root), **extra})

        armed = open_(TARGET, "acme_copy", fail=True)
        check("open_for_testing refuses a database that can still act, and starts nothing",
              armed.returncode != 0 and "not starting" in armed.stderr and not started.exists(),
              armed.stderr[-300:])
        ok = open_(TARGET, "acme_copy")
        argv = started.read_text() if started.exists() else ""
        check("open_for_testing starts Odoo with no cron thread, on loopback, for that database",
              ok.returncode == 0 and "--max-cron-threads=0" in argv
              and "--http-interface=127.0.0.1" in argv and "-d acme_copy" in argv,
              f"{argv}\n{ok.stderr[-300:]}")
        check("without an intake it looks for the attachments where the steps do, in Odoo's own directory",
              "--data-dir" not in argv and "data_dir" not in templates.render_migration_conf(env, TARGET), argv)
        check("open_for_testing refuses a version outside the chain and a bad database name",
              open_("11.0", "acme_copy").returncode != 0
              and open_(TARGET, "x;rm -rf /").returncode != 0)

        # With an intake: the client's source, the reference refused, a copy's filestore.
        from odoo_dwg.intake import Core, IntakeRecord
        env.intake = IntakeRecord("ACME_original", "acme_reader", "client-src/acme", ("custom",),
                                  Core("ocb", "4" * 40))
        opener.write_text(templates.render_open_for_testing_sh(env), encoding="utf-8")
        source_bin = Path(env.source_odoo_bin)
        source_bin.parent.mkdir(parents=True, exist_ok=True)
        source_bin.write_text("", encoding="utf-8")
        _stub(env.venv_dir(SOURCE) / "bin" / "python", f'echo "$*" > {started}')
        Path(env.config_file(SOURCE)).write_text("[options]\n", encoding="utf-8")
        started.unlink(missing_ok=True)
        refused_ref = open_(SOURCE, "ACME_original")
        check("open_for_testing refuses the reference, which nothing modifies",
              refused_ref.returncode != 0 and "reference" in refused_ref.stderr
              and not started.exists(), refused_ref.stderr[-200:])
        store = env.data_dir / "filestore" / "ACME_original" / "ab"
        store.mkdir(parents=True)
        (store / "abcd").write_text("attachment\n", encoding="utf-8")
        opened = open_(SOURCE, "acme_copy")
        argv = started.read_text() if started.exists() else ""
        copy = env.data_dir / "filestore" / "acme_copy"
        check("the source starts from the client's pinned core, with the environment's data dir",
              opened.returncode == 0 and str(source_bin) in (opener.read_text())
              and f"--data-dir={env.data_dir}" in argv and "--max-cron-threads=0" in argv,
              f"{argv}\n{opened.stderr[-300:]}")
        same_inode = (copy / "ab" / "abcd").exists() and \
            (copy / "ab" / "abcd").stat().st_ino == (store / "abcd").stat().st_ino
        (copy / "ab" / "new-in-the-copy").write_text("x", encoding="utf-8")
        check("a copy gets the reference's filestore by hard links, and its new files stay its own",
              same_inode and not (store / "new-in-the-copy").exists())

        # The driver's own: the working database gets the same hard links at every restore, over
        # what an earlier run left: files a step added stay, and those the client has added since come.
        give = templates._render_driver_filestore(env)
        working = env.data_dir / "filestore" / "migration_12_to_18" / "ab" / "abcd"
        run = subprocess.run(
            ["bash", "-c", 'set -euo pipefail\ndie() { echo "[fail] $1" >&2; exit 1; }\n'
             f'DB=migration_12_to_18\n{give}give_filestore\n'
             f'echo own > {working}-of-a-step; echo later > {store}/later; give_filestore\n'],
            capture_output=True, text=True)
        check("the driver gives the working database the reference's files by hard links",
              run.returncode == 0 and working.exists()
              and working.stat().st_ino == (store / "abcd").stat().st_ino, run.stdout + run.stderr)
        check("and again at the next restore, with those added since and the steps' own kept",
              (working.parent / "later").exists() and Path(f"{working}-of-a-step").exists()
              and not Path(f"{store}/abcd-of-a-step").exists(), run.stdout + run.stderr)

    # --- the operator's SQL around a step ----------------------------------------
    # Before the step, and after it succeeds but before its checkpoint, so the
    # checkpoint holds what the post-step hook restored.
    with tempfile.TemporaryDirectory(prefix="odwg-hooks-") as tmp:
        hooked_root = Path(tmp)
        hooked, hooked_env = _build(hooked_root)
        step = hooked_env.chain()[0]
        Path(hooked_env.hooks_dir).mkdir(parents=True, exist_ok=True)
        for when in ("pre", "post"):
            (Path(hooked_env.hooks_dir) / f"{step}-{when}.sql").write_text("SELECT 1;\n")
        ran = _run(hooked_root, hooked)
        out = ran.stdout
        order = [out.find(f"[step] upgrading to {step}"), out.find(f"[hook] {step} pre"),
                 out.find(f"[hook] {step} post"), out.find(f"[checkpoint] {step}")]
        check("a step's hooks run before it, and after it before its checkpoint",
              ran.returncode == 0 and -1 not in order and order == sorted(order)
              and f"[hook] {hooked_env.chain()[1]}" not in out, out[-600:])
        psql = hooked_root / "bin" / "psql"
        psql.rename(psql.with_name("psql.real"))
        _stub(psql, f'if [[ "$*" == *hooks/* ]]; then exit 3; fi; exec {psql}.real "$@"')
        for dump in Path(hooked_env.checkpoints_dir).glob("*"):
            dump.unlink()
        broken = _run(hooked_root, hooked)
        check("a failing hook stops the run before the step, naming the file",
              broken.returncode != 0 and f"{step}: the pre-step hook" in broken.stderr
              and not (Path(hooked_env.checkpoints_dir) / f"{step}.dump").exists(),
              broken.stderr[-400:])

    # --- the client-modules stage, after the target step ---------------------------
    with tempfile.TemporaryDirectory(prefix="odwg-carry-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        state = root / "steps-run"
        calls = state / "calls"
        target_python = env.venv_dir(TARGET) / "bin" / "python"
        # The target's interpreter as the stage uses it: an Odoo shell reading a script on
        # stdin (the renames, the uninstalls), or odoo-bin updating and installing. Each call
        # is logged in order; ODWG_REFUSE makes the uninstall fail as the guard would.
        _stub(target_python, (
            'if [ "${1:-}" = "-" ]; then cat >/dev/null; exit 0; fi\n'
            f'mkdir -p "$STATE"\n'
            'if [[ " $* " == *" shell "* ]]; then body=$(cat)\n'
            '  if [[ "$body" == *update_module_names* ]]; then echo rename >> "$STATE/calls"; fi\n'
            '  if [[ "$body" == *button_immediate_uninstall* ]]; then\n'
            '    [ -n "${ODWG_REFUSE:-}" ] && exit 1; echo uninstall >> "$STATE/calls"; fi\n'
            '  exit 0; fi\n'
            'if [[ "$*" == *" -u "* || "$*" == *" -i "* ]]; then\n'
            '  [ -n "${ODWG_FAIL_UPDATE:-}" ] && exit 1\n'
            '  echo "update ${*#* -d }" | sed "s/--logfile=[^ ]*//" >> "$STATE/calls"; exit 0; fi\n'
            f'touch "$STATE/{TARGET}"; exit 0'))
        _stub(root / "bin" / "pg_restore", 'mkdir -p "$STATE"; echo "$*" >> "$STATE/restores"')
        psql = root / "bin" / "psql"
        psql.rename(psql.with_name("psql.real"))
        _stub(psql, 'if [[ "$*" == *"state IN"* ]]; then printf "old_a\\nold_b\\nold_c\\nold_d\\nbase\\n";'
                    f' exit 0; fi; exec {psql}.real "$@"')
        custom = Path(env.addons_custom_dir(TARGET))
        for name in ("acme_new", "acme_repl"):
            (custom / name / "migrations").mkdir(parents=True)
            (custom / name / "__manifest__.py").write_text("{'version': '18.0.1.0.0'}")

        def decide(entries: list[dict]) -> None:
            Path(env.decisions_file).write_text(json.dumps({"decisions": [
                {"source": SOURCE, "target": TARGET, **entry} for entry in entries]}))

        decide([{"module": "old_a", "decision": "renamed", "to": "acme_new"},
                {"module": "old_b", "decision": "renamed", "to": "acme_new"},
                {"module": "old_c", "decision": "replaced", "to": ["acme_repl"]},
                {"module": "old_d", "decision": "dropped"}])
        stage = f"{TARGET}-modules"
        ran = _run(root, script)
        logged = calls.read_text().splitlines() if calls.exists() else []
        check("the stage renames, then updates and installs in one run, then uninstalls",
              ran.returncode == 0 and [c.split(" ")[0] for c in logged]
              == ["rename", "update", "uninstall"]
              and "-u acme_new" in logged[1]
              and "-i acme_repl" in logged[1], ran.stdout[-800:] + ran.stderr[-800:])
        check("it merges the second module renamed to the same name, and says so",
              "[modules] old_b merged into acme_new" in ran.stderr, ran.stderr[-600:])
        check("it writes its own checkpoint and records itself like a step",
              (Path(env.checkpoints_dir) / f"{stage}.dump").exists()
              and f"\t{stage}\tok\t" in Path(env.steps_file).read_text(),
              ", ".join(_checkpoints(env)))
        again = _run(root, script)
        check("a completed stage is skipped on the next run",
              again.returncode == 0 and f"[skip] {stage} already carried" in again.stdout
              and len(calls.read_text().splitlines()) == 3, again.stdout[-400:])
        restores_before = (state / "restores").read_text().count(f"{TARGET}.dump")
        redo = subprocess.run(
            ["bash", str(script), "source.dump", "--redo-modules"], cwd=root, capture_output=True,
            text=True, env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                            "STATE": str(state)})
        check("--redo-modules restores the target checkpoint and runs only the stage again",
              redo.returncode == 0
              and (state / "restores").read_text().count(f"{TARGET}.dump") == restores_before + 1
              and calls.read_text().splitlines().count("rename") == 2
              and "[step] upgrading to" not in redo.stdout,
              redo.stdout[-600:] + redo.stderr[-600:])
        (Path(env.checkpoints_dir) / f"{stage}.dump").unlink()
        calls.unlink()
        env_refuse = {"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                      "STATE": str(state), "ODWG_REFUSE": "1"}
        refused = subprocess.run(["bash", str(script), "source.dump"], cwd=root,
                                 capture_output=True, text=True, env=env_refuse)
        check("a refused uninstall stops the stage before its checkpoint",
              refused.returncode != 0 and "the uninstalls failed or were refused" in refused.stderr
              and not (Path(env.checkpoints_dir) / f"{stage}.dump").exists(),
              refused.stderr[-400:])
        calls.unlink(missing_ok=True)

        def restores() -> int:
            return (state / "restores").read_text().count(f"{TARGET}.dump")

        before = restores()
        decide([{"module": "old_a", "decision": "renamed", "to": "not_on_disk"}])
        missing = _run(root, script)
        check("after a refused carry, the target is restored before the plan, which then stops"
              " before any change",
              missing.returncode != 0 and "stopped before changing the database" in missing.stderr
              and "not_on_disk resolves in none of the 18.0 sources" in missing.stderr
              and restores() == before + 1 and not calls.exists(), missing.stderr[-400:])
        decide([])
        nothing = _run(root, script)
        check("nothing to carry changes nothing and writes no checkpoint",
              nothing.returncode == 0 and "[modules] nothing to carry" in nothing.stdout
              and not (Path(env.checkpoints_dir) / f"{stage}.dump").exists()
              and restores() == before + 1 and not calls.exists(), nothing.stdout[-400:])
        # The case the review found: the renames committed, the update failed, then the
        # decisions were emptied. The next run must not call that database migrated.
        decide([{"module": "old_a", "decision": "renamed", "to": "acme_new"}])
        failed = subprocess.run(["bash", str(script), "source.dump"], cwd=root,
                                capture_output=True, text=True,
                                env={**env_refuse, "ODWG_REFUSE": "", "ODWG_FAIL_UPDATE": "1"})
        decide([])
        after = _run(root, script)
        check("a carry that failed half-way is undone by restoring the target, even with nothing"
              " left to carry",
              failed.returncode != 0 and f"\t{stage}\tfail\t" in Path(env.steps_file).read_text()
              and after.returncode == 0 and restores() == before + 2
              and "[modules] nothing to carry" in after.stdout,
              failed.stderr[-300:] + after.stdout[-300:])
        # The kept tables the stage needs are gone from a database whose run completed, also when
        # that run carried nothing.
        redone = subprocess.run(
            ["bash", str(script), "source.dump", "--redo-modules"], cwd=root, capture_output=True,
            text=True, env={**env_refuse, "ODWG_REFUSE": ""})
        check("--redo-modules restores the target checkpoint after a stage that carried nothing too",
              redone.returncode == 0 and restores() == before + 3, redone.stderr[-400:])
        # A module split while porting: the first module takes it, the others are installed.
        calls.unlink(missing_ok=True)
        decide([{"module": "old_a", "decision": "renamed", "to": ["acme_new", "acme_repl"]}])
        split = _run(root, script)
        logged = calls.read_text().splitlines() if calls.exists() else []
        check("a split renames to the first module and installs the others in the same run",
              split.returncode == 0 and [c.split(" ")[0] for c in logged]
              == ["rename", "update", "uninstall"]
              and "-u acme_new" in logged[1] and "-i acme_repl" in logged[1]
              and "old_a split: its other parts acme_repl are installed" in split.stderr,
              split.stderr[-500:])

    # --- OpenUpgrade 14.0 must hold the statement-lines fix, and its result is checked ------
    with tempfile.TemporaryDirectory(prefix="odwg-ou6005-") as tmp:
        root = Path(tmp)
        script, env = _build(root, source=LEGACY_SOURCE, target=LEGACY_TARGET, statement_fix=False)
        old = _run(root, script)
        check("a 14.0 checkout that predates OCA/OpenUpgrade#6005 stops before the step",
              old.returncode != 0 and "predates OCA/OpenUpgrade#6005" in old.stderr
              and "pull --ff-only" in old.stderr
              and "\t14.0\tstart" in Path(env.steps_file).read_text()
              and not (Path(env.checkpoints_dir) / "14.0.dump").exists()
              and not (root / "steps-run" / "14.0").exists(),
              old.stderr[-500:])
    with tempfile.TemporaryDirectory(prefix="odwg-ou6005-") as tmp:
        root = Path(tmp)
        script, env = _build(root, source=LEGACY_SOURCE, target=LEGACY_TARGET)
        stale = subprocess.run(
            ["bash", str(script), "source.dump"], cwd=root, capture_output=True, text=True,
            env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                 "STATE": str(root / "steps-run"), "ODWG_STALE": "3"})
        check("statement lines still stored as reconciled after 14.0 stop it before its checkpoint",
              stale.returncode != 0 and "3 statement line(s) stored as reconciled" in stale.stderr
              and not (Path(env.checkpoints_dir) / "14.0.dump").exists(),
              stale.stderr[-500:])

    # --- a database without Accounting or Inventory: their repairs have nothing to do ------
    for source, target, skipped in (
            (LEGACY_SOURCE, LEGACY_TARGET, ("statement-lines-is-reconciled", "group-tax-accounts")),
            (LEGACY_SOURCE, TARGET, ("payments", "stock-valuation", "facturae-centres"))):
        for tables in ("t", "f"):
            with tempfile.TemporaryDirectory(prefix="odwg-tables-") as tmp:
                root = Path(tmp)
                script, env = _build(root, source=source, target=target)
                ran = subprocess.run(
                    ["bash", str(script), "source.dump"], cwd=root, capture_output=True, text=True,
                    env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                         "STATE": str(root / "steps-run"), "ODWG_TABLES": tables,
                         "ODWG_CERTIFICATES": "2"})
                steps = Path(env.steps_file).read_text()
                check(f"{source} to {target}, {'with' if tables == 't' else 'without'} the tables: "
                      f"{', '.join(skipped)} {'run' if tables == 't' else 'are left out'}",
                      ran.returncode == 0
                      and all((f"\t{name}" in steps) == (tables == "t") for name in skipped),
                      ran.stderr[-500:])
                if target == TARGET:
                    check("the certificates OpenUpgrade does not carry are told"
                          if tables == "t" else "and nothing is said of certificates",
                          ("2 certificate(s) in l10n_es_edi_certificate" in ran.stderr)
                          == (tables == "t"), ran.stderr[-500:])
    with tempfile.TemporaryDirectory(prefix="odwg-facturae-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        upstream = Path(env.upgrade_scripts_dir(TARGET)) / "l10n_es_edi_facturae/18.0.1.0/pre-migration.py"
        upstream.parent.mkdir(parents=True, exist_ok=True)
        upstream.write_text("", encoding="utf-8")
        ran = _run(root, script)
        check("a checkout with its own Facturae script renames the centres itself",
              ran.returncode == 0 and "facturae-centres" not in Path(env.steps_file).read_text(),
              ran.stderr[-500:])

    # --- the modules retired before the chain, right after the source restore ----
    with tempfile.TemporaryDirectory(prefix="odwg-retire-") as tmp:
        root = Path(tmp)
        script, env = _build(root)
        state = root / "steps-run"
        # A database with one module to retire (old_x): its uninstall drops a table that
        # held three rows (old_log) and an empty column, and changes the registry. The
        # answers switch once the source's Odoo has run the uninstall.
        _stub(root / "bin" / "psql", "\n".join([
            'mkdir -p "$STATE"; q="$*"',
            'gone() { [ -e "$STATE/retired" ]; }',
            'case "$q" in',
            f'  *{sourcetaxes.KEPT_TABLE}*|*{declarations.KEPT_LINKS}*) echo f ;;',
            f'  *latest_version*) echo {SOURCE}.1.0 ;;',
            '  *ir_module_module_dependency*) printf "old_x\\tbase\\n${ODWG_DEPENDENT:+old_y\\told_x\\n}" ;;',
            '  *query_to_xml*) if gone; then printf "res_partner\\t10\\nir_ui_view\\t40\\n";'
            '    else printf "res_partner\\t10\\nold_log\\t3\\nir_ui_view\\t50\\n"; fi ;;',
            '  *attisdropped*) if gone; then printf "res_partner\\tid\\n";'
            '    else printf "res_partner\\tid\\nres_partner\\told_flag\\n"; fi ;;',
            "  *ir.model.fields*) printf 'res.partner\\told_flag\\n' ;;",
            "  *FILTER*) printf 'res_partner\\told_flag\\t0\\n' ;;",
            "  *\"'to remove'\"*|*\"'to upgrade')\"*)",
            '    if gone; then printf "base\\n${ODWG_DEPENDENT:+old_y\\n}";'
            '    else printf "base\\nold_x\\n${ODWG_DEPENDENT:+old_y\\n}"; fi ;;',
            '  *transient*|*related*|*ir_model_data*) ;;',
            '  *) printf "base\\tOdoo S.A.\\n" ;;',
            'esac']))
        source_python = env.venv_dir(SOURCE) / "bin" / "python"
        _stub(source_python, (
            'mkdir -p "$STATE"; body=$(cat)\n'
            'if [[ " $* " == *" shell "* && "$body" == *button_immediate_uninstall* ]]; then\n'
            '  echo "uninstall $ODWG_RETIRE" >> "$STATE/calls"; touch "$STATE/retired"; fi\n'
            'exit 0'))
        Path(env.source_odoo_bin).parent.mkdir(parents=True, exist_ok=True)
        Path(env.source_odoo_bin).write_text("", encoding="utf-8")
        calls = state / "calls"
        listing = templates.retired_listing(env)

        def decide(losses: list[dict]) -> None:
            Path(env.decisions_file).write_text(json.dumps({
                "decisions": [{"module": "old_x", "source": SOURCE, "target": TARGET,
                               "decision": "dropped", "when": "before-chain"}],
                "accepted_losses": [{"source": SOURCE, "target": TARGET, **loss}
                                    for loss in losses]}))

        def fresh() -> None:
            shutil.rmtree(state, ignore_errors=True)
            for dump in Path(env.checkpoints_dir).glob("*"):
                dump.unlink()

        decide([])
        lost = _run(root, script)
        check("a retirement that loses data no one accepted stops before the source checkpoint",
              lost.returncode != 0 and "DATA LOST, not accepted: old_log" in lost.stderr
              and "retiring modules before the chain" in lost.stderr
              and calls.read_text() == "uninstall old_x\n"
              and not (Path(env.checkpoints_dir) / "00_source.dump").exists()
              and "old_log\t\tdata lost\t3\t0" in listing.read_text(),
              lost.stdout[-500:] + lost.stderr[-500:])
        fresh()
        decide([{"name": "old_log", "reason": "a log of the retired feature"}])
        ran = _run(root, script)
        steps = Path(env.steps_file).read_text()
        check("an accepted loss is listed with its reason, and the chain goes on from there",
              ran.returncode == 0 and calls.read_text() == "uninstall old_x\n"
              and "old_log\t\taccepted\t3\t0\t0\ta log of the retired feature" in listing.read_text()
              and "res_partner\told_flag\tempty\t0\t0" in listing.read_text()
              and "\t00_source\tretired\told_x" in steps
              and ran.stdout.index("[step] retiring before the chain: old_x")
              < ran.stdout.index("[preflight] database checks passed")
              < ran.stdout.index("[checkpoint] 00_source"),
              ran.stdout[-800:] + ran.stderr[-500:])
        again = _run(root, script)
        check("a resumed run starts from the source checkpoint and retires nothing again",
              again.returncode == 0 and calls.read_text() == "uninstall old_x\n",
              again.stdout[-400:])
        fresh()
        dependent = subprocess.run(
            ["bash", str(script), "source.dump"], cwd=root, capture_output=True, text=True,
            env={"PATH": f"{root / 'bin'}:/usr/bin:/bin", "HOME": str(root),
                 "STATE": str(state), "ODWG_DEPENDENT": "1"})
        check("an installed module depending on a retired one, not retired itself, stops the run"
              " before any change",
              dependent.returncode != 0
              and "old_y depends on it and is installed" in dependent.stderr
              and "stopped before changing the database" in dependent.stderr
              and not calls.exists(), dependent.stderr[-500:])
        fresh()
        Path(env.decisions_file).write_text(json.dumps({"decisions": []}))
        none = _run(root, script)
        check("with nothing to retire the source is left as restored",
              none.returncode == 0 and "[retire] nothing to retire before the chain" in none.stdout
              and not calls.exists(), none.stdout[-400:])

    # --- the step's libraries, checked by its own interpreter --------------------
    with tempfile.TemporaryDirectory(prefix="odwg-pydeps-") as tmp:
        src = Path(tmp) / "addons"
        for module, deps in (("needs_missing", "['surely_not_installed_odwg']"),
                             ("needs_newer", "['pytest>=999']"),
                             ("satisfied", "['pytest', 'json']"),
                             ("renamed_new", "['surely_not_installed_odwg']")):
            (src / module).mkdir(parents=True)
            (src / module / "__manifest__.py").write_text(
                f"{{'name': 'x', 'external_dependencies': {{'python': {deps}}}}}")
        apriori = Path(tmp) / "apriori.py"
        apriori.write_text("renamed_modules = {'renamed_old': 'renamed_new'}\n")
        lenient = Path(tmp) / "odoo16_module.py"
        lenient.write_text("# no packaging fallback\n")
        script = (templates._render_python_deps_helper()
                  + f"\npython_deps_step 13.0 {sys.executable} {apriori} {lenient} {src}\n")
        run = subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True,
            env={**os.environ, "ODWG_MODULES_TSV": "needs_missing\tA\nneeds_newer\tB\n"
                 "satisfied\tC\nrenamed_old\tD\nnot_on_disk\tE\n"})
        lines = sorted(line for line in run.stderr.splitlines() if line.startswith("[python]"))
        check("a step's libraries are checked as Odoo checks them: missing, too old, renamed",
              run.returncode == 1 and lines == [
                  "[python] needs_missing needs surely_not_installed_odwg for 13.0: not installed",
                  f"[python] needs_newer needs pytest>=999 for 13.0: "
                  f"{importlib.metadata.version('pytest')} installed",
                  "[python] renamed_new needs surely_not_installed_odwg for 13.0: not installed",
              ], run.stderr)
        # Odoo 18 reads a versioned requirement with `packaging` and fails without
        # it; the first client's 18.0 step stopped on `paramiko<4.0.0` that way.
        strict = Path(tmp) / "odoo18_module.py"
        strict.write_text("msg = f'Package `packaging` is required to parse `{pydep}`'\n")
        bare = Path(tmp) / "python-without-site"
        bare.write_text(f'#!/bin/bash\nexec {sys.executable} -S "$@"\n')
        bare.chmod(0o755)
        (src / "versioned").mkdir()
        (src / "versioned" / "__manifest__.py").write_text(
            "{'name': 'x', 'external_dependencies': {'python': ['json<999', 'json']}}")
        script = (templates._render_python_deps_helper()
                  + f"\npython_deps_step 18.0 {bare} {apriori} {strict} {src}\n")
        run = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                             env={**os.environ, "ODWG_MODULES_TSV": "versioned\tA\n"})
        lines = [line for line in run.stderr.splitlines() if line.startswith("[python]")]
        check("an Odoo that needs packaging to read a versioned requirement is checked as it reads",
              run.returncode == 1 and lines == [
                  "[python] versioned needs json<999 for 18.0: packaging is not installed, "
                  "and this Odoo needs it to read it"], run.stderr)

    if failures:
        print("\n".join(["", "FAILED:"] + failures))
        return 1
    print("\nThe generated driver behaves as documented.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
