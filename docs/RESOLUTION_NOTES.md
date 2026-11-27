<!-- SPDX-License-Identifier: GPL-2.0-or-later -->
<!-- SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors -->

# Resolution notes

How each thing was established. `TODO.md` says what is open.

## 1. The specification exists, and very nearly did not

The SQ-R's owner's manual does not document System Exclusive. It says
where to get the document instead: write to Jacques Isler GmbH in
Rödermark, or Salzburg, or Zürich, enclose your full name and address,
and allow two to three weeks.

That document is not on Rainer Buchty's Ensoniq archive, which has the
ESQ-1, SQ-80 and TS-series specifications. It is not on sysexdb, whose
SQ-1/SQ-2/SQ-R page is a file repository with user-assigned category
labels — one file labelled "Data Dump Request" is described by its own
uploader as a sounds bank.

It turned up in the owner's own files, as Appendix A of the **SQ-1
Musician's Manual**: *MIDI System Exclusive Implementation Specification
version 1.43*, eighteen scanned pages. Everything in `sq/messages.py`
comes from it.

**The moral, for the next instrument:** four hours of inference produced
a model that was right about the sizes and wrong about the byte order.
The document was on the disk the whole time under a name that did not
say so.

## 2. What was inferred first, and what it cost

Before the specification appeared, this was derived from 116 dump files:

* the header `F0 0F 06 00 <device> <opcode>` — **right**
* the all-sounds dump is opcode `03`, 32640 bytes = 80 × 408 — **right**
* a single sound is opcode `02`, 408 bytes — **right**, and found only
  because a `.mid` held a message its matching `.syx` did not
* the device byte is the base MIDI channel — **right** (dumps carry
  0x00, 0x0A and 0x0D)
* 408 wire bytes is 204 decoded — **right**
* **the nibble order is low-first** — **wrong**

The last one is the interesting one. Decoding low-first yields 204 bytes
per sound, every value in range, no error anywhere, and names that are
noise. Two hours went into looking for a name in that noise: ASCII at
every byte offset, seven-bit fields at every bit offset, and a
repetition-pattern match against 118 SoundDiver entries whose ASCII
labels turned out to be SoundDiver's own rather than the instrument's.

The specification settles it in one line — *"H = Hi 4 bits of data byte
- transmitted first"* — and the names fall out immediately.

`from_nibbles_low_first` is kept, named, and tested, precisely so that
the wrong order has a name and a test that says it is silent rather than
fatal.

## 3. The name encoding

Specification Note 3: *"Sound names are sixteen ASCII characters long,
but are packed into 14 consecutive bytes in the sound structure."*

Sixteen sevens are 112 bits and fourteen eights are 112 bits, so there is
no padding. Section 4.2 puts the name at **offset 177** of the 204-byte
structure. Most significant bit first.

Checked over a real bank: 80 of 80 sounds decode to clean ASCII, centred
with spaces the way the instrument centres them on its display. The
padding is returned intact — stripping it here would be this program's
opinion rather than the instrument's.

## 4. The four mystery messages

Four 11-byte messages at the head of one capture:

```
F0 0F 06 00 0A 00 00 00 00 09 F7
F0 0F 06 00 0A 00 00 00 06 09 F7
```

Message type `00` is **Command Messages**, and command type `00` is
**Virtual Buttons**: the specification lets an external program simulate
front-panel button presses, with button *up* being the button number plus
96 (60h).

Read as nibble pairs, high first: command type `00`, then `09` — button
9, "unnamed bank 9" — and then `69` hex, 105, which is 9 + 96. A press
and a release. Somebody's editor pressing the bank 9 button, twice.

This is why the family has no obvious "dump request": an editor drives
the front panel instead.

Nothing in this program sends it.

## 5. A program change is not a program change

The manual, part 3: the last four program changes select which *group*
subsequent program changes address.

| displayed | on the wire | meaning |
|---|---|---|
| 125 | 124 | Internal |
| 126 | 125 | ROM |
| 127 | 126 | Card A |
| 128 | 127 | Card B |
| 124 | 123 | next program change brings its effect (MULTI only) |

and program changes 80–99 always reach the 20 drum kits, whatever group
is in force. The specification's Note 5 confirms the same four codes from
the other direction: an internal program number is a 16-bit word whose
top two bits are a *bank select code* with 0 = Internal, 1 = Permanent
ROM, 2 = Card A, 3 = Card B.

Two documents, two directions, same four groups. That is why
`banks.select_messages` always sends the selector first: the unit's group
is a mode somebody else may have changed.

## 6. The manual contradicts the arithmetic once

