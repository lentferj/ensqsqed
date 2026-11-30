# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# ensqsqed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.

"""The codec that answers the shared library's questions about SQ records.

:mod:`vinsynlib.syxdb` owns what a duplicate is, where the rows live, how an
import treats a hit and how a fingerprint is computed. What it cannot own is
what a byte *means*: the record's width, the seven-bit packing of a name and
the region a rename is allowed to touch are facts about this instrument, and
they belong to the project that reads it. This module is that answer for the
SQ-R's sound record, so the shared store can be the store without learning
the SQ-1 protocol.

Nothing here repeats a number :mod:`sq.messages` already owns. The width is
its ``SOUND_BYTES``, and the name is decoded by the same ``sound_name`` the
device path and the importer use, so a correction to the packed layout is
automatically the library's truth too. That single-truth rule is why this
class delegates rather than re-deriving, and why the mask (once it lands)
will be built from ``NAME_OFFSET`` and ``NAME_BYTES`` rather than from the
specification's printed offsets.

One kind exists today, ``sound``, matching the local store's single kind.
Presets are a different record and become a new entry in ``kinds`` when
their reader exists -- never a new column in the shared schema.
"""

from __future__ import annotations

from sq import messages as m
from vinsynlib.syxdb import KindSpec, Mask, RecordCodec

__all__ = ["EnsCodec"]


class EnsCodec(RecordCodec):
    """The SQ-R's record shapes, as the shared store needs them.

    The kind table is the codec's own constant, not per-instance state; the
    library reads it at codec level too.
    """

    kinds = {
        "sound": KindSpec(
            name="sound",
            # The constant, not the printed 204: sq.messages is the single
            # truth about the width, and KindSpec refuses anything else.
            record_bytes=m.SOUND_BYTES,
            help=f"a {m.SOUND_BYTES}-byte Ensoniq SQ sound record",
        ),
    }

    def name(self, record: bytes, kind: str) -> str:
        """The instrument's name for one record, with the padding cut.

        The decoding is :func:`sq.messages.sound_name`'s, the one the device
        path and the importer share, so a record this store accepted always
        decodes here too. Only the trailing spaces go: the instrument centres
        a short name with spaces and that centring is how it looks on its
        display, so cutting the leading side would be this program's opinion
        rather than the instrument's -- exactly the split the legacy store
        made. An undeclared kind is refused rather than guessed at, and
        ``sound_name`` refuses a record too short to reach the name field.
        """
        if kind not in self.kinds:
            raise ValueError(
                f"unknown record kind {kind!r}; "
                f"known kinds: {', '.join(sorted(self.kinds))}"
            )
        return m.sound_name(record).rstrip()

    def sound_mask(self, kind: str) -> Mask:
        """Bits two records may differ in and still be the same sound.

        The whole name field is the only region a rename touches, so it is
        the only region the mask clears: a record renamed on the unit then
        fingerprints as the sound it already was, while every other byte
        still counts and a real edit is still a new sound. The run is built
        from :mod:`sq.messages`' ``NAME_OFFSET`` and ``NAME_BYTES``, never
        from the specification's printed offsets, so the mask moves with
        the layout constant that decodes and encodes the name. An
        undeclared kind is refused exactly as :meth:`name` refuses it.
        """
        if kind not in self.kinds:
            raise ValueError(
                f"unknown record kind {kind!r}; "
                f"known kinds: {', '.join(sorted(self.kinds))}"
            )
        return Mask((m.NAME_OFFSET * 8, m.NAME_BYTES * 8))
