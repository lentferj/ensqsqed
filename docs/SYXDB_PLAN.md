<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
<!-- SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors -->

# Sysex library — implementation plan

**Status:** planned, not implemented. This file is the specification;
`docs/SYXDB_PROMPT.md` is the orchestration prompt that executes it.
**Branch:** `sysex-db`, created from `master`.

As adopted: the store, browser and container reader are vinsynlib's; see docs/SYXDB-ADOPTION.md.

## Why

ensqsqed imports sounds from `.syx`/`.mid`/`.bin` (`sq.dumps`), `.sqs`
(`sq.sqs`) and `.lib` (`sq.lib`), previews them in the Edit Sound buffer
(`SqBridge.send_sound_current`), and remembers favourites through the
family `Favorites` store — but everything lives in files: there is no
persistent library of imported sounds. This feature adds a **sysex
library database**: a local SQLite store of 204-byte sound records,
imported from files or read from the unit, with favourites, ratings,
search and filtering, a duplicate checker, and the existing write path
(`send_sound_slots` / `store_sound_slots`, verify, gate, exchange lock)
reused unchanged to send library sounds to the unit. It also adds a
library browser with pre-listen — load a library sound into the **Edit
Sound buffer** (non-destructive, the primitive the single-import preview
already uses) and optionally sound it with `audition_notes`, with
toggled auto-preview on cursor move.

This is the ensqsqed adoption of the feature nanosyned shipped on its
own `sysex-db` branch (`nanosyned/docs/SYXDB_PLAN.md` and its run log).
The protocol facts differ (Ensoniq SQ-R Plus, not the Alesis QS family)
and the shapes are named for this repository's vocabulary; the store
semantics, the duplicate policy table and every safety discipline are
adopted. Section §Lessons records what the sibling's commits fixed so
this run does not re-learn it.

## Locked design decisions (inherited from the sibling run)

1. **Preview = edit-buffer send + optional audition notes.**
   `send_sound_current(raw)` (`sq/bridge.py`, type-02 Single Sound Dump
   with no preceding program change) loads a 204-byte record into the
   Edit Sound buffer; nothing is stored. Verification re-reads the
   buffer with `read_current_sound()`. Auto-play (`audition_notes`,
   note-offs + CC 123 in a `finally`) is a **toggleable option**, off
   by default, and still requires POLY/OMNI (`ensqsqed/mode_hint.py`).
   The primitives exist; the library reuses them, it does not build a
   second preview path.
2. **Preview is behind the `w` write gate.** It is an armed write: the
   `EditGate` is checked on the main thread before any worker exists,
   exactly like an import. Nothing is stored, but the unit's Edit Sound
   buffer changes, so the fence applies.
3. **Duplicate fingerprint masks the name.** The sound fingerprint is
   taken over the 204-byte record with the name field masked to zero —
   bytes `NAME_OFFSET` … `NAME_OFFSET + NAME_BYTES - 1` (177–190), the
   14 bytes that carry the sixteen 7-bit characters. Sounds that differ
   only in name match as identical. A "100% duplicate" is sound **and**
   name-independent content identical; the warning notes when the names
   differ.
