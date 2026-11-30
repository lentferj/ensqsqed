# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The codec's name decode against the names the legacy path produced.

The shared library asks the codec for a record's name; the local store has
always derived that name as ``sound_name(record).rstrip()``. These tests pin
the delegation, the rstrip-only cleanup (leading centring spaces stay), the
refusal of an undeclared kind, and -- once -- a row inserted through the
legacy store so the parity is anchored to the code it replaces rather than
to a second copy of its logic.

Every name here is invented.
"""

from __future__ import annotations

import pytest

from sq import messages as m
from sq.codec import EnsCodec
from sq.syxdb import SyxLibrary

#: A normal name, one with deliberate leading centring, one with trailing
#: padding, and one that fills the field exactly.
NAMES = (
    "Invented Pad",
    "  Lead Bell",
    "Glass Harp   ",
    "Sixteen Chars XY",
)


def _named(name: str) -> bytes:
    """A zeroed sound record carrying ``name``, encoded as every reader does."""
    record = bytearray(m.SOUND_BYTES)
    m.encode_name(record, name)
    return bytes(record)


@pytest.mark.parametrize("name", NAMES)
def test_a_named_record_decodes_to_its_name(name: str) -> None:
    """The codec cuts the trailing padding and nothing else."""
    assert EnsCodec().name(_named(name), "sound") == name.rstrip()


def test_leading_centring_spaces_stay() -> None:
    """The instrument's centring is the instrument's; only padding goes."""
    assert EnsCodec().name(_named("  Lead Bell"), "sound") == "  Lead Bell"


def test_trailing_spaces_are_stripped() -> None:
    """A short name arrives padded, and the codec cuts the padding."""
    assert EnsCodec().name(_named("Glass Harp"), "sound") == "Glass Harp"


def test_the_declared_width_is_the_messages_width() -> None:
    """The kind's width is sq.messages' constant, not a copied 204."""
    spec = EnsCodec.kinds["sound"]
    assert spec.name == "sound"
    assert spec.record_bytes == m.SOUND_BYTES


def test_an_unknown_kind_names_the_known_ones() -> None:
    """A kind the codec does not declare is refused, naming the known kinds."""
    with pytest.raises(ValueError, match=r"sound"):
        EnsCodec().name(_named("Invented Pad"), "preset")


def test_the_legacy_store_stores_the_same_name() -> None:
    """A row the legacy store wrote carries exactly the codec's name.

    This is the end-to-end half: the old store derives and stores the name by
    its own path, and that stored string must be what the codec produces.
    """
    record = _named("  Centred Bell")
    with SyxLibrary(":memory:") as store:
        record_id = store.insert_record(
            record,
            source_kind="syx",
            source_path="invented.syx",
            source_slot=None,
            source_label="the codec name tests",
        )
        stored = store.get(record_id)
    assert stored is not None
    assert stored.name == EnsCodec().name(record, "sound")
