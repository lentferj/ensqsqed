# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
"""Decoder for SoundQuest ``.sqs`` files.

The container walk (IFF ``LIST``/``FORM``, SysEx stream extraction, frame
splitting, checksum verdicts, the MidiQuest-native refusal) is
:mod:`vinsynlib.sysex`'s now, one copy for the family.  What stays here is
the instrument-level decoding of a bank's payload into the 80 sound slots
the ENSONIQ uses, plus the public :class:`Bank` shape and
:func:`read_sqs` entry point the rest of the program depends on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import vinsynlib.sysex
from sq import messages as m

__all__ = ["Bank", "read_sqs", "is_sqs_path"]

_SLOTS = 80
_PACKED = m.SOUND_BYTES_PACKED  # 408
_FRAME = 415


@dataclass(frozen=True)
class Bank:
    """One decoded bank from an ``.sqs`` file."""

    label: str
    kind: str
    slots: Tuple[Optional[bytes], ...]  # exactly 80; None for empty


def is_sqs_path(path: str) -> bool:
    """Whether ``path`` names an ``.sqs`` file (case-insensitive)."""
    return str(path).lower().endswith(".sqs")


def _decode_all_sounds(body: bytes) -> Optional[Bank]:
    packet = m.parse(body[:32647])
    if packet is None or not packet.is_all_sounds or not packet.size_is_right:
        raise ValueError("invalid all-sounds SysEx frame in .sqs BODY")
    payload = packet.payload
    if len(payload) != _SLOTS * _PACKED:
        raise ValueError("invalid all-sounds payload size in .sqs BODY")
    slots: List[Optional[bytes]] = [None] * _SLOTS
    decoded_any = False
    for index in range(_SLOTS):
        chunk = payload[index * _PACKED : (index + 1) * _PACKED]
        if all(byte == 0 for byte in chunk):
            continue
        slots[index] = m.from_nibbles(chunk)
        decoded_any = True
    if not decoded_any:
        return None
    return Bank(label="", kind="", slots=tuple(slots))


def _decode_single_sounds(body: bytes, block_count: int) -> Optional[Bank]:
    if len(body) == 416:
        blocks = [body[:_FRAME]]
    else:
        blocks = [body[i * _FRAME : (i + 1) * _FRAME] for i in range(block_count)]
    if any(len(block) != _FRAME for block in blocks):
        raise ValueError("truncated single-sound block in .sqs BODY")
    slots: List[Optional[bytes]] = [None] * _SLOTS
    decoded_any = False
    for index, block in enumerate(blocks):
        if all(byte == 0 for byte in block):
            continue
        packet = m.parse(block)
        if packet is None or not packet.is_single_sound or not packet.size_is_right:
            raise ValueError("invalid single-sound SysEx frame in .sqs BODY")
        slots[index] = m.from_nibbles(packet.payload)
        decoded_any = True
    if not decoded_any:
        return None
    return Bank(label="", kind="", slots=tuple(slots))


def _decode_body(body: bytes) -> Optional[Bank]:
    size = len(body)
    if size == 32648:
        if body[:3] != b"\xf0\x0f\x06":
            # SoundQuest-native all-sounds body: its records do not match
            # the instrument's SysEx layout, so it is deliberately ignored
            # rather than guessed at. The library now exposes every raw
            # body, including this one, when a file also carries a body it
            # can decode -- without the guard the native bytes would reach
            # ``m.parse`` and raise instead of being skipped as before.
            return None
        return _decode_all_sounds(body)
    if size == 33200:
        return _decode_single_sounds(body, 80)
    if size == 8300:
        return _decode_single_sounds(body, 20)
    if size == 416:
        return _decode_single_sounds(body, 1)
    # Unknown BODY variant (including an empty or native-only bank the
    # library already collapsed to b""): skip.
    return None


def read_sqs(path: str) -> List[Bank]:
    """Read an ``.sqs`` file and return its decoded banks in file order.

    The container is :mod:`vinsynlib.sysex`'s.  A file whose every banked
    body is MidiQuest-native data is refused by the library as
    :class:`vinsynlib.sysex.SqsUnsupported`; the legacy reader here
    treated such a file as carrying no sounds, so it degrades to an empty
    list rather than raising -- the observable behaviour the callers and
    tests were built on (no fabricated sounds, no crash).  Structural
    container errors (empty file, missing ``LIST``, truncated chunk, ...)
    are *not* swallowed: they propagate as the library's ``ValueError``.
    A missing file propagates as ``FileNotFoundError`` (the library does
    not flatten it into a parse error).
    """
    try:
        sqs_file = vinsynlib.sysex.read_sqs(path)
    except vinsynlib.sysex.SqsUnsupported:
        # Native-only body (or bodies): degrade to "no sounds", matching the
        # legacy reader.  SqsUnsupported subclasses ValueError, so this arm
        # must precede any generic ValueError handling -- and we do not add
        # such handling here, so structural errors propagate untouched.
        return []

    banks: List[Bank] = []
    # Prefer the raw BODY contents the library now exposes: a body here is an
    # ENSONIQ fixed-slot dump (80/20/1 slots of 415 bytes) rather than a
    # concatenated SysEx stream, so the stream-extracted ``banks`` would
    # collapse slot positions and lose empty-slot structure.  Fall back to
    # ``banks`` only when no raw bodies are available (listed dialect).
    payloads = sqs_file.bodies if sqs_file.bodies else sqs_file.banks
    for payload in payloads:
        bank = _decode_body(payload)
        if bank is not None:
            banks.append(bank)
    return banks