4. **The record carries no per-sound FX field, so there is no fx-only
   tier here.** On the Alesis the second tier existed because the
   program record carries "Sound effect level"/"Sound effect bus" bits;
   the Ensoniq sound record does not — effects live in presets
   (`sq/presets.Preset` effect block), which this store does not hold
   yet. `SyxMatch.tier` is therefore always `"full"` in v1, and the
   tier field is kept in the schema/API so a later volatile-field tier
   (the sibling's `remap` lesson, below) can be added without a
   migration. **Do not invent a second tier to look like the sibling.**
5. **Library stores sounds only (for now).** Presets (MULTI) are a
   different record (168 bytes, sequence blob, alert/ACK handshake);
   the `kind` column is designed so a `preset` kind can be added later
   without a migration. Non-sound kinds simply leave the name/digest
   columns empty.
6. **Duplicate-cleanup semantics:** discard deletes the duplicate row;
   the surviving row keeps the best rating/favourite of its group and
   inherits tags/note/first-seen where it lacks them. Tags are never
   concatenated.
7. **Name handling:** the stored name is never mutated. A unique row id
   distinguishes identical names; a `#n` display suffix is computed at
   render time only when a name occurs more than once among the rows
   shown. The real name is always what reaches the unit.
8. **Synthetic suite; orchestrator-only hardware verification.** All
   unit and TUI tests stay synthetic (`DemoDevice`). The orchestrator
   may drive the real unit with read **and** write operations after
   (a) a full backup taken with the app's existing backup path and
   stored durably under `backup_root` (default `~/temp/sqr_backup`;
   **never `/tmp`**), (b) the path recorded in the run log, and (c)
   the project's gates (`--yes`; `--allow-write` for the TUI) honoured.
   Everything written is recoverable from that backup.

## Lessons from the nanosyned run — fixed before they can happen here

Each of these was a real commit on the sibling's branch. The task cards
below assume them; a subagent must not re-derive them.

- **Duck-type injected stores (sibling `ec1fa4b`).** The library screen
  accepts a store, a path or `None`, and coerces by surface —
  `callable(getattr(value, "list_records", None))` — never by
  `isinstance` against its own class, and never by falling through to
  `str()` on something that is not provably a path (the sibling once
  created a SQLite file named like an object's `repr`). ensqsqed
  injects `favorites` the same way today; the library store follows.
- **Compare screens by `type(screen).__name__` in tests** (sibling
  `9a34d27`), and patch through the importing module's binding —
  `monkeypatch.setattr(library.mod, "helper", boom)` — never through a
  fresh `import` (sibling `2603777`, where a mid-suite `sys.modules`
  eviction made a patch land on the wrong module object and the test
  passed vacuously). ensqsqed's suite does not evict modules today,
  but the discipline costs nothing and the patch-through rule is
  already how this repo's tests must behave.
- **Escape every unit-derived string at the render boundary** (sibling
  `69ad7c4`). Names, tags, notes, paths and regex errors go through
  the local `_literal()` helper — this repo's established pattern is
  one `_literal` per screen module (`import_bank.py`, `import_single.py`,
  `multi.py`, `file_picker.py`); the library module gets its own.
- **Preview fails closed, and silent-vs-loud is deliberate** (sibling
  `69ad7c4`). A missing gate object refuses; a locked gate refuses
  loudly on the explicit preview and skips **quietly** on auto-preview
  (no status spam per cursor move). The `a` toggle reports the gate
  state once at toggle time (`auto-preview on; write gate is locked
  (press w)`), not on every move.
- **Timers re-validate the screen stack when they fire** (sibling
  `51d53d4`). The auto-preview debounce fires only if
  `self.app.screen is self` — a dialog pushed during the 0.5 s window
  must cancel the send. Also keep delays non-zero: zero-delay timers
  are a Windows hazard this repo already avoided once (commit
  `7fd2b35`).
- **Share the gate object, not the gate state** (sibling `9d2ebf2`).
  The library modal binds `w` to the app's single `EditGate` instance
  (handed in, "held, not copied", exactly as the import screens
  already receive it); arming inside the library persists after it
  closes. Tests assert object identity.
- **Long interactive chains carry a token and a side-effect list**
  (sibling `8f69767`). Every chained popup sequence owns a fresh
  `object()` token, every step checks it, `on_unmount` invalidates it;
  a stopped run records `inserted_ids` — exactly the rows *this run*
  inserted — and offers keep-or-revert; `E` erase is refused while a
  chain is live. Status line and detail line are separate widgets, so
  one message shows once.
- **Capture copies the slot's favourite annotations once** (sibling
  `856888a`). Reading the unit into the library looks up the
  favourites store for each INT slot and passes
  `favourite/rating/tags/note` into the insert — a one-time copy, not
  a link; skipped duplicates keep their original row untouched; a demo
  run without an explicit `--favorites` reads no real store.
- **Name mismatches from firmware rewrites are modelled, not excused**
  (sibling `85411eb`). The Alesis rewrote ROM/sample bytes on load and
  byte-comparison called a good load a mismatch. Whether the SQ-R Plus
  rewrites any bytes of a sound on edit-buffer load is **not
  established**; the first hardware preview pass must read back and
  record the differing offsets in `docs/RESOLUTION_NOTES.md` before
  the verifier's wording is final. Until then: exact comparison, and a
  difference is named with offsets, never claimed as success.
- **Word-precise safety invariants** (sibling `527b7de`). This repo's
  analogue: only group `INT` is SysEx-writable
  (`import_bank.WRITABLE_BANKS`); ROM, CARD A, CARD B and the drum
  kits are never written, sent, or captured — but their *names* are
  read (that is what `read_names` has always done). Say which verb is
  forbidden.
- **Dead parameters in test helpers are a smell** (sibling `56c459d`):
  pin the assumption instead; vulture runs in `make check`.
- **The picker already has its `..` row** (sibling `1da2001` added one
  late; `ensqsqed/file_picker.py` has had it from the start). Nothing
  to do — listed so nobody adds a second one.

## Protocol facts that shape this feature

- Sound records are 204 bytes decoded / 408 nibble-packed bytes on the
  wire (`sq.messages.SOUND_BYTES` / `SOUND_BYTES_PACKED`); the nibble
  order is **high-nibble first** (`from_nibbles_low_first` exists
  precisely because decoding low-first yields plausible noise).
- The name is sixteen characters in 14 bytes at offset 177
  (`NAME_OFFSET`, `NAME_CHARS`, `NAME_BYTES` in `sq/messages.py`),
  7-bit, MSB-first, with the unit's bit-7 decoration. The fingerprint
  mask is derived from those constants — never hardcode 177 in the
  store.
- There are **no checksums**; size is the only structural check. There
  is **no addressing**: a dump lands in the currently selected slot /
  edit buffer, and a program change means nothing without a preceding
  group selector (124–127; drums absolute 80–99; PC 123 semantics per
  `sq/banks.select_messages`). `select()` remains the one thing that
  changes what plays.
- Dump requests echo back on soft-thru chains; requests are matched by
  their `wanted` type (`SqBridge.request`), never by "an Ensoniq
  message arrived".
- Only group `INT` is dumpable/writable; 80 sounds per group; the drum
  kits and ROM groups are read-only. The library's device capture and
  device send are INT-only.
- Presets are a different protocol (alert + ACK + handshake, sequence
  blob); out of scope for v1 beyond the `kind` extension axis.

## Library store — `sq/syxdb.py`

- File: `sysex-library.db` beside `favorites.db` in the per-platform
  app data dir (`sq.favorites.data_dir()`, app name `ensqsqed`);
  overridable per call site and by a `--db PATH` CLI flag; tests always
  inject a path; `:memory:` special-cased.
- One `sqlite3` connection per store, `check_same_thread=False`,
  guarded by an `RLock` (`_LockedConnection`, the established pattern
  of `vinsynlib.favorites`; results fetched inside the lock);
  `PRAGMA journal_mode=WAL`; schema version via `PRAGMA user_version`;
  a **newer** schema is refused with `RuntimeError`, never guessed.
- Context-manager `close()`; a `transaction()` context manager (lock +
  commit/rollback) for multi-row operations.

```sql
CREATE TABLE IF NOT EXISTS records (
    id           INTEGER PRIMARY KEY,
    kind         TEXT    NOT NULL DEFAULT 'sound',
    record       BLOB    NOT NULL,
    name         TEXT    NOT NULL DEFAULT '',
    name_key     TEXT    NOT NULL DEFAULT '',   -- lower(name)
    sound_digest TEXT    NOT NULL DEFAULT '',
    full_digest  TEXT    NOT NULL DEFAULT '',
    source_kind  TEXT    NOT NULL DEFAULT '',   -- syx | mid | bin | sqs | lib | device
    source_path  TEXT    NOT NULL DEFAULT '',
    source_slot  INTEGER,                       -- slot in the source
    source_label TEXT    NOT NULL DEFAULT '',   -- group label / 'device'
    imported_at  REAL    NOT NULL DEFAULT 0,
    favourite    INTEGER NOT NULL DEFAULT 0,
    rating       INTEGER NOT NULL DEFAULT 0,    -- 0..5
    tags         TEXT    NOT NULL DEFAULT '',
    note         TEXT    NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    tier         TEXT    NOT NULL DEFAULT ''    -- reserved; v1 always ''
);
CREATE INDEX IF NOT EXISTS records_kind_sound ON records (kind, sound_digest);
CREATE INDEX IF NOT EXISTS records_name_key   ON records (kind, name_key);
CREATE INDEX IF NOT EXISTS records_rating     ON records (rating DESC);
CREATE INDEX IF NOT EXISTS records_active     ON records (active);
```

Extensibility without migration: a later preset kind is a new `kind`
value plus, at most, extra nullable columns. The `tier` column is
written but unused in v1 — it exists so the sibling's schema-v2
migration lesson (backfilling a whole table for one column) is not
repeated here.

### API (shape; names may be adjusted, semantics may not)

- `SyxLibrary(path)` — open/create; `default_path()`.
- `insert_sound(record, *, source_kind, source_path, source_slot,
  source_label, name=None, favourite=False, rating=0, tags="", note="")
  -> id` — validates 204 bytes (`ValueError`), derives `name` via
  `sq.messages.sound_name` when not given, computes digests, returns
  the row id.
- `get(id)`, `list_records(...)`/`search(...)`, `count()`.
- `find_matches(record) -> list[SyxMatch]` — duplicate lookup
  (`SyxMatch(row, tier="full", names_differ)`; the tier field exists
  per decision 4).
- `discard(id, *, merge_into=None)` — delete the row; when a survivor
  id is given, merge annotations: `rating = max`, `favourite = either`,
  `tags`/`note` filled from the discarded row only where the survivor
  has none (the survivor's list is kept when it has one; lists are
  **never** concatenated), `imported_at = earliest`. Same id →
  `ValueError`; missing id → named `ValueError`/`KeyError`.
- `set_favourite(id)`, `toggle_favourite(id)`, `set_rating(id, 0..5)`
  (`ValueError` outside 0..5), `set_tags(id, ...)`, `set_note(id, ...)`,
  `set_active(id, ...)` (soft hide, never a delete).
- `display_names(rows) -> dict[id, str]` — real name, `#n` suffix only
  when `name_key` occurs more than once among the rows shown; `n` =
  1-based rank ordered by `id` within the name group. Render-time only;
  it never reaches a record or a send.
- `duplicate_groups(*, inactive=False) -> list[DuplicateGroup]` — group
  active sounds by `sound_digest`; best row = highest rating, then
  favourite, then earliest `imported_at`, then lowest id; deterministic
  total order.
- Filters for listing/sending: `search` (regex on `name`, re-search,
  invalid regex refused with `ValueError`), `favourites_only`,
  `rating_equal`, `rating_at_least`, order `id|name|rating|added` —
  every order with a total secondary key so two runs agree.

### Fingerprints

- `sound_digest(record)` — SHA-256 hex over the 204-byte record with
  the name bytes masked to zero. The mask is derived once from
  `sq.messages.NAME_OFFSET`/`NAME_BYTES` (with `sq.presets` as the
  cross-check), held as a named constant with citations, and pinned by
  round-trip tests.
- `full_digest(record)` — SHA-256 hex over the raw 204-byte record
  (this repo has no `identity` module; the digest lives here, next to
  the mask, and is not aliased to anything else).
- Both truncate nothing and refuse short records like the import path
  does.

## CLI — `sqcli`

All commands accept `--db PATH` (override) and follow the existing
parser/help conventions (`vinsynlib.cli.make_parser`,
`add_common_arguments`); read-only commands never need a gate;
`db-send` is a write (`--yes`, mirroring `_cmd_send`'s prompt-unless-
`--yes`), `db-capture` is a device read and is ungated;
`db-import`/`db-list`/annotations are offline. The `OFFLINE` set and
any device/write classification in `cli.py` must be updated **in the
same change** as each new subcommand — the sibling's rule: a new
command that forgets its classification either opens a port or skips a
gate. Help text uses this repo's vocabulary (`sound`, `group`,
`sq/terms.TERMS`); the `db-` prefix itself is family convention.