The manual says internal sounds "haben die Nummern 001 bis 079" — 79
sounds. Everything else says 80: eight banks of ten, "Die Soundgruppen
enthalten immer 80 Sounds", "Das sind 80 Sounds" for the dump, 340 total,
and the dump itself is 80 × 408 bytes. The specification agrees: "All 80
sounds in the first 8 internal RAM program banks".

So 001–080, and "079" is a typo. `banks.py` uses 80 and this note is why.

## 7. Rules carried in from the sibling projects

Arrived with the ported code and did not have to be rediscovered: the
favourites store is SQLite and refuses cross-thread use; TOML values are
escaped so a port name with a quote cannot poison the config; a bad
catalog row is skipped rather than fatal; `config.toml` is disposable and
gitignored while the favourites store is the user's own work; and the
manufacturer's names are never committed.

## 8. Dump requests exist after all, and the wrong conclusion that preceded them

This project first concluded that the SQ family had no dump request: the
owner's manual documents transfers only as something started from the
front panel, and the four unexplained messages in a capture decoded as
virtual button presses. From those two facts it inferred that an editor
drove the panel remotely because there was nothing else to drive.

The inference was wrong, and it was wrong in the most ordinary way: two
true observations, one plausible story, no check.

Specification section 3.1.2 to 3.1.6 documents five dump requests, as
command types 01 to 05 of a message-type-00 command message:

| command type | request |
|---|---|
| 01 | Single Sound Dump Request |
| 02 | Internal Sound Banks Dump Request |
| 03 | Single Sequence Dump Request |
| 04 | All Sequence Dump Request |
| 05 | Dump Everything Request |

with the note that "the command type is the only byte in these commands"
and — easy to miss and fatal to miss — that it "is considered data and
must be nybble-ized". Sent as a plain byte, command type 02 would arrive
as command type 0, which is virtual buttons, with a stray argument.

So `internal_banks_request()` is nine bytes:
``F0 0F 06 00 cc 00 00 02 F7``, and it returns all eighty internal
sounds in one 32647-byte reply. `sq/bridge.py` was written once this was
known.

Command 05 (Dump Everything Request) was finally exercised on 2026-10-24
(base channel 11, ports ESI M4U eX): request
`F0 0F 06 00 0A 00 00 05 F7`; reply in order, ~23 s total: type 0x03
All Sounds Dump (32647 B on the wire), an alert-07 command (19 B, size
4308, count 80), and type 0x05 All Sequences Dump (35961 B on the wire,
17977 decoded, matching the known all-presets layout). So 05 is the union
of 02 and 04; it does not include cards or ROM/drum kits. It is read-only.
See `docs/PRESET-FRAMING.md` §9.8.

## 9. The one check available without the instrument

Page 4 prints a worked example — the Left Arrow, logical button 25,
pressed and released:

```
F0 0F 06 00 00  00  00 00  01 09  F7    button down
F0 0F 06 00 00  00  00 00  07 09  F7    button up
```

`messages.virtual_button(25)` and `virtual_button(25, down=False)`
generate exactly those bytes. That single comparison exercises the
header, the nibble order (25 is 0x19, which is `01 09` high nibble
first) and the button-up offset of 96 all at once. If any of the three
were wrong it would not match.

It is pinned by a test, and it is the closest thing to hardware
verification this project has.

## 10. The firmware, and a negative result worth recording

The v2.03 ROM pair was examined to see whether it could corroborate the
protocol independently.

**What it established:** the two files interleave into a valid 68000
image with the upper ROM supplying the high byte of each word. The
vector table is well formed — initial SSP `0x00000000`, initial PC
`0x00C10102`, then a run of handlers at `0x00C1065C` and every four
bytes after it — which places the ROM near `0x00C10000` in the address
map. The ROMs are unequal in size (64 kB and 128 kB), so only the first
64 kB interleaves as code and the remainder of the upper ROM is
something else.

**What it did not establish:** anything about System Exclusive. Searching
for the header bytes finds matches only inside what is plainly sound
parameter data. Searching for word-aligned `CMPI.B` against `0x0F`,
`0x06`, `0xF0` and `0xF7` yields a handful of candidates that cannot be
told from data without disassembling at the correct base address, and
the start of the image is data rather than code, so file offsets do not
map simply onto the addresses the vector table points at.

Verifying the parser properly is a disassembly project. It was not
undertaken, because the protocol already agrees byte for byte with the
manufacturer's own worked example and the only thing firmware analysis
could add is a second opinion on a settled question. The ROM layout is
recorded here so that anyone who does take it up starts further along.

## 11. MULTI mode (presets) & FX — how it was established (2026-10-21)

