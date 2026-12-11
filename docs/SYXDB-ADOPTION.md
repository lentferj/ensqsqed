<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
<!-- SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors -->

# Sysex library adoption (vinsynlib)

ensqsqed's sysex library is now the vinsynlib library's. This note
records the split, the pin, the migrations and the one UX delta, so the
plan in `SYXDB_PLAN.md` (which describes the original local
implementation) stays as written.

## What moved

- `vinsynlib.syxdb` owns the store, schema, migration, digests, policy and
  CLI flags.
- `vinsynlib.ui.library` owns the browser.
- `vinsynlib.sysex` owns the `.sqs` container reader.
- ensqsqed keeps `sq/codec.py` (the name mask, one `sound` kind),
  `sq/syxdb.py` (the bound application name/paths and thin wrappers),
  `ensqsqed/syxdblib.py` (capture/send/preview adapters) and
  `ensqsqed/syxdbui.py` (screen construction).

The codec facts (mask over `sq.messages`, golden digests) and the
instrument-specific message layouts stay here; everything generic does not.

## Version pin

`vinsynlib>=0.6.0` in `pyproject.toml`. 0.6.0 is the release that carries
the shared sysex library, so the adoption branch pin is gone; the version
gate in `ensqsqed/entry.py` refuses anything older at start-up.

## Store migration

An old local v1 `sysex-library.db` (no `extra_digest`, kind `sound`,
reserved `tier` column) opens and migrates in place; digests are not
recomputed. The fixture `tests/fixtures/legacy_v1_library.db` and
`tools/dump_legacy_v1_fixture.py` document it.

## ui-state migration

`library_autopreview`/`library_autoplay` are read once and written as
`library.autopreview`/`library.autoplay`; the legacy keys are never
written again. `categories` is now a scalar JSON string so the shared
settings writer can keep writing the file.

## Send-choice UX delta

The local "Store permanently" checkbox is now the send mode question
("Send to the edit buffer" / "Send and store permanently"). The behaviour
is unchanged and the existing two confirmations, read-back verify and
undo remain the only writer. The shared screen's `kind`/`slot` columns
and three-way view cycle are the library's, not drift.

## Search semantics

The shared store matches `--search` (and the browser's search) as a
regular expression against the name, **case-insensitively** unless the
pattern says otherwise (`(?-i:...)`). The legacy local store was
case-sensitive. This is named here because it is a visible behaviour
change to anyone with a script that relied on the old casing; the
library's spelling is the family's (nanosyned and x5ded matched the same
way), so the project adopts it rather than re-fitting a local filter.

## Hardware verification

Unit: ESI M4U eX (send 72:1 / receive 72:0, base channel 11). Full
backup taken first; `db-capture` inserted all 80 INT sounds; a permanent
`db-send --sound 80=0 --store-permanently` verified by read-back; preview
returned verified with audition fired (204/204 bytes, no rewrite on
edit-buffer load); restore verified byte-identical. No open item from the
protocol.