- `db-import FILE [FILE...]` — read via `sq.importer.read_import`
  (syx/mid/bin/sqs/lib), insert every sound record from every group.
  Flags: `--group G` (select source group), the duplicate policy flags
  below, `--dry-run` (list inserts/hits, insert nothing, no store
  created).
- `db-list` — list/search: `--search RE`, `--favs`,
  `--rating-at-least N`, `--rating-exactly N`, `--order
  id|name|rating|added`, `--inactive` (show discarded). Shows id,
  display name, rating stars, fav, source, digest prefix.
- `db-fav ID` / `db-rate ID STARS` / `db-tag ID TAGS` / `db-note ID
  TEXT` — annotation commands; each validates the id first and exits
  with a named error.
- `db-capture` — read INT group sounds from the unit (80 slots) and
  insert them with `source_kind="device"`. Flags: `--slot N`
  (repeatable, single slot), duplicate policy flags. A failed slot read
  is named on stderr and the sweep continues; exit 1 if any slot
  failed. Reads the INT favourites **once before the sweep** and passes
  the annotations into the inserts; a run without an explicit
  `--favorites` never opens the real store.
- `db-dedupe` — duplicate scan over stored content: `--report` (list
  only; a bare invocation is a report), `--discard` (auto policy:
  every non-best row of a group is discarded with
  `merge_into=best.id`). Exit 0; nothing is deleted in report mode.