The SQ-R's presets and their effect had not been read before this. This
section records how the framing was measured, what the parsers now rely on,
and what remains unverified. Everything here was probed on one real SQ-R
Plus, base channel 11, on 2026-10-20. The byte-accurate contract the
parsers implement is `docs/PRESET-FRAMING.md`; that document is the
authority, and this one adds the *why* and the probes behind it.

**Probe chronology.** Three read-only probes, in order, established the read
path.

1. **T1 — the all-dump layout (offline).** `tests/fixtures/all_seq.bin`
   (17977 bytes) was decoded without hardware and mapped field by field;
   `docs/PRESET-FRAMING.md` is the result. It confirms the one-line rule the
   parsers use: `preset_area_start = len(dump) − 21 − 168·count`, where
   `count` is the last byte of the alert that precedes the dump. For this
   fixture that is `17977 − 21 − 168·80 = 4516`. A second fixture,
   `tests/fixtures/single_seq_default.bin` (216 bytes), pins the single-preset
   layout: a 48-byte sequence-data blob followed by the 168-byte preset.
2. **T2 — the edit-buffer semantics (hardware).**
   `tools/probe_preset_write.py` read the current preset, sent it back
   unchanged, changed one byte, sent again, and restored. Its run log is
   `/tmp/opencode/sqrex/probe_write.log`, its snapshot
   `/tmp/opencode/sqrex/probe_snapshot_before.bin`. It established the write
   handshake and what a read-back returns (below). Its findings are written
   into `docs/PRESET-FRAMING.md` §9.
3. **T12 — live end-to-end** was planned but had not run when this section
   was written; `/tmp/opencode/sqrex/e2e.log` does not exist yet. It is the
   one remaining confirmation, and it is not a blocker for the read path,
   which the two fixtures already pin.

**The alert that precedes a dump carries a size and, for the all-dump, a
count.** For the all-sequence dump the alert is command 07 and its body
`00 00 10 D4 50` means size 4308 and count 80. The "size" is not the raw
sequence payload (3900 bytes) but the offset at which the track-data region
ends — the specification's "size of the sequence data segment" includes the
408-byte header. The parser must not use the size to find the preset area;
it uses the count only. For the single-sequence alert (command 06, body
`00 00 00 30 00`) the size is 48 — the sequence-data segment only, not the
168-byte preset that follows it in the type-04 message. Both are measured,
not read.

**The track-data table's constant C is 0.** Section 4.7 of the
specification says its entries are "based on the beginning of track data
minus 8", which reads like a non-zero base. The fixture resolves it: entry
value + 0 = absolute file offset, and all 80 non-zero entries land on a
plausible self-describing blob (70 × 48 B, 10 × 54 B). Bases 8, 400, 408
and 416 give no valid blobs. The parser uses C = 0.

**A track's on/off state lives in the pile, not the MIDI status byte.** The
specification's track structure has no off state at all — byte 8's status
field says BOTH, LOCAL, MIDI or *EXT*. The manual's panel shows a track as
`—` when it is off. In all 80 presets, tracks 2–8 carry full parameter data
(sound, volume, channel, …) **and the same status byte as the sounding track
1** — LOCAL (1) — so the status byte cannot be where OFF lives. The pile is:
track 1's pile byte is 1, tracks 2–8's are 0, and 0 is the panel's `—`. The
parsers therefore read and write the on/off state through the pile, and the
status value *EXT* (3) is left alone — no dump in the fixture exercises it
(our own writes do, and it reads back exactly; see below).

**The pile is the layer state, and the editor writes the pile alone.**
Bench test (2026-10-21): a track removed from the pile and written back
exactly still received on its channel and played. The manual points to
*EXT* instead — "good for turning off certain tracks when using the SQ as
a multitimbral receiver in MULTI Mode" — where incoming MIDI does not play
internal voices and the panel shows `-`. But *EXT* is a **one-way latch in
the live map**: it silences the track, and a later dump that restores LOCAL
does not bring the receiver back, so it is not a switch anybody can undo.
The MULTI editor's `space` therefore writes **the pile alone**: off leaves
the layer list and leaves every status byte exactly as it was; on adds the
track back and repairs a stored *EXT* to LOCAL, because *EXT* is the status
that stops the internal voices. The status byte is repaired, never written
to switch a track off (commit `2b390aa`).

> **Corrected 2026-10-23 (`docs/KEY-MAP.md` §3).** The ear test with the
> repaired rig found that *EXT* does **not** gate internal voices either:
> all eight status bytes set to 3 still played, before and after a reload.
> The audio gate is the RAM mask `$FFFFD718`, which only the panel's Track
> pair (buttons 10 and 12, pressed together) changes. `space` stays the
> stored pile edit; the live switch is the chord, sent by the app as `l`
> and by the remote window's space bar. The chord has to leave as one
> gesture — the ordinary 300 ms pace splits it into two cursor moves.

