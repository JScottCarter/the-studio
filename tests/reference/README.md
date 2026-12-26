Stream F owns this folder: the reference takes, their expected results and compare.py. Contract: WORKSTREAMS.md stream F.

# What is here

| File | What |
|---|---|
| `MANIFEST.json` | every reference take and golden result, and the five takes still wanted from the owner. Both lists are empty now. An entry holds what `test_reference_set.py` asks for: name, where the media lives, SHA-256, length, frame rate, what it is for |
| `refmedia.py` | finds the media folder (the variable `STUDIO_REFERENCE_MEDIA`, else `reference_media` beside the repository folder). A test that needs a file that is not there is SKIPPED with the reason |
| `record_run.py` | runs one engine command and records it: the command line, the environment, standard output and the error stream apart with a time stamp per line, the exit code, every file made. Refuses to start when Blender is already running |
| `make_transcript.py` | turns such a record into `tests/transcripts/<kind>/<case>.txt` and `<case>.meta.json`, with absolute paths replaced by placeholders |
| `compare.py` | compares two edit folders: same shots within one frame, same check verdicts, length within one frame, loudness within 0.5. Prints SAME, DIFFERENT or NOT COMPARED; exit code 0, 1 or 2 |
| `golden/<name>/` | the small files of each golden result (the plan, the check's numbers and report, the captions), paths replaced by placeholders. Enough for compare.py on a machine with no media. None is here now |
| `windows_only_allowed.txt` | every Windows-only call in `engines/` today (RISKS.md risk 6). A new one fails `test_engines_windows_only.py` |
| `transcripts_legacy.txt` | the transcripts with no command line. It may only get shorter |
| `test_*.py` | the tests for all of the above |

The big files are **not in git**. On the PC that has them they are in `Studio\reference_media\`:

    takes\<name>\<Script>.txt                    the script, beside the takes folder (where the engines look)
    takes\<name>\takes\<take>.mp4                the take
    golden\<name>\edit\                          the edit folder exactly as the engines left it
    golden\<name>\run\                           the record of the run (record_run.py)
    _work\                                       LOCALAPPDATA and TELEPROMPTER_DEPTH for engine runs, so the person's own cache is untouched

# Judging a build against the golden

    python tests/reference/compare.py tests/reference/golden/<name> <the new edit folder>

It needs only `<take>_edit.json` and `<video>_QA.json` from the new folder (and reads the two videos' lengths with
ffprobe when both are there and `--ffprobe` or `STUDIO_FFPROBE` names one). This is what stream E's face detector
and the Mac build are judged with: the new build makes the same take with the same flags (MANIFEST.json, `flags`).
The check's FAIL and WARN sentences must be the same word for word; a sentence that differs only in a number is
reported as such and still counts as different, for a person to read.

# Recording another golden

1. Look that no Blender is running. A render takes minutes and uses the graphics card.
2. `python tests/reference/record_run.py --record <media>/golden/<name>/run --refuse-if-running blender --set ... -- <the command>`
   with the environment of CONTRACT_jobs.md section 8 and `LOCALAPPDATA` and `TELEPROMPTER_DEPTH` pointed into
   `<media>/_work`. `run/command.txt` and the transcript's `.meta.json` keep the exact command.
3. `python tests/reference/make_transcript.py <run folder> tests/transcripts/<kind>/<case>.txt --what "..." --commit <engine commit> --replace "<folder>=<PLACEHOLDER>" ...`
4. Copy the plan, the check files and the captions into `golden/<name>/` with the paths replaced, and add the
   golden to MANIFEST.json.

# Not done, and not verified

- There is no reference take and no golden. The first ones came from a private recording and were taken out before the first
  public version. A golden shows how a person looks, sounds and speaks, so make one only from a take that is cleared
  for everybody. The five takes of WORKSTREAMS.md (the sample, no script, upright, two cameras, noisy room) wait for that.
- compare.py compares two folders. It does not yet build a take through the app's job host itself: that waits
  for stream B's host (`python -m studio.jobs.host job.json`).
- No timing exists for a PC without an NVIDIA card or for a Mac (RISKS.md risk 7).
- Whether two runs of the engines on the same take give the same check sentences every time was not measured.