- `db-send` — send library sounds to the unit through the existing
  write path: `--sound ID=DST` (repeatable, INT destinations), plus
  the selection filters (`--search/--favs/--rating-at-least/
  --rating-exactly`). Builds the same assignments structure
  `SingleImportScreen` hands to `send_sound_slots` (edit-buffer verify)
  or `store_sound_slots` (permanent store, INT only) — reuse those
  primitives; there is no second writer. `--dry-run` prints the plan
  without a device. The id→destination mapping is validated against
  the selection filters: an id excluded by a filter is a usage error,
  not a silent skip (sibling lesson, `a9dc2c4`).

Duplicate policy flags (`db-import`, `db-capture`), mutually
combinable into one policy:

| Policy | Behaviour |
| --- | --- |
| bypass (`--no-dupe-check`) | no check at all, no warnings |
| auto-discard (`--discard`) | silently skip a `full` hit, keep everything else |
| neither (default) | per-hit decision; TUI: a confirm popup per hit; CLI: keep the record with a loud warning line per hit (stderr), naming matched row id, name, and tier |

### As adopted (vinsynlib sysex-db)

The shared `vinsynlib.syxdb.add_cli` supplies the common flags: `--db`,
`--dry-run`, `--no-dupe-check` / `--discard-full` / `--discard-sound`,
`--search`, `--favs` / `--non-favs`, and
`--rating-at-least` / `--rating-exactly`. The legacy `--discard` spelling
remains a working alias of `--discard-full` on `db-import` and
`db-capture`. The default per-hit policy is not an interactive prompt: it
prints one loud stderr line per hit and inserts the record. `db-send`
keeps its own `--dry-run` (print the plan, open no device).