**The Edit Preset mode is deaf to incoming MIDI — for a few seconds, not for
good. (Corrected 2026-10-21, second session.)** The original claim, from
the first bench session, was that one preset dump — even a byte-identical
no-op — silenced every incoming note, base channel included, for at least
44 s, and that no MIDI message (Start, Stop, Continue, Song Select, clock,
program change, CC 123, All Sound Off, System Reset) brought it back, so a
preset edit was audible only after ENTER/SAVE. **That claim is withdrawn:**
the run was confounded by the one-way *EXT* latch experiments that ran
before it. The latch, not the dump, was doing the silencing, and the two
were never separated.

The clean re-test (`~/temp/tasks/h2f_result.json`, verdict
`DEAFNESS_REFUTED`) sent exactly the bytes the unit was already working
with and measured the audio: reference **32.65**, **5.72** five seconds
after the dump (the noise floor), **29.72** thirty-five seconds after it.
The unit is briefly deaf after a send and **recovers by about 35 seconds**
by itself.

What is left of the old claim: the dump does interrupt incoming MIDI for a
while, and it lands in the unit's *working preset* — the Edit Preset buffer
— which is what the unit plays from, so the change **is** audible. The
protocol still has no message to leave Edit mode, and none that stores a
preset to a slot. The *EXT off is correct in the preset, but it is a
one-way latch in the live map, and it cannot be judged by playing into a
unit that is still in Edit Preset mode.

**The layered entries are a compact list, not fixed slots.** Confirmed on the
bench (2026-10-21): a preset sent with pile `01 00 03` reads back as `01 03 00`,
so the unit packs the layered track numbers to the left. Writing a hole makes
the read-back differ and the write is refused, which is the "track on works,
track off does not" report: turning off a track below another layered one left
a hole. `Preset.set_active` removes the number and shifts the rest left
(and appends when turning on); a hole read from a third-party dump is compacted
by the next write. The name bytes' bit 7 is not a writable per-track mute —
the unit restores those bits on receipt.

**The pan rule is stated by the model, not settled by the documents.** Note 7
says a value stored 0–127 and shown 0–99 is converted through a 128-entry
table, and that for a negative internal value the sign bit is ignored to get
the table index. That makes the pan byte a sign-and-magnitude pair, with
0x80 — a "-0" the panel has no use for — reserved for the word SOUND. So
0x80 is SOUND, any other top-bit byte is a left pan (0x81 = −1, 0xFF = −99),
and a top-bit-clear byte is a right pan (0x00 = 0, 0x7F = +99). The manual
prints the panel's range as −98..+99 while the table reaches −99 at the hard
left; no dump this project has holds anything but SOUND, so the difference
of one is at an end nothing exercises. `pan_display` / `pan_stored` state
the rule.

**The modulation destination/source nibble split was settled by the
fixture.** The specification prints the destination and source as two rows
at one offset and does not say which half of the byte each takes. Its mask
for the destination ("XXXx") says high bits, and the fixture agrees: the
effect byte at that offset is `0x25` in every preset, which read high-first
is destination 2 (FX1-MIX) and source 5 (MODPEDAL), and read the other way is
an out-of-range destination 5. The destination takes the high four bits and
the source the low four; the first row of any shared byte takes the high
bits.

**Write path and Edit-Preset semantics (T2).** A preset is received as the
specification's two-message handshake: the alert (command 06, size = the
sequence-data length only, flag 0 = sequence), then the ACK, then the
type-04 dump of `[sequence data][168-byte preset]`. The unit answers the
alert with an ACK in about **eleven milliseconds** every time (nine
handshakes over three runs), well inside the specification's one-second
window, and never with a NAK or silence. After the send, command 03 returns
the **working preset**, not the stored slot: a one-byte change (track 1 volume
127→126) was visible in the read-back, and the restore returned the original
bytes byte for byte. So apply-then-verify is meaningful, but **the
verification does not mean the preset is stored** — the unit is holding it in
a buffer and the display says "Press ENTER to save new preset". Storing is a
front-panel act; there is no message that does it, and the app says so. A
read before any write is the stored preset; a read after one is the working
preset.

**MULTI mode is a System-bank setting on the unit.** The SQ-R has no SysEx
write for system parameters, so MIDI Mode=MULTI cannot be set from here;
the screens say so. The manual's Part 3 gives the receive rule: each track
that is on receives on its own MIDI channel; never put a track on the base
channel while Preset Prog is ON; one track per channel, and the lowest track
number wins a channel.

