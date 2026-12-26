# The edit description, version 2

> For people who work on the code. To use the app, see the [README](../README.md).

One account of an edit that every part of the Studio reads: the video, the check, the review, the hand-off and later
the podcast. Nobody works out cuts, times or captions a second time from other files.

There are two files for each edit, both inside its folder:

| File | What it is | Written by |
|---|---|---|
| `<take>_edit.json` | **the plan**: what was decided, in seconds of the take. One for all shapes | `plan_edit.py`, and the review's join changes |
| `_build/<take>_<shape>_segs.json` | **the description**: what was placed, in frames and samples. One for each shape | `edit_take.py`, last of all, when voice and captions are final |

`studio/jobs/timeline.py` reads a description of version 1 or 2, checks it, and turns times back and forth. Studio code
uses it instead of reading the file itself. Engine scripts cannot import the Studio; they read the same fields.

`edit_take.py --no-render` writes the whole description without making the video. The checks before rendering use that.

## Times
- **Take seconds**: seconds in the main recording. Everything a person or a review asks for is stored this way.
- **Edit frames**: whole numbers from 0, at `rate`. All picture placement. A piece covers `rec` up to, not including, `rec + n`.
- **Source frames**: whole numbers from 0 in the piece's own file, at its own `src_fps`.
- **Samples**: whole numbers from 0 at 48,000 a second. All sound placement. The sound of the edit has
  `round(total_frames * 48000 / rate)` samples. A cut never changes the length: overlaps borrow sound from beyond the cut.
- `rate` is exact: `[30000, 1001]`, never 29.97.

## The description
All fields of version 1 stay with the same meaning (`fps`, `frame`, `parts`, `segs`, `soft`, `voice`, `voice_raw`, `start`,
`total`, `notes`). `plan` may be null when no plan file was given. Version 2 adds:

| Field | Meaning |
|---|---|
| `version` | 2 |
| `shape` | "16x9" or "9x16" |
| `rate` | [numerator, denominator] |
| `total_frames` | frames in the edit |
| `plan` | `{"file", "sha256"}` of the plan it was made from |
| `inputs` | `[{"path", "size", "mtime_ns"}]`, every recording used, main take first |
| `parts[].id` | "p000", "p001", ... in order |
| `parts[].soft` | `null`, or the dissolve into this piece: `{"n", "src", "graded", "in", "src_fps", "scale", "cx", "cy", "W", "H"}`: the old picture that lies under its first `n` frames |
| `parts[].color` | `null`, or `{"gain": [r, g, b], "gamma": g}` put on this piece's picture |
| `sound.pieces` | in order: `{"kind": "take" or "pick", "src", "s0", "s1", "at", "n", "gain_db", "eq", "lead", "tail"}`. `s0`, `s1`: seconds in the file. `at`, `n`: samples. `lead`, `tail`: samples borrowed beyond the piece for the overlap at each end (0 = a plain fade) |
| `sound.voice_final` | the voice that is in the video. The same file as `voice`, after every correction |
| `sound.voice_kind` | "made", "cleaned", "polished" or "given" |
| `captions` | `{"cues": [{"t0", "t1", "lines", "take"}], "burned": true or false}`. `t0`, `t1`: seconds in the edit. `take`: take second of its first word. The same words in both shapes; only line breaks may differ |
| `vignette` | `null` or `[amount, feather]` |
| `fade_out` | frames of the closing fade, 0 for none |
| `rendered` | true once the video file was made from it |

## The words: `_build/<take>/words.json`, version 2
Old fields stay. `version` is 2, and each word may have:
- `sure`: 0 to 1, how well the sound supports this word at this time. Missing means not measured.
- `cut_ok`: false when no cut may be placed on this word's edges without the person listening first.
- `edge_ok`: `[start, end]`, true where a cut may be placed on that edge. False too beside speech that is in no caption. Words inside a phrase touch, so most have `cut_ok`
  false; a phrase may be cut when its first word's start and its last word's end are both good.
- `from`: "aligned", "heard" or "script" (script = nothing was heard there; its time is only a guess).

`repeats`: `[{"t0", "t1", "text", "kind": "restart" or "repeat", "sure", "cut_ok"}]`. `t0` and `t1` are ready points to cut at. They are shown to the person. Only the clear
restarts the engine already removed before may still be cut without asking.

`timing`: "aligned" (times from the sound itself) or "heard" (from the recogniser), and `timing_note`, a sentence for the
person when the better way could not be used.

`_build/<take>/voice.json`: `{"spans": [[t0, t1], ...], "by": "silero" or "level"}`, where someone speaks, in take seconds.

## The plan's own additions
- `shots[].lag`: the second camera's lag for this shot, when the two clocks run apart. Without it, `cam2.lag` holds.
- `join_look`: how each join was judged: cut, dissolve, punch (closer or wider) or left. `join` still means a dissolve.
- `one_size`: true when the picture keeps one size from start to end, as the person chose. Missing otherwise.
- `pickups[].match`: what brings a pickup to the take. `color` is a gain on the picture as stored, `color_linear` the same on
  linear light, for `grade_take.py --gain`. `poor` and `not_measured` say what does not match and what is not known.

`cuts_now.json` in a version's folder: the cuts after a review, a list of "t0-t1" in take seconds. A later version starts from it.

## Problems
The check before rendering and the check of the finished video say what they found in the same form:

`{"code", "level": "FAIL" or "WARN" or "INFO", "shape", "t0", "t1", "text", "measured", "data", "by": "predicted" or "final"}`

`t0`, `t1`: edit seconds, or null. `code` is one of: `dead_air`, `short_shot`, `jump`, `lip_sync`, `camera_light`, `black`,
`pickup_level`, `pickup_color`, `caption_time`, `caption_fit`, `caption_words`, `head_edge`, `loudness`, `clipping`,
`missing_frames`, `other`. `data.paper_only`: true of the finished video, but its own check cannot show it.
What could not be measured is said, in `not_measured: [{"code", "why"}]`. It is never a pass.

`qa_predict.py` writes `_build/<take>_<shape>_predicted.json`: `{"version": 1, "problems": [...], "not_measured": [...]}`.
`qa_edit.py` adds the same two lists to `<video>_QA.json`.

## Repairs
`repair.py --problems <file> [<file> ...] --plan <plan> --segs <description> --state <file> --out <file>` decides, without changing anything:
`{"version": 1, "args": {...}, "fixed": [{"code", "text", "t"}], "left": [{"code", "text", "t", "why"}], "keys": [...]}`.
`args` are options of `make_edit.py`, whole values that replace earlier ones: `cut`, `no_pause_cut`, `join`, `shot_fix`,
`late_add`, `pick_gain`, `cam2_lift`, `look_tweak`. `state` holds the args in force, `look` (the style's sliders) and `refused`: the `keys`
of repairs that were tried and were no better. A repair never touches a spoken word.
A repair is tried on the description first and kept only if it leaves fewer problems. The finished video is repaired at most once.
The edit folder's `fixes.json` keeps the outcome for the person: `{"fixed": [...], "left": [...], "yours": [...]}`. `fixed` holds only what the
finished video's check confirmed, with `how`. A row with `shape` was seen in that one video only. `yours` are lines said twice, with `t0` and `t1` in take seconds: cut only when the person picks them.