## TUI — `ensqsqed/library.py`, opened from the main app with `L`

A modal library browser over the two-pane app; screens never import
`app.py` (the dependency runs one way only); results come back through
`push_screen` callbacks, as everywhere. The app injects: `device`,
`exchange`, `busy_gate`, `is_busy`, `favorites`, `write_gate` (the
app's own `EditGate` object), `ui_state_path`, and the import hand-off
openers. A `DataTable` of active sounds: id, display name (suffix rule
above), ★ rating (`vinsynlib.favorites.rating_cell`), ♥ favourite,
source, added date. A detail line shows the full record name, digests
and provenance; a separate status line — the two do not mirror each
other.

Keys (screen-local bindings; lowercase = safe, uppercase = feature, all
device writes gated; `KeyHints` legend updated and kept within
`MAX_LINES = 4`, slotting `L` in the family's gap order so
`tests/test_conformance.py` stays green):

- `f` toggle favourite; `*` set rating (`ChoicePicker`-style); `t`
  tags; `n` note.
- `/` search by name regex; `V` rating filter
  (`RatingFilterScreen`); `v` cycle views (all / favourites only);
  sort cycle under `s`.
- `I` import from file into the library: file picker → duplicate-policy
  screen (bypass / auto-discard / decide per hit) → per-hit
  `ConfirmScreen` popups naming id, name, and tier; `q`/`esc` on a
  per-hit prompt stops the run and offers keep-or-revert of exactly
  the rows this run inserted.
- `c` capture from the unit into the library (same policy screen; read
  worker with the exchange lock and `_busy` discipline; the policy
  screen re-checks busyness when it closes — a device action may have
  started while the user was choosing).
- `D` dedupe scan: report groups; per-group confirm popups; discard
  keeps the best row and merges annotations.
- `i` send selection to the unit: the filtered rows become the
  assignments for the **existing** flows — whole-group send or
  single-slot mapping, permanent-store checkbox included. Gates,
  confirmations, verify are exactly the import path's — no second
  writer.
- `l` preview now; `a` toggle auto-preview on cursor move (0.5 s
  debounce, off by default); `p` toggle auto-play (audition notes, off
  by default). Toggles persist via ui-state keys
  `library_autopreview` / `library_autoplay` in `config.toml`
  (`sq.config.load_ui_state`/`save_ui_state`; explicit path, as
  `tests/test_config_paths.py` demands). Preview is behind the `w`
  gate: refused with the normal refused-status styling when unarmed.
- `w` toggles the app's own `EditGate` from inside the modal (shared
  object; state persists after close).
