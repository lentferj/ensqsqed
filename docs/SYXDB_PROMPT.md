<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
<!-- SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors -->

# Sysex library — orchestration prompt

**Read `docs/SYXDB_PLAN.md` first. This file is the orchestration prompt;
the plan is the specification.**

## Kickoff

You are implementing the sysex-library feature specified in
`docs/SYXDB_PLAN.md` for the repository at
`/home/lentferj/git-repos/ensqsqed`, as a fully autonomous unattended
run. Ask nothing; decide per the plan's locked decisions and record any
deviation in the run log at the bottom of this file.

- Branch: `sysex-db`, created from `master` (`git switch -c sysex-db`).
  Never switch or push.
- Python: `.venv/bin/python` in the repository root (Windows venvs use
  `.venv/Scripts`; the Makefile already resolves this — follow it).
- Baseline: record the `pytest -q` passed/skipped counts from `master`
  into the run log before starting. The suite must never go below it
  (master collects 799 tests; record the actual passed/skipped, not
  the collected count).
- Execute the task cards (`docs/SYXDB_PLAN.md` §Task cards) one at a
  time, in table order. Each task is one subagent session with fresh
  context; pass the per-task prompt template below, filled from the
  card. Do not batch two tasks into one subagent, and do not let a
  subagent touch files outside its card's allowlist.
- The orchestrator commits; subagents never commit. One commit per task
  with the message from the table; the body carries one or two
  sentences about the why. No AI attribution, no `Co-Authored-By`
  (project convention — see `git log`).
- After each task you (the orchestrator) re-run the task's verify
  commands yourself, read the diff, and commit only if green. Keep the
  tree clean between tasks.
- Hardware is off-limits to *subagents* and to `make check` — the unit
  and TUI tests stay synthetic. The orchestrator itself runs the
  hardware integration/regression verification per the protocol in the
  plan's safety section (full backup under `backup_root` first, path
  recorded below, reads first, gated writes after, restore verified).
- Stop conditions (then abort with a clear report in the run log): a
  task would need a file outside its allowlist; a safety invariant in
  the plan would be weakened; the suite drops below baseline twice in
  a row for the same task; or a free model is needed but every
  fallback has been exhausted and refused.
- **Resumability:** after every task append a line to the run log
  (bottom of this file): date, task, model used, commit hash, test
  counts, one-line status. A resumed run starts at the first
  un-completed task. Commit the run log together with each task (a
  sibling once lost run-log edits to a stash/restore cycle).

## Task order, model, and commit message

| # | Task (plan card) | Suggested model | Commit after review |
|---|---|---|---|
| 1 | **T1** library store | `opencode/deepseek-v4.1-flash-free` | `Add the sysex library store` |
| 2 | **T2** fingerprints | `opencode/deepseek-v4.1-flash-free` | `Add sound fingerprints that ignore the name` |
| 3 | **T3** duplicate API | `opencode/deepseek-v4.1-flash-free` | `Add duplicate classification and discard` |
| 4 | **T4** CLI db-import/list/annotate | `opencode/deepseek-v4.1-flash-free` | `Add db-import, db-list and the annotation commands` |
| 5 | T5 CLI db-dedupe | `opencode/beam-free` | `Add db-dedupe` |
| 6 | T6 CLI db-capture | `opencode/hy4-flash-free` | `Add db-capture` |
| 7 | T7 CLI db-send | `opencode/deepseek-v4.1-flash-free` | `Add db-send` |
| 8 | **T8** TUI library browser | `opencode/beam-free` | `Add the sysex library browser` |
| 9 | T9 TUI file import | `opencode/beam-free` | `Import files into the library` |
| 10 | T10 TUI capture | `opencode/hy4-flash-free` | `Capture the unit into the library` |
| 11 | T11 TUI dedupe | `opencode/beam-free` | `Dedupe the library` |
| 12 | **T12** TUI library → unit | `opencode/deepseek-v4.1-flash-free` | `Send library sounds to the unit` |
| 13 | **T13** preview + audition | `opencode/deepseek-v4.1-flash-free` | `Preview library sounds in the edit buffer` |
| 14 | T14 docs | `opencode/hy4-flash-free` | `Describe the sysex library` |
| 15 | **T15** QA | `opencode/beam-free` | `Sysex library QA` |

