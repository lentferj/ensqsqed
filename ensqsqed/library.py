# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The library browser: the shared screen, re-exported under this name.

The implementation lives in :mod:`ensqsqed.syxdbui` (which constructs
:mod:`vinsynlib.ui.library`'s :class:`LibraryScreen`); this module keeps
the historical import path alive for callers and tests.
"""

from __future__ import annotations

from ensqsqed.syxdbui import LibraryScreen, build_library_screen

__all__ = ["LibraryScreen", "build_library_screen"]