- `E` erases the focused row after a danger confirmation, refused
  while an import/capture or dedupe chain is live.
- `esc`/`q` close, refused while a chain is live.

Preview mechanics: main thread checks the gate and acquires the
exchange; a `@work(thread=True)` worker — **MIDI only** — calls
`device.send_sound_current(raw)`, `read_current_sound()`, compares
(naming differing offsets), then — only when auto-play is on — calls
`audition_notes()`; results return via `call_from_thread`; a stale
token's report is dropped. Auto-preview fires on row highlight with a
0.5 s debounce timer, skipped while busy, gated off, **or while a
dialog is pushed on top of the library** (`self.app.screen is not
self`), and the fire path re-checks all of it.

`DemoDevice` (`ensqsqed/demo.py`) gains the mirrors the library needs:
it already implements `send_sound_current`/`read_current_sound`;
add an `audition_notes` that logs to an `audition_log` list so tests
can assert "notes fired" / "nothing fired". The app's existing
`hasattr(self.device, "audition_notes")` check stays honest either
way.

## Safety invariants (not negotiable)

- Hardware in *tests* stays off-limits to subagents and `make check`
  (synthetic suite, DemoDevice only).
- The **orchestrator** runs the hardware integration/regression
  verification itself, after the preview task and again as the final
  regression before the review phase:
  1. Full unit backup first, via the app's existing path
     (`sqcli backup` / the backup screen), into `backup_root`
     (default `~/temp/sqr_backup`) — never `/tmp`. Record the exact
     path in the run log. Never overwrite an existing backup.
  2. Read verification: `db-capture` (80 INT sounds into a throwaway
     `--db`), `db-list` on the result.
  3. Write verification with the gate (`--yes`): one
     `db-send --sound ID=DST` into a named INT slot, read-back
     verified; preview/edit-buffer load with read-back verify;
     `audition_notes` fired once. **First preview pass also records
     whether the unit rewrites any sound bytes on load**
     (`docs/RESOLUTION_NOTES.md`), per the sibling's remap lesson.
  4. Restore anything written that should not persist by sending the
     affected slot(s) back from the backup, and verify by read-back.
     Note the restore in the run log.
- Every hardware run honours: one session drives the unit, the `w`
  gate checked before anything is sent, and a failed read-back is
  named, never claimed as success.
- The `w` gate is checked on the main thread before a worker exists; a
  refused action sends no message at all.
- Every device store keeps the existing verify/retry discipline
  (`send_sound_slots` / `store_sound_slots` with verify); preview
  stores nothing and is still gated.
- No `@work` worker touches the library store, favourites, or the busy
  flag; DB access happens on the main thread or via
  `call_from_thread` callbacks. The AST invariants in
  `tests/test_app.py::TestStructuralRules` gain the library module in
  the same change that adds its workers.
- Cursor movement stays silent by default; auto-preview is opt-in
  (`tests/test_app.py::TestCursorIsSilent` stays green).
- `audition_notes` remains the only note-on emitter in the codebase.
- Only group `INT` is written, sent, or captured; ROM, CARD A, CARD B
  and the drum kits are never written — their *names* are read as
  always.
- Unit-derived strings pass through the module's `_literal()` before
  Textual markup.
- No real Ensoniq ROM sound names in code, docs, or fixtures; invented
  names only (the generated catalog is already gitignored; the same
  rule for the library).
- New `.py` files carry the full GPL header block; new `.md` files the
  short HTML-comment SPDX header.
- Windows portability: no POSIX-only assumptions, no zero-delay
  timers, path handling through `os.path`/`pathlib` as the existing
  code does (CI runs on all three platforms).

## Testing conventions

- One feature per `tests/test_*.py` file, narrative docstrings,
  invented names only; DB paths injected from tmp; the app built as
  `EnsqsqedApp(DemoDevice(), catalog=cat.empty(), favorites=...)` with
  an injected store path.