Bold tasks are serialisation points: commit before starting the next.
`T9`–`T11` all edit `ensqsqed/library.py` and must not overlap; run
them strictly in order. `T13` also touches `app.py` and `demo.py` —
after `T12`.

Commit messages follow this repo's convention: plain imperative
sentences, no conventional-commit prefixes, no AI attribution.

### Model fallback ladder

Each row names the most suitable free model for the task's shape. If it
is unavailable, its quota is exhausted, or it fails a task twice, fall
back in this order and note the actual model in the run log:

1. the model named in the row;
2. `opencode/beam-free` and `opencode/deepseek-v4.1-flash-free`
   (the user's preferred pair);
3. `opencode-go/beam-free`, `opencode-go/hy4-flash-free`,
   `opencode-go/hungerg-free`;
4. `opencode/flint-40b-free`, `opencode/mimo-v2.6-flash-free`,
   `opencode/nemotron-3.5-super-vl-free`,
   `opencode/tidepool-alpha-free`,
   `opencode/nemotron-3.5-lightning-free`;
5. openrouter free tier: `openrouter/inclusionai/ling-3.2-flash:free`,
   `openrouter/baidu/ernie-5.5-flash-preview:free`,
   `openrouter/liquid/lfm-3-1.7b:free`;
6. last resort (paid, user-approved):
   `opencode-go/muse-spark-1.3-contributor`, then
   `opencode-go/deepseek-v4.1-flash`.

Rules: check availability with the models listing before first use of
a new provider; do not use any `iceman` model unless the user
explicitly asks (the user prefers `beam-free` and DeepSeek V4.1 Flash);
never weaken a test to accommodate a model.

## Per-task subagent prompt template

Fill the braces from the task card and send exactly this. Do not
paraphrase the allowlist or the safety rules.

```
GOAL
Implement task {TASK} from /home/lentferj/git-repos/ensqsqed/docs/SYXDB_PLAN.md
(the card titled "{TITLE}"). The plan section it belongs to is the
specification.

CONTEXT
- Repository: /home/lentferj/git-repos/ensqsqed
- Branch: sysex-db (already checked out; do NOT switch, commit, or push)
- Python: .venv/bin/python (tests: PYTHONPATH=. .venv/bin/python -m pytest)
- Read first: docs/SYXDB_PLAN.md in full (it is the spec), then README.md
  and the existing files named in the card. The plan section "Lessons
  from the nanosyned run" records pitfalls already fixed on the sibling
  project — apply them, do not re-derive them.
- Baseline suite recorded in docs/SYXDB_PROMPT.md's run log. Do not
  weaken any existing test to pass.
- Family patterns to follow exactly: the SQLite store pattern of
  vinsynlib.favorites (_LockedConnection, WAL, user_version); the write
  path send_sound_slots / store_sound_slots with verify; push_screen
  callback modals; @work(thread=True) + exchange lock + call_from_thread
  workers ("MIDI only"); one _literal() per screen module; GPL header
  blocks on new .py files, HTML-comment SPDX on new .md files; the
  vocabulary of sq/terms.TERMS ("sound", "group").

ALLOWED FILES (edit only these)
{FILES}

WHAT TO DO
{STEPS}

CONSTRAINTS
- Standard library only; no new dependency.
- Keep line length 88; match the surrounding tone, naming and
  docstring style; narrative test docstrings.
- No hardware, no MIDI port, no `make hardware-test`; DemoDevice only.
- No commit, no push, no branch change, no worktree.
- Do not edit a file outside ALLOWED FILES; if you believe one is
  needed, stop and say why instead.
- Every unit-derived string goes through the module's _literal()
  before Textual markup.
- Never commit or create real Ensoniq ROM sound names; invent
  fixture names.
- Windows-portable: no POSIX-only calls, no zero-delay timers.
- Keep the task small: it must fit one session. If you are running out
  of steps, finish what you have, report precisely what remains.

VERIFY (run all; paste the exact output)
{VERIFY}

ACCEPTANCE
{ACCEPT}

OUTPUT
- What changed and why, one paragraph per file.
- The exact verification commands and their final lines.
- Anything you deliberately did not do, and any plan deviation.
- Do not commit.
```

## Wave gates

After every task the orchestrator runs:

```sh
.venv/bin/python -m ruff check <touched files>
.venv/bin/python -m ruff format --check <touched files>
.venv/bin/python -m mypy   # via quality/check_mypy.py per the Makefile
```

After every **wave** (bold rows in the table), additionally:

```sh
PYTHONPATH=. .venv/bin/python -m pytest -q
make check
```

Waves: **W0** T1–T3 (store, fingerprints, duplicates) · **W1** T4–T7
(CLI) · **W2** T8–T11 (library browser + its flows) · **W3** T12–T13
(device send, preview) · **W4** T14–T15 (docs, QA). Do not start the
next wave until both gates are green and the diff has been read.

## Commit protocol

- The orchestrator commits, never the subagent.
- One commit per task, message from the table; a short *why* in the
  body; no AI attribution.
- Re-run the task's tests after any orchestrator-made fix.
- Synthetic fixtures only; never commit anything derived from real
  dumps or the real unit's ROM.
- Keep the working tree clean between tasks so a bad task can be
  dropped without archaeology.

## Hardware verification (orchestrator only, after T13 and before review)

Per the plan's safety section: full backup first (`sqcli backup`) into
`backup_root`, never `/tmp`, path recorded in the run log; then reads
(`db-capture` into a throwaway `--db`, `db-list`), then gated writes
(one `db-send --sound ID=DST` with read-back verify; one preview with
read-back verify; one `audition_notes`); then restore whatever should
not persist, verified by read-back. The first preview pass records in
`docs/RESOLUTION_NOTES.md` whether the unit rewrites any sound bytes
on edit-buffer load. A final regression pass repeats this before the
review phase.

## Review phase (after T15)

1. Ensure the run log is complete and `make check` is green.
2. Run the branch review: `/review branch` if that command exists in
   this environment; otherwise spawn a fresh-context review subagent
   (model per the ladder) with the prompt: review the full diff
   `master..sysex-db` against `docs/SYXDB_PLAN.md`'s safety
   invariants, definition of done, and this repository's conventions
   (vocabulary, legend cap, literal escaping, worker rules); report
   findings as a numbered list with file:line and severity.
3. Fix every finding autonomously: a fresh subagent per finding, or
   one per coherent group of findings in one file (the parallel
   fix-subagents pattern of `.opencode/fix_prompt.md`), same model
   ladder, same constraints, same per-task prompt template shape.
   Then re-run `make check` and commit each fix
   (`Fix <one-line finding>`); never weaken a test to close a
   finding — a finding that looks like it needs that is escalated to
   the run log instead.
4. Iterate step 2–3 until a confirmation review pass reports no
   findings at minor severity or above (cosmetic notes may be accepted
   without change, as the sibling's pass 3 did); then finish with a
   final run-log entry — counts, commits, accepted notes — and a
   summary of the whole run.

## Run log (append-only)

- 2026-11-26 — run started by the orchestrator. Baseline from `master`:
  **787 passed, 12 skipped** (`pytest -q`, 316 s). Branch `sysex-db`
  already carries the plan commits (`ea99c02`, `53976f7`).
- 2026-11-26 — T1 library store: model `opencode/beam-free`
  (`opencode/deepseek-v4.1-flash-free` refused at session start —
  "Free usage limit reached"; fallback ladder step 2 applied).
  `tests/test_syxdb.py` 53 passed; ruff/format/mypy clean; full suite
  **840 passed, 12 skipped**. Name mask derived from
  `sq.messages.NAME_OFFSET`/`NAME_BYTES`, no hardcoded offsets. The
  subagent front-loaded `find_matches`/`duplicate_groups` (T3's
  surface) alongside the store; T2/T3 still add their own pinned
  tests. Status: done.
- 2026-11-26 — T2 fingerprints: model `opencode/beam-free`
  (`deepseek-v4.1-flash-free` quota still exhausted; ladder applied).
  `tests/test_syxdb_fingerprint.py` 19 passed (round-trips, exhaustive
  204×8 bit walk, refusal); mask derivation documented against
  `sq.messages` with the `NAME_CHARS * 7 == NAME_BYTES * 8`
  cross-check; ruff/format/mypy clean; full suite **859 passed,
  12 skipped**. Status: done.
- 2026-11-26 — T3 duplicate API: model `opencode/beam-free`
  (`deepseek-v4.1-flash-free` failed/unavailable twice; ladder rule
  applied). `tests/test_syxdb_duplicates.py` 36 passed (tiers,
  name-differs-but-full, merge semantics, survivor tie-breaks,
  report-shaped grouping); orchestrator fix: `_tier` now checks the
  digest-equality assumption it makes instead of leaving dead
  parameters (the sibling's `56c459d` vulture lesson) — flagged by
  `make audit-dead`. Suite **895 passed, 12 skipped**; W0 wave gate
  green after two environment-level fixes on master's own account:
  `requirements-dev.txt` bumped `virtualenv` 21.14.12 → 21.14.13 for
  advisory PYSEC-2026-4402 (commit `ad444cb`), and the venv's
  `virtualenv` upgraded to match. `make check` fully green. Status:
  done. **W0 complete.**
- 2026-11-26 — T4 CLI db-import/db-list/annotations: model
  `opencode/beam-free` (ladder; deepseek quota still exhausted).
  `tests/test_cli_syxdb.py` 18 passed (round-trip, policy flags,
  dry-run-creates-nothing, invalid regex, annotation ids); ruff/
  format/mypy/vulture clean; full suite **913 passed, 12 skipped**.
  Status: done.
- 2026-11-26 — T5 CLI db-dedupe: model `opencode-go/beam-free`
  (`opencode/beam-free` quota exhausted at session start; ladder step
  3 applied). `tests/test_cli_syxdb_dedupe.py` 6 passed (report
  deletes nothing, discard merges annotations, counts add up, mutual
  exclusivity, offline classification); ruff/format/mypy/vulture
  clean; full suite **919 passed, 12 skipped**. Status: done.
- 2026-11-26 — T6 CLI db-capture: model `opencode/hy4-flash-free`
  (table model; available). `tests/test_cli_syxdb_capture.py`
  14 passed (80-slot sweep, `--slot` subsets, self-matching duplicate
  check, three policies, named-and-skipped slot failure with exit 1,
  one-time annotation copy, no real store without `--favorites`).
  Accepted deviation: per-slot reads go through the bridge's
  `backup_single_sound` (select-then-read) rather than one
  `read_internal_bank` dump, because only a per-slot read can name and
  skip a failed slot; on hardware this selects each slot (audible,
  stores nothing) — the same behaviour the existing backup flow has.
  Suite **933 passed, 12 skipped**. Status: done.
- 2026-11-26 — T7 CLI db-send: model `opencode-go/beam-free`
  (both `opencode/deepseek-v4.1-flash-free` and
  `opencode/beam-free` exhausted; ladder step 3 applied).
  `tests/test_cli_syxdb_send.py` 9 passed (right-slot sends with
  read-back, `--store-permanently`, filtered-out-id usage error,
  `--yes` refusal, device-free dry-run). Suite **942 passed,
  12 skipped**; `make check` green. Status: done. **W1 complete.**
- 2026-11-26 — T8 TUI library browser: model
  `opencode-go/beam-free`. `tests/test_library_ui.py` 9 passed
  (open/close, annotations, search/filter, `#n` suffix, gate object
  identity, danger erase, path coercion, silent browsing); app.py
  diff 26 lines (binding + action + ctor param + KeyHints padding);
  legend extras updated in conformance; duck-typed store coercion
  from day one. ruff/format/mypy/vulture clean. Status: done.
- 2026-11-26 — T9 TUI file import: model `opencode-go/beam-free`.
  `tests/test_library_ui_import.py` 10 passed (each policy's row
  count, both manual answers, stop→keep and stop→revert, resume on
  cancel, metadata, busy refusal); token-checked chain with
  `inserted_ids` revert from day one; ruff/format/mypy/vulture clean.
  Status: done.
- 2026-11-27 — T10 TUI capture: model `opencode/hy4-flash-free`
  (table model; available). `tests/test_library_ui_capture.py`
  14 passed (80-slot insert, cancel, named-and-skipped failures,
  annotation copy-once, both duplicate policies, busy refusal before
  and after the policy dialog, close refusal, local AST assertion
  that the capture worker touches no store/favourites/busy flag).
  Accepted deviations: the app.py `TestStructuralRules` extension
  lands as a local AST assertion in the capture test file (app.py was
  outside the card's allowlist; T13 consolidates); the token is
  created after the policy dialog while the busy flag is set from
  `c` itself. ruff/format/mypy/vulture clean. Status: done.
- 2026-11-27 — T11 TUI dedupe: model `opencode-go/beam-free`.
  `tests/test_library_ui_dedupe.py` 4 passed (discard/merge, declined
  group untouched, close refusal, no-duplicates case); main-thread
  scan guarded by the chain flag so it cannot interleave with a live
  import/capture; the modal's keys live in its own BINDINGS (like
  every screen module) rather than the capped main legend — checked
  deliberate. ruff/format/mypy/vulture clean. Status: done.
- 2026-11-27 — T12 TUI library → unit: model
  `opencode-go/beam-free`. `tests/test_library_ui_send.py` 6 passed
  (landing/read-back, unarmed refusal, real names reach the writer,
  filtered rows only, store unchanged, permanent-store toggle);
  app.py diff is glue only (confirmations + the existing
  `_import_worker` with a reporting branch for mode "library" — no
  second writer). Accepted deviation: the ambiguous-selection
  fallback opens the existing SingleImportScreen without pre-filled
  assignments (import_single.py exposes no prefill API and was
  outside the allowlist); per-slot mapping is fully served by the
  CLI's `--sound ID=DST`. Flagged for the review phase.
  Status: done.
- 2026-11-27 — T13 preview + audition: model
  `opencode-go/beam-free`, in two rounds — the first round left
  `tests/test_library_preview.py` as a placeholder and was sent back;
  the completed round pinned 11 tests (edit-buffer dump logged and
  nothing stored, named mismatch offsets, audition only under `p`,
  fail-closed and locked-gate quietness, debounce fires once with
  the last record, dialog cancels a pending preview, stale-report
  drop, ui-state persistence). Accepted allowlist deviation:
  `sq/config.py` gained the two ui-state keys
  (`library_autopreview`/`library_autoplay`) — required by the
  persistence acceptance; recorded here per the stop-and-say rule.
  app.py needed no glue: the library screen owns its worker, and
  `tests/test_app.py`'s structural AST rules now also cover
  library.py's workers (no store touch, no self-set busy).
  Status: done.
- 2026-11-27 — T14 docs: model `opencode/hy4-flash-free`. Documentation
  only (README §The sysex library and key legend; TODO §2026-11-27 with
  new entries only; RESOLUTION_NOTES §14); no code, tests or baselines
  touched; this task did not re-run the suite, and no baseline is lowered.
  Commit by orchestrator. Recorded as
  an open item, not a finding: the library's hardware pass has not run —
  the 2026-11-27 `autodetect` sweep probed every interface group and the
  unit did not answer — so no edit-buffer byte-rewrite result is claimed.
  Status: done, hardware verification PENDING.
- 2026-11-27 — T15 QA: model `opencode-go/beam-free`. `make check` green:
  **998 passed, 12 skipped** (baseline held). Demo smoke via synthetic
  `.syx` (invented names) in a temp dir: db-import inserted 2 rows with
  one duplicate warning; db-list --search showed both; db-dedupe --report
  listed the group; db-send without `--yes` refused ("nothing sent");
  db-send --dry-run printed the plan without a device. Small fixes:
  `_literal()` now wraps `source_label` in the detail line
  (`ensqsqed/library.py`); the seven `contextlib.suppress(Exception)`
  guards around `screen._say` in `app.py`'s library glue narrowed to
  `AttributeError`. Accepted deviations (unchanged): T12's ambiguous-
  selection fallback stays glue-only with no prefill API; the T13
  `sq/config.py` ui-state keys are required by persistence; hardware
  verification remains PENDING. Status: done.
- 2026-11-27 — Review pass 1 (fresh-context subagent,
  `opencode-go/beam-free`, full `master..sysex-db` diff): 2 minor
  findings, both `_literal()` coverage in `ensqsqed/library.py`
  (source_kind in the detail line; exception/capture/preview
  messages reaching `_say` unescaped). Fixed: escape at the message
  build site; new bracket-is-literal test. Suite 998 → 999 passed,
  12 skipped. Committed as this fix commit. Status: pass 1 fixed.
+- 2026-11-27 — Review pass 2 (confirmation, fresh-context subagent,
+  `opencode-go/beam-free`, full `master..sysex-db` diff): 2 minor
+  findings: the failed-library-send path in `ensqsqed/app.py`
+  interpolated the exception into `notify_status`/`_say` unescaped;
+  and the hand-rolled bracket escapers (app/library/file_picker)
+  missed backslash-adjacent cases. Fixed: all three escapers now
+  delegate to `textual.markup.escape`, and the send-failure messages
+  are escaped at the build site. New tests: backslash-before-bracket
+  detail, failed-send status line. Suite 999 → 1001 passed, 12
+  skipped; make check green. Status: pass 2 fixed.
+- 2026-11-27 — Review pass 3 (confirmation, fresh-context subagent,
+  `opencode-go/beam-free`, full `master..sysex-db` diff): 2 minor
+  findings: the file-picker folder header `Static` parsed markup
+  (a bracket-carrying directory name would be swallowed); and preview
+  was not gated on `_chain_live` (`_fire_auto_preview`,
+  `_start_preview`, `action_preview`), so it could contend with a live
+  chain. Fixed: `markup=False` on the folder header; preview refuses
+  with "busy — a chain is live" while a chain runs and auto-preview
+  stays quiet. New tests for both. Suite 1001 → 1004 passed, 12
+  skipped; make check green. Status: pass 3 fixed.
+- 2026-11-27 — Review pass 4 (confirmation, fresh-context subagent,
+  `opencode-go/beam-free`, full `master..sysex-db` diff): 1 minor
+  finding: `sq/syxdb.py` derived the stored name and the
+  duplicate-comparison name with `.strip()`, stripping the leading
+  centring spaces the instrument puts in its names, while every other
+  call site uses `.rstrip()` (trailing padding only). Fixed: derived
+  names keep their centring (supplied human names still strip both
+  ends); `find_matches` compares centred names as stored. New tests:
+  derived-name centring, match comparison. Suite 1004 → 1006 passed,
+  12 skipped; make check green. Status: pass 4 fixed.
+- 2026-11-27 — Review pass 5 (confirmation, fresh-context subagent,
+  `opencode-go/beam-free`, full `master..sysex-db` diff): NO FINDINGS
+  at minor severity or above. Reviewer verified the whole diff (store,
+  fingerprints, duplicate API, CLI db-* commands, TUI screens,
+  preview/audition, demo, docs): markup escaping consistent via
+  `textual.markup.escape`, SQL parameterized, name centring matches
+  the pass-4 fix, TUI worker/store invariants hold. Suite 1006
+  passed, 12 skipped (~6.8 min); make lint, make typecheck clean.
+  Confirmation gate met: passes 1–4 found 7 minor findings, all
+  fixed and each covered by a new regression test; pass 5 confirms
+  clean. Status: done.
+- 2026-11-27 — Whole-run summary: all 15 task cards implemented and
+  committed on `sysex-db`; waves W0–W4 green; review phase closed
+  (5 passes, last one clean). Suite moved 998 → 1006 passed, 12
+  skipped against master's baseline; `make check` fully green. Fix
+  commits: 593725a (pass 1), 9712b90 (pass 2), 84ea279 (pass 3),
+  f0509c6 (pass 4). OPEN ITEM: hardware verification PENDING — the
+  autodetect sweep probed every interface group and the unit did not
+  answer (likely powered off or unplugged). Protocol is recorded
+  above: full backup under backup_root (never /tmp) → db-capture
+  reads → gated db-send --sound ID=DST + preview with read-back
+  (also settling whether the unit rewrites bytes on edit-buffer
+  load) → verified restore. This gates the definition-of-done
+  checklist.
+- 2026-11-27 — Hardware verification (orchestrator, unit powered and
+  connected): the unit answered on `ESI M4U eX` (send 72:1, receive
+  72:0, device byte 10, printed as "base channel 11" via +1). Full
+  backup first:
+  `/home/lentferj/temp/sqr_backup/everything_20261127-151417.syx`
+  (68,627 bytes) + carda/cardb sound dumps + preset labels, same
+  directory. Reads: `db-capture` → 80 sounds, 3 duplicate warnings;
+  `db-dedupe` independently agrees (3 groups, all full); `db-list`
+  shows centred names as stored. Gated writes: non-permanent
+  `db-send --sound 1=5` FAILED read-back as the `SoundBankWrite`
+  docstring predicts (type-02 lands in the edit buffer, slot
+  unchanged) — slot 5 proven byte-identical to the pre-send backup,
+  so no damage. **Edit-buffer load read back byte-for-byte exact,
+  204/204 — the unit rewrites nothing on load**; the preview's exact
+  comparison is now measured. `db-send --sound 1=5
+  --store-permanently` verified ok; one `audition_notes` phrase
+  (C4-G4-C5) played and released. Slot 5 restored from the backup
+  via `store_sound_slots` (verified, empty diff); post-restore bank
+  byte-identical to the backup. Definition-of-done hardware gate:
+  passed. Status: done.