**The second bench session (2026-10-21, evening): the corrected record.**
What was written above before 21:00 that day was measured on a unit whose
live state the experiments themselves had changed. The evening session
re-measured the parts that mattered, from a clean state, and corrected
them. The corrected model, in one place:

- **The only write path is the whole-preset dump** (`SqBridge.send_preset`),
  byte-verified: the bytes that go out are read back and compared.
- **The dump lands in the unit's working preset and is audible.** The unit
  goes briefly deaf to incoming MIDI after a send — the noise floor five
  seconds after the dump — and recovers by about 35 seconds without any
  message being sent (`DEAFNESS_REFUTED`).
- **There is no SysEx path that stores a preset to a slot.** Two candidates
  were probed and refuted. The *addressing* candidate: a preset addressed to
  slot 1 (its two leading bytes copied from slot 1's) and named
  `PROBE-STORE-01` never appeared in any slot of the all-dump, so those
  bytes do not say where a preset belongs (`E8_NEGATIVE`). The *bulk*
  candidate: the specification's All-Sequences dump as a write — which the
  ALSA port on this machine cannot carry at all, since a single ~65k-nibble
  message is rejected by the port buffer, so the path was never even
  transportable here. **Storing is a front-panel act**: ENTER/SAVE and the
  manual's six-step dialog (check that the Edit Preset is displayed →
  ENTER/SAVE → "Save Preset \<name\>?" → the name → ENTER/SAVE → pick the
  slot with the cursors → ENTER/SAVE → "SAVED"), or the double-click on
  ENTER/SAVE that stores to the same slot in one step. The app's status
  sentences say exactly this after every send, and that is the wording this
  project's documents use.
- **The live MIDI switch for a track is the unit's front panel** (Select
  Sound, then the Track buttons). It is not reachable over SysEx. The unit
  does have virtual buttons — an unknown button number is answered with
  error 02, "invalid button number" — and it accepts exactly its own
  eighteen (presses 0–13 and 16–19, releases the same numbers plus 96;
  holes at 14 and 15). The entire SQ-1 button table is refused, Enter/Save
  included. Among the eighteen no reliable gesture was found: the
  both-Track-buttons chord `(2,3)` hit once in roughly sixty attempts, and
  what it changed was the *pile* — the layering gesture of manual 3-5, not
  the status gesture of 3-6 — and the timing sweep found no join gap that
  works (0.005 s to 0.030 s, five attempts each, zero complete round-trips;
  the 0.30 s hold variant likewise). Single presses are inert as a toggle,
  and CC7 is a one-way latch (`CC7_ONE_WAY`). `docs/BUTTON-MAP.md` has the
  whole record.

**And the protocol facts, restated plainly.** The all-dump dumps **stored
memory**; command 03 returns the **working preset** — the stored bytes when
no edit exists, the edited version once one does, whether the edit came from
a dump or from the panel. The pile is a compact ordered list with the
primary track first, and the unit compacts holes. Preset names are
left-aligned and space-padded. Track byte 6 (`0x80`) is write-protected.
The name bytes' mute bit (bit 7) is rewritten by the unit.

**What the button experiments did to the unit.** The blind presses walked
the unit's save dialog and a store completed: slots 2, 70 and 72 hold a
near-copy of Preset-00 (23 bytes each differ from the backup), slot 0
differs by two bytes, and the selection was left on Preset-02. The owner
restores from their own `.sqs` / `.syx` files; the run's backup of the
memory as it was at 20:35 that evening is in
`~/temp/sqr_backup/20261021-203542/`.

**Open questions.**

- The 21-byte trailing global block is decoded only as bytes; its field
  layout is undocumented, and the single fixture's values are not enough to
  map it. It is preserved verbatim. One byte of it drifted between the
  backup and a later read (dump index 17957, 0 → 2) in the same run in which
  the unit's selection moved from Preset-00 to Preset-02 — a coincidence
  worth a probe, not a meaning.
- MIDI status *EXT* (3) is spec-defined and now exercised by our own writes
  (it reads back exactly), but it is a one-way latch in the live map, so it
  is repaired rather than used as a switch.
- The ten 54-byte sequence blobs carry ten trailing bytes (`00 00 00 30 00
  00 00 06 80 e9`) identical in all ten; their meaning is unknown.
- No dump exercises BOTH/MIDI status, NONE/CHANNEL pressure, a layered pile
  beyond one primary track, or any pan other than SOUND.