- Round-trip fingerprint tests are the duplicate checker's spine:
  flip the name → same `sound_digest`; flip a sound byte → different
  `sound_digest`; masked bytes are exactly the name bytes (the mask
  test walks the record, the sibling's exhaustive-bit-walk lesson).
- CLI tests run `cli.main([...])` offline / with a fake device via the
  `_connect` seam and injected `--db`; TUI tests drive `EnsqsqedApp`
  with `app.run_test()` and `pilot.press(...)`, DemoDevice
  underneath. Screen identity asserted by `type(...).__name__`;
  patches applied through the importing module's binding.
- The AST invariant extension (no library worker touches a store) is
  part of the browser task and must be updated in the same change.

## Task cards

Each card is one subagent session. ALLOWED FILES are hard edges.

### T1 — library store (`sq/syxdb.py`)

- **Files:** `sq/syxdb.py`, `tests/test_syxdb.py`.
- **Do:** schema, `_LockedConnection`, version guard, `insert_sound`,
  `get`/`list`/`search`/filters/order, annotation setters, soft/hard
  delete, `display_names`, data-dir default beside `favorites.db`.
- **Accept:** all API behaviours above; WAL; newer-schema refusal;
  thread-safety exercised by a concurrent-writer test; 204-byte
  validation refused with `ValueError`.

### T2 — fingerprints

- **Files:** `sq/syxdb.py` (same module, fingerprint section),
  `tests/test_syxdb_fingerprint.py`.
- **Do:** derive the name mask from `sq.messages.NAME_OFFSET`/
  `NAME_BYTES` (cross-checked against `sq.presets`); named constants
  with citations; `sound_digest`/`full_digest`.
- **Accept:** round-trip tests (name flip → same digest, sound flip →
  different digest, mask covers exactly the name bytes); masks
  documented; no hardcoded 177.

### T3 — duplicate API

- **Files:** `sq/syxdb.py`, `tests/test_syxdb_duplicates.py`.
- **Do:** `find_matches` with the tier shape (`full` in v1),
  `discard(id, merge_into=...)` annotation merge, `duplicate_groups`
  best-row scan.
- **Accept:** tier tests incl. name-differs case; merge keeps max
  rating / any favourite / fills empty tags+note / earliest
  `imported_at`; tags never concatenated; report-shaped grouping.

### T4 — CLI `db-import` + `db-list` + annotations

- **Files:** `ensqsqed/cli.py`, `tests/test_cli_syxdb.py`.
- **Do:** the command groups with all flags above, duplicate policy
  handling (default = insert with loud warning lines; dry-run without
  creating a store), `--db` wiring, `OFFLINE` classification, help
  text.
- **Accept:** synthetic-file import round-trips through the store;
  each policy flag behaves per the table; invalid regex refused;
  read-only commands need no gate and no device.

### T5 — CLI `db-dedupe`

- **Files:** `ensqsqed/cli.py`, `tests/test_cli_syxdb_dedupe.py`.
- **Do:** report mode; `--discard` auto policy; bare mode = report.
- **Accept:** groups listed with the best row; discard merges
  annotations; nothing is deleted in report mode.

### T6 — CLI `db-capture`

- **Files:** `ensqsqed/cli.py`, `tests/test_cli_syxdb_capture.py`.
- **Do:** device read of the INT group via the bridge, `--slot`,
  duplicate policy, annotation copy from the favourites store (read
  once up front; no real store opened without `--favorites`),
  source metadata `device`.
- **Accept:** fake-device capture inserts 80 records; a captured
  record matches its own duplicate check; failed slot reads named and
  skipped.

### T7 — CLI `db-send`

- **Files:** `ensqsqed/cli.py`, `tests/test_cli_syxdb_send.py`.
- **Do:** selection filters → assignments → `send_sound_slots` /
  `store_sound_slots`; `--yes` gate; `--dry-run` without a device;
  `--sound ID=DST` validated against the filters.
- **Accept:** demo/fake sends land in the right INT slots with
  read-back; refused without `--yes`; a filtered-out id is a usage
  error; no second write executor.

### T8 — TUI library browser

- **Files:** `ensqsqed/library.py`, `ensqsqed/app.py` (only the `L`
  binding + open method), `tests/test_library_ui.py`,
  `tests/test_conformance.py` (legend extras only if needed).
- **Do:** the browser screen with table, display names, detail +
  status lines, `f/*/t/n`, `/`, `V`, `v`, sort cycle, `_literal`,
  `KeyHints` legend within the 4-line cap, `w` gate toggle (shared
  `EditGate` object), `E` erase, `esc` close; store access on the
  main thread only; duck-typed store coercion.
- **Accept:** filters/search behave like the spec; annotations
  round-trip; the screen imports nothing from `app.py`; conformance
  tests stay green.

### T9 — TUI file import into the library

- **Files:** `ensqsqed/library.py`, `tests/test_library_ui_import.py`.
- **Do:** `I`: picker → duplicate-policy screen (three-way) → inserts
  → per-hit `ConfirmScreen` with tier text naming matched id/name;
  token-checked chain; stop → keep-or-revert via `inserted_ids`.
- **Accept:** each policy ends in the right row count; manual mode
  asks per hit and both answers work; a stopped run reverts exactly
  its own rows; file-derived metadata stored.

### T10 — TUI device capture

- **Files:** `ensqsqed/library.py`, `tests/test_library_ui_capture.py`.
- **Do:** `c`: policy screen → busy re-check → read worker (exchange +
  `_busy` discipline, `call_from_thread`) → inserts with favourite
  annotations copied from the favourites store.
- **Accept:** DemoDevice capture via TUI inserts 80; worker touches no
  store directly (AST check holds); annotations copied once.

### T11 — TUI dedupe

- **Files:** `ensqsqed/library.py`, `tests/test_library_ui_dedupe.py`.
- **Do:** `D`: scan → per-group report → confirm → discard/keep;
  report-only view when declined; token-checked chain.
- **Accept:** best row survives; annotations merged; counts add up.

### T12 — TUI library → unit

- **Files:** `ensqsqed/library.py`, `ensqsqed/app.py` (hand-off glue
  only), `tests/test_library_ui_send.py`.
- **Do:** `i` → build the assignments from the filtered/selected rows
  → the existing whole-group/single screens and the existing import
  worker/gates/undo; real names reach the writer.
- **Accept:** demo send lands and read-back verifies; gates and
  confirmations identical to file import; no second write executor.

### T13 — preview + audition

- **Files:** `ensqsqed/library.py`, `ensqsqed/demo.py` (audition
  mirror), `ensqsqed/app.py` (gate/worker glue only),
  `tests/test_library_preview.py`, `tests/test_app.py` (AST invariant
  extension only).
- **Do:** preview worker (`send_sound_current` + `read_current_sound`
  + compare-with-named-offsets + optional `audition_notes`);
  `l`/`a`/`p` toggles persisted (`library_autopreview`/
  `library_autoplay`), gate checks, 0.5 s debounce, screen-stack
  guard, token discipline; DemoDevice `audition_notes` mirror.
- **Accept:** preview sends an edit-buffer dump (log asserted), stores
  nothing, verify names mismatches; audition notes only with `p` on;
  everything gated; cursor silent by default; a locked gate skips
  auto-preview quietly while `l` refuses loudly.

### T14 — docs

- **Files:** `README.md`, `TODO.md` (only new entries),
  `docs/RESOLUTION_NOTES.md`, `docs/SYXDB_PROMPT.md` (run log), help
  strings touched by features.
- **Do:** document the library, every new key and flag, the duplicate
  semantics, the fingerprint definition, preview behaviour; record the
  mask derivation and the hardware-verification findings (including
  whether the unit rewrites sound bytes on edit-buffer load).
- **Accept:** README names every new key/flag; conventions honoured.

### T15 — QA sweep

- **Files:** whatever the findings require (small fixes only).
- **Do:** full `make check`; demo smoke: import file → library, list,
  dedupe report, preview refused unarmed, db-send gated; invariant
  checklist of the safety section; fix small findings.
- **Accept:** green `make check`; baseline count not reduced.

## Definition of done

- [ ] All task cards accepted; suite at or above the recorded baseline.
- [ ] `make check` green (ruff, format, mypy, pytest, audits).
- [ ] Library: file import (syx/mid/bin/sqs/lib), device capture,
      dedupe, favourites/rating/search/filter, device send through the
      existing write path — CLI and TUI.
- [ ] Duplicate checker: fingerprint ignores the name; the policy
      table behaves as specified; stored-content scan works.
- [ ] Identical names distinguished by id with render-time `#n` only.
- [ ] Preview: edit-buffer load, gated, verified, auto-preview and
      auto-play opt-in toggles; no stored write.
- [ ] Every device write keeps read-back verify; only INT is written.
- [ ] README documents every new key and flag.
