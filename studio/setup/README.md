Stream D owns this folder.

The Studio UI calls `studio.setup.api` under amendments 5 and 8 in `docs/contracts/AMENDMENTS.md`.
Connect to `signals()` before calling `install()`. Progress, pack changes, and completion arrive on the UI thread.

`work.py` handles downloads, checks, unpacking, and receipts. Pause and cancel take effect at worker checkpoints.
An in-flight network read or archive unpack can delay either. Partial downloads stay on disk for the next attempt.

A new Windows lacks some root certificates that Python needs. When a site's certificate is refused, `certificates.py`
has Windows check the site once, which adds the missing root, and Python then tries again with every check on.

`load_check.py` runs after the parts arrive. It starts each one once in a child process, with the environment a job's
engines get, and says in one sentence which one does not work (amendment 12). After a
block by Windows it tries once more by itself, and **Check again** repeats it. `refusals.py` holds how a block or a
missing Windows file is recognised and what the person is told.

Blender's `python.exe` needs Microsoft's runtime files beside it, and a new Windows has none. The Blender pack's
`"copy"` in `packs.json` puts them there from `blender.crt`. An older download without them shows as damaged, and
fetching it again unpacks the archive that is already on the disk.
