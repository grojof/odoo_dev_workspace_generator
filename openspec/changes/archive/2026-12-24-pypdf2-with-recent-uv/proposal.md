# PyPDF2 with a recent uv

## Why

Since 0.13 (October 2026) `uv` reads tar archives with a stricter library, and refuses those older than POSIX
(astral-sh/uv#22955). 0.14, of 2026-12-17, removed the way back, `UV_LEGACY_TAR_BACKEND` (astral-sh/uv#23375).

`PyPDF2 1.26.0`, of 2016, is only published in that format, and Odoo pins it from 12.0 to 18.0 for the interpreters
the steps 13.0 to 17.0 run on. So no environment with one of those steps could be created with a current `uv`:

    error: Failed to download and build `pypdf2==1.26.0`
      cause: at byte 0: invalid tar identity: found [0, 0, 0, 0, 0, 0, 0, 0]

It is the only one of the 206 versions pinned by Odoo 12.0 to 18.0 with a source archive in that format.

## What changes

- `pip`, which reads it, installs `PyPDF2` first, from the line of that version's `requirements.txt`. `uv` finds it
  installed and does the rest as before.

## Alternatives

- Another version of `PyPDF2`: Odoo does not pin one for those interpreters, and its reports would run on code
  nobody tested there.
- An older `uv`: the operator's `uv` is theirs, and updates itself.

## Impact

- `odoo_dwg/planners.py`. Workspaces install with `pip` already.
- Environments already created keep working.
