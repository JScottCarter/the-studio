Stream F owns this folder (the `<case>.txt` transcripts); stream B owns the `<case>.expected.txt` files beside them. Contract: CONTRACT_jobs.md section 10.

Each file holds the lines an engine prints. It starts with `#@ ` notes (what it is, where it came from, what was changed) and
ends with `EXIT <n>`, the engine's exit code. `tests/fakes/fake_engine.py` replays them.

# Written by hand (Dec 25, 2026)

No engine printed these, and no such recording exists. Every name, time and figure in them is invented. The real
runs that stood here were made from one person's private recording and were taken out before the first public version.

| File | What |
|---|---|
| `make_video/wide_no_look_pass.txt` | a whole make_edit.py run with no look and one shape; the check passes with a warning |
| `make_video/two_cameras_look_check_fail.txt` | a whole make_edit.py run with two cameras and a look; the check fails, and the job is still done, exit 0 |
| `review/six_reviewers.txt` | review_run.py with six reviewers |
| every `v2_*` | pictures and music, version 2, from the engine lines in `docs/PICTURES_AND_MUSIC.md` |

They hold the adapters to the wording, not to the engines. A `<case>.meta.json` beside each gives its command line. Replace
each with a recording of a public example once there is one.

# Recorded

| File | What |
|---|---|
| `make_video/missing_take_old_engine.txt` | make_edit.py on a take that is not there, exit 1, on an old engine (Dec 7): a traceback, not today's sentence. It is listed in `tests/reference/transcripts_legacy.txt`, because its command line was not kept |

# Good to know

- **Blender's own warnings are in standard output, not in the error stream.** The lines with two spaces after `EDIT 16x9...`
  (`  sc.frame_start, ...`) are Python warnings from inside Blender. make_edit.py reads each step's two streams as one and
  prints every line that starts with two spaces. So an adapter cannot tell them from the plan's shot lines by the stream; it
  has to go by where they stand (after `EDIT`).
- Placeholders (amendment 9): `<PROJECT>` is the folder that holds the script and the takes folder, `<BUILD>` the folder of
  the results, `<ENGINES>` is `engines/takeeditor`, `<USER>` the person's folder.
- A new transcript needs a `.meta.json` beside it: `tests/reference/test_transcript_meta.py` fails without one.
- Never record one from a private take: the lines tell how a person looks, sounds and speaks.