- Storing a preset to a memory slot still needs the unit's ENTER, and
  **there is no SysEx path that does it** — probed and refuted above.
  Driving the front panel via virtual buttons was tried and abandoned: the
  unit accepts only its own eighteen buttons, no reliable gesture among them
  was found, and Enter/Save is refused outright (`docs/BUTTON-MAP.md`).
- The app's per-send status sentence still carries the withdrawn wording
  ("does not play incoming MIDI while that is open"). The measurement says
  the unit is briefly deaf and recovers by about 35 seconds; the sentence
  is to be reworded to say so.

## 12. The store-assist resolution (2026-10-22)

Today's H3 session with the owner at the panel changed the record that
§11 was written against: a send via the spec's three-step exchange is
**stored in the unit's currently selected slot's memory** — the panel's
ENTER/SAVE is not needed for a dump, there is no per-slot addressing
(address bytes 00/01 are rewritten to the selected slot's own values), the
name is never taken from a dump (the unit keeps its own name). The
2026-10-24 note that the effect number and track sound/channel bytes
were kept did **not** reproduce on 2026-10-25: a controlled send +
reselect stored the track sound word, the track channel byte, the
effect number and the effect parameters. Only the name and the
address/sequence bytes have never been seen to change; see
`docs/PRESET-FRAMING.md` §9.7. The
P10 measurement (2026-10-24) confirms the name is ignored — a slot's
own bytes sent back with the name changed to `TEST-10` read back as the
original `Preset-10` — and shows the side effect: the send zeroed the
per-track byte 9 of tracks 2–8 (`81 82 83 84 85 86 87` →
`80 80 80 80 80 80 80`; track 1's stayed `80`), because the firmware
recomputes those eight bytes from the live engine; see
`docs/PRESET-FRAMING.md` §9.7. The full record is in the same section,
including the display evidence
(*Edited Preset* right after the send; no asterisk after a Preset-01 round
trip, with the sentinel volume 99 at preset byte 34 still present), the
rewrites, and the acceptance flakiness (replica 1/10 post-navigation vs
`send_preset` 5/5 in the same window, byte-identical frames, cause
unknown — guard is `send_preset`'s `verify=True` read-back plus
`PresetMismatch`, wrapped by a bounded retry).

What this means:

- **Feature B (permanent per-track on/off, via store) is reachable
  cooperatively.** The owner selects the slot on the unit's front panel
  (program changes do not move this unit's selection); the app sends that
  slot's backed-up bytes — the pile with the track removed or restored —
  and the unit stores them into the selected slot. The send is verified
  byte for byte (`verify=True`) and a bounded retry wraps it; on success
  the slot holds the backed-up bytes, the unit keeps its own name, and a send + reselect stored the track
  sound, the track channel, the effect number and the effect parameters
  in the 2026-10-25 test. Flaky sends can still leave the inactive
  tracks' byte-9s at the engine's value (2026-10-24); the commit's
  verification compares the intended preset with stored memory and names
  any offset that did not stick.
- **Feature A (live on/off) remains front-panel only.** The live MIDI
  switch for a track is Select Sound, then the Track buttons; no SysEx
  gesture reaches it (`docs/BUTTON-MAP.md`). The app's `space` is a preset
  edit (the layer list), not a live switch, and it says so.

Evidence: `~/temp/tasks/H3*_result.json`; scripts `~/temp/tasks/h3*_*.py`;
ledger `~/temp/tasks/STATE.md` (H3 sections, incl. the open flakiness
question). The open item — investigate the dump-acceptance flakiness
(hand-rolled replica 1/10 vs `send_preset` 5/5, byte-identical frames) —
is tracked in `TODO.md`, not resolved here. Nothing beyond the measured
above is claimed; the failure cause is a hypothesis-free unknown.

## 13. The selection resolution (2026-10-23)

The firmware image settled what probing could only guess
(`~/temp/sqr_re/RE_sysex.md`, `RE_buttons.md`; OS 2.03 = this unit's own):

- **Program change is dead code for preset select.** The gate
  `$FFFFD6BA` (read at `$C0E78A`) has exactly one reference in the whole
  image and no writer; the power-up defaults table (`$C080DC`) clears it.
  The five-condition select path exists in the code but is unreachable on
  this unit.
- **The arrows 16–19 post to the sequencer task** (`$C0FE32`, message tag
  22 to `$FFFFFB66`), not the UI task — and they are inert for preset
  selection, measured (H4). The panel's real cursors are among 0–13
  (`docs/KEY-MAP.md`).
- **Virtual button 5 = "previous preset" (−1), 5/5 measured**, each step
  verified by the read-back's seqno byte and address bytes
  (P79→78→77→76→75). **Virtual button 7 = "next preset" (+1)**, measured
  P79→P00 with wraparound — the "+1 exists" correction of 2026-10-23:
  the firmware's main-screen action table (`$C0AA44`) holds `$C0B776`
  for key 5 and `$C0B770` for key 7, the two prev/next preset screen
  records (`$FFFFAD18`/`$FFFFAD14`). Any target is at most 40 presses
  away, and a reload (leave and return) is two presses.
  Held keys do not autorepeat over the virtual route (H4d).
- So the store assist now walks the selection itself (button 5/7 as the
  shorter way, verified reads, re-sync on a dropped press) and then
  sends — **the panel's selection step is gone from the flow**.
- The store's commit range (§12's model, corrected 2026-10-25): the
  commit copies offsets 32–151, and the selection-change path also
  commits the effect parameters (152–161). The name and the
  address/sequence bytes are the only fields never seen to change. The
  earlier claim that track sound words, track byte 8 and the effect
  number at 162 were kept did not reproduce; see
  `docs/PRESET-FRAMING.md` §9.7. The panel's ENTER/SAVE dialog did not
  store a sent effect parameter in the 2026-10-24 test (four virtual
  button-9 taps reverted `3a` to `38`).
- **Save dialog is not a reliable remote store (2026-10-24).** Four
  virtual button-9 (Enter/Save) taps at 1.2 s closed the dialog (a
  subsequent preset walk worked) but the stored P10 effect read back as
  the old `38` instead of the sent `3a`. The app therefore commits by
  re-selecting the slot, not by driving the save dialog. See
  `docs/BUTTON-MAP.md` and `docs/PRESET-FRAMING.md` §9.7.

- **Liveness (ear-verified, 2026-10-23, H10/H11/H12)**: the audio capture
  rig (`arecord -D hw:3,0`) turned out to be broken — it reported the same
  saturated level for audible and inaudible notes — so all RMS conclusions
  from H5/H6/H10's first run are void. The owner's ear on the same sends:
  **volume changes are live** (127 audible, 60 "a lot lower", 20 silent,
  each after the verified send and past the blackout); **the track status
  does not gate internal voices** (all eight set to *OFF* still played,
  before and after a panel reload), and **the pile does not gate either**.
  So: level-side parameters are heard live; the track arrangement is
  stored but not heard; the on/off remains panel-only (`$FFFFD718` is the
  audio gate, `docs/KEY-MAP.md` §3). The corrected liveness record is the
  §9.5–§9.7 material in `PRESET-FRAMING.md` (§9.8 there is now the Dump
  Everything Request, command 05).
  The owner's flow stays: edit → store (remote, verified) → **reload
  (remote: two presses, the app's "reload on unit" action)** → the
  changes take effect.

## 14. The sysex library (2026-11-27)

This section records why the library store, the `db-*` commands and the
library browser are shaped the way they are. It is deliberately about the
decisions: the API and every flag are listed in `README.md` §The sysex
library. All of this was established from the specification and the
sibling's run log, not from a new hardware measurement; the last paragraph
says what is still open.

**The fingerprint, and where the mask comes from.** `sound_digest` is
SHA-256 hex over the 204-byte sound record with the name field cleared;
`full_digest` is SHA-256 hex over the raw record. The cleared region is
`NAME_OFFSET … NAME_OFFSET + NAME_BYTES − 1` — bytes 177–190 on this
instrument, the fourteen bytes that pack sixteen 7-bit characters.
Nothing repeats 177 as a literal in the store: `NAME_MASK_START` and
`NAME_MASK_BYTES` are taken from `sq.messages.NAME_OFFSET` and
`NAME_BYTES`, with `NAME_CHARS * 7 == NAME_BYTES * 8` (112 bits) as the
cross-check, exactly as §3 established the encoding. `sq.presets` is the
other side of the comparison, not a source for this mask: a preset name is
sixteen separate bytes with a bit-7 decoration, a different layout, so
borrowing its shape here would clear the wrong bytes. Clearing the name
means a rename does not change the fingerprint — a "100% duplicate" is
sound content identical with the name ignored — while `full_digest` still
sees the name. A short or over-long record is refused like the import
path does; nothing is truncated. The mask and both digests are pinned by
round-trip tests, including a walk over every bit of the masked region.

**There is no per-sound FX tier here, and the tier column is reserved.**
On the sibling's Alesis the second tier existed because the program record
carries "Sound effect level"/"Sound effect bus" bits; the Ensoniq sound
record does not. Effects live in presets (`sq.presets`' effect block), and
this store does not hold presets in v1. `SyxMatch.tier` is therefore always
`"full"`, and `tier` is written to the schema but unused. This is not a
missing feature to invent: a later volatile-field tier can occupy the
existing column without backfilling the table, the migration the sibling
had to do. For the same reason v1 holds sounds only: `kind` stays
`"sound"`, and a later `kind = "preset"` (168 bytes, sequence blob,
alert/ACK handshake) needs no schema change. Non-sound kinds leave the
name and digest columns empty.

**Preview is an edit-buffer load, not a store write.** `l` sends the
record through `SqBridge.send_sound_current` — a type-02 Single Sound Dump
with no preceding program change — into the Edit Sound buffer, the same
primitive the single-import preview uses. Nothing is stored and no slot is
selected; `read_current_sound` reads the buffer back and comparison is
exact, with a mismatch reported as the list of differing offsets (or as
"no read-back" / a length difference). The SQ-R's possible byte rewrites on
load are *not* established here (last paragraph), so exact comparison is
kept rather than a tolerance nobody has measured. Auto-play, when `p` is
on, calls `audition_notes` only after a verified read-back; note-offs and
CC 123 are sent in a `finally`. The gate is checked on the main thread
before the worker exists, and the worker is MIDI-only and holds the
exchange; a locked gate refuses the explicit preview loudly and skips
auto-preview quietly, with the `a` toggle reporting the gate state once.

**Duplicate tiers and policies.** Matches are grouped by `sound_digest`;
the tier a hit carries is `full` in v1. `discard` deletes the duplicate
row; when a survivor is named the merge takes the best rating and either
favourite, fills tags and note from the discarded row only where the
survivor has none, and takes the earliest `imported_at`. Tag lists are
never concatenated. In a duplicate group the best row is the highest
rating, then favourite, then earliest first-seen, then lowest id — a total
order, so two runs agree. The CLI policies are bypass (`--no-dupe-check`:
no check, no warnings), auto-discard (`--discard`: skip a `full` hit
silently), and the default: keep the record but print one warning line per
hit, naming the matched row id, name and tier, and noting when the names
differ. The TUI asks per hit instead. Names are never mutated: a `#n`
suffix is computed by `display_names` at render time only, and only when a
name occurs more than once among the rows shown; the real name is what is
stored and what reaches the unit. `active` is a soft hide, not a delete.

**Duck-typed store coercion and name-based screen comparisons.** The
browser accepts a store, a path or `None` and coerces by surface —
`callable(getattr(value, "list_records", None))` — by the same discipline
the app already uses to inject favourites. It does not `isinstance` against
its own class, and it never calls `str()` on something not provably a
path: the sibling once created a SQLite file named after an object's
`repr`. TUI tests assert screen identity with `type(screen).__name__`
rather than imported class identity, and patch through the importing
module's binding (`monkeypatch.setattr(library.mod, ...)`), not through a
fresh import — on the sibling a mid-suite `sys.modules` eviction made a
patch land on the wrong module and the test pass vacuously. The lessons
cost nothing here and are kept as rules.

**Hardware verification ran 2026-11-27.** The unit answered on
`ESI M4U eX` (send `72:1`, receive `72:0`, device byte 10 — printed as
"base channel 11" via `channel + 1`). The protocol ran in order. Full
backup first: `/home/lentferj/temp/sqr_backup/everything_20261127-151417.syx`
(68,627 bytes) plus `carda_sounds_…`/`cardb_sounds_…` and
`preset_labels_…` in the same directory. Reads: `db-capture` inserted
80 sounds into a throwaway db with 3 duplicate warnings, and
`db-dedupe` independently reported the same 3 groups, all
`full (100% duplicate)`; `db-list` shows the centred names as stored.
Writes: the non-permanent `db-send --sound 1=5` reported FAILED
read-back, exactly as the `SoundBankWrite` docstring predicts — a
type-02 dump lands in the edit buffer and the stored slot is unchanged;
a fresh capture proved slot 5 byte-identical to the pre-send backup, so
the failure is the verification model, not damage. **The edit-buffer
load is byte-for-byte exact: 204/204 bytes read back identical, so the
SQ-R Plus rewrites nothing on edit-buffer load** and the preview's
exact comparison is measured, not assumed.
`db-send --sound 1=5 --store-permanently` (the SAVE SOUND path)
verified ok by slot read-back, one `audition_notes` phrase (C4-G4-C5)
played and released with note-offs and CC 123 in the `finally`, and
slot 5 was restored from the backup with `store_sound_slots`
(`verified=True`, empty diff), the post-restore bank read byte-identical
to the backup. The library is hardware-verified; no open item remains
from the protocol.

