"""Stand-ins for the streams that have not landed yet. SPDX-License-Identifier: GPL-3.0-or-later

    fake_runner     for studio.jobs.api                                  (stream B)   amendments 3, 4, 8
    fake_providers  for studio.providers.api, studio.settings.api, keys  (stream C)   amendments 1, 6, 7, 8
    fake_setup      for studio.setup.api                                 (stream D)   amendments 2, 5, 8

Each fake is the executable form of its interface in docs/contracts/AMENDMENTS.md: the same names, the same
arguments, the same signals. Its tests (studio/core/tests/test_fake_*.py) are the checks the real `api` must
also pass. Each fake's docstring lists what is the fake's own and is not in the real api.

All three need PySide6 and a QCoreApplication or QApplication: their signals are Qt signals, delivered in the
UI thread, and no call waits (amendment 8).

Rule for swapping one out (WORKSTREAMS.md, "Integration points"): the consuming stream changes its own import
from the fake to the real `api`. The fake is not edited to become the real thing.

Everything a fake shows a person is marked as made up, so a fake can never be mistaken for a real result.
"""
