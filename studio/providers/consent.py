"""The consent gate. SPDX-License-Identifier: GPL-3.0-or-later

CONTRACT_settings_providers.md section 6: nothing is sent without a yes; a yes belongs to one job; it is never
remembered, never read from a setting and never written to a file. This table lives in memory only. Every
provider's complete() asks it, and so does the relay, so with no yes there is no route out.
"""
import threading


class Consent:
    def __init__(self):
        self._yes, self._lock = set(), threading.Lock()

    def allow(self, job_id):
        """The person said yes to this one job."""
        if not job_id: raise ValueError("a yes belongs to one job")
        with self._lock: self._yes.add(job_id)

    def end(self, job_id):
        """The job is over (or the person took the yes back)."""
        with self._lock: self._yes.discard(job_id)

    def holds(self, job_id):
        with self._lock: return job_id in self._yes

    def clear(self):
        with self._lock: self._yes.clear()
