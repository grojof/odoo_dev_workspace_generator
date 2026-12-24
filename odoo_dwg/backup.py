"""Reading a database backup: what kind it is, its SQL, and its attached files.

A plan runs this file by itself (``python3 -I backup.py sql <file>``), so it imports only the standard
library and nothing of this package.

A backup is somebody else's data. Its SQL goes to a ``psql`` that refuses the backup's own commands (see
``planners.plan_restore_copy``), and only entries named as Odoo names its files are taken out of an archive.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
import sys
import tarfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO

#: How the database can come: ``pg_dump -Fc``; Odoo's own zip, from its database manager, Odoo Online or
#: Odoo.sh; and plain SQL, compressed or not.
CUSTOM, ZIP, GZIP, SQL = "custom", "zip", "gzip", "sql"

#: What ``pg_dump`` writes at the start and at the end of a plain dump. Without the end, it was cut.
SQL_START, SQL_END = b"PostgreSQL database dump", b"PostgreSQL database dump complete"

#: An attached file in any archive: ``filestore/ab/ab12…``, also under other directories, as in the backups of
#: Odoo.sh. ``checklist/`` is Odoo's list of files to delete, with empty files of the same names.
_FILE_RE = re.compile(r"(?:^|/)(checklist/)?([0-9a-f]{2}/[0-9a-f]{40})$")


@dataclass(frozen=True)
class Backup:
    kind: str = ""
    #: The series its manifest gives (``18.0``, ``saas~18.2``); empty when it has none.
    version: str = ""
    #: Whether the attached files come inside.
    files: bool = False
    #: Why it cannot be restored, for the operator; empty when it can.
    problem: str = ""


def _sql_members(archive: zipfile.ZipFile) -> list[str]:
    return [name for name in archive.namelist() if name.rsplit("/", 1)[-1] in ("dump.sql", "dump.sql.gz")]


def read_backup(path: Path) -> Backup:
    """What the file is, by its content: its name says nothing certain."""
    with path.open("rb") as file:
        head = file.read(4096)
    if head.startswith(b"PGDMP"):
        return Backup(CUSTOM)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            if len(_sql_members(archive)) != 1:
                return Backup(problem="The zip has no dump.sql, or has several: it is not a backup of one Odoo database.")
            try:
                manifest = json.loads(archive.read("manifest.json"))
                # ``version`` can carry more: ``18.0+e`` with Enterprise, ``18.0-20251001`` in a package.
                version = str(manifest.get("major_version") or "")
            except (KeyError, ValueError, AttributeError):
                version = ""
            return Backup(ZIP, version, any(_FILE_RE.search(name) for name in archive.namelist()))
    if tarfile.is_tarfile(path):
        return Backup(problem="It is a tar archive. Unpack it, and give the database dump that is inside.")
    if head.startswith(b"\x1f\x8b"):
        with gzip.open(path) as file:
            return Backup(GZIP) if SQL_START in file.read(4096) else Backup(problem="It is not a PostgreSQL dump.")
    return Backup(SQL) if SQL_START in head else Backup(problem="It is not a PostgreSQL dump.")


@contextmanager
def _open_sql(path: Path) -> Iterator[IO[bytes]]:
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive, archive.open(_sql_members(archive)[0]) as member:
            yield gzip.GzipFile(fileobj=member) if member.name.endswith(".gz") else member
    else:
        with path.open("rb") as file:
            compressed = file.read(2) == b"\x1f\x8b"
        with (gzip.open(path) if compressed else path.open("rb")) as file:
            yield file


def stream_sql(path: Path, out: IO[bytes]) -> bool:
    """Write the SQL of a backup to ``out``. False if it was cut before its end."""
    tail = b""
    with _open_sql(path) as source:
        while chunk := source.read(1 << 20):
            out.write(chunk)
            tail = (tail + chunk)[-4096:]
    return SQL_END in tail


def _files(archive: Path) -> Iterator[tuple[str, IO[bytes]]]:
    """Every attached file of an archive, as ``ab/ab12…`` and its content. No other name leaves it."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as packed:
            for name in packed.namelist():
                if (match := _FILE_RE.search(name)) and not match.group(1):
                    with packed.open(name) as file:
                        yield match.group(2), file
    else:
        with tarfile.open(archive) as packed:
            for member in packed:
                if member.isfile() and (match := _FILE_RE.search(member.name)) and not match.group(1):
                    file = packed.extractfile(member)
                    if file is not None:
                        yield match.group(2), file


def unpack_files(archive: Path, target: Path) -> int:
    """Put a backup's attached files in ``target``, a filestore that must not exist. How many there were."""
    if target.exists():
        raise FileExistsError(f"{target} exists; it is not replaced")
    part = target.with_name(f".{target.name}.odwg-part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)
    count = 0
    for name, file in _files(archive):
        (part / name).parent.mkdir(exist_ok=True)
        with (part / name).open("wb") as out:
            shutil.copyfileobj(file, out, 1 << 20)
        count += 1
    part.rename(target)
    return count


def main(argv: list[str]) -> int:
    try:
        if argv[0] == "sql":
            if not stream_sql(Path(argv[1]), sys.stdout.buffer):
                print("The dump was cut: its last line is not there.", file=sys.stderr)
                return 1
            sys.stdout.buffer.flush()
        else:
            count = unpack_files(Path(argv[1]), Path(argv[2]))
            print(f"{count} attached files." if count else "[WARN] The archive has no attached files of Odoo.")
    except (OSError, EOFError, ValueError, zipfile.BadZipFile, tarfile.TarError) as error:
        print(f"The backup cannot be read: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
