# Contract: the project folder (version 1)

One video = one project = one folder. The folder is the person's: it sits where they can see it, it can be
copied to another computer, and nothing in it is hidden in a database.

The layout below is chosen so that the existing engines read and write it **with no change to them**. Where the
engines force a name, it says "engine rule" and gives the file that was read to know it.

## 1. Where projects live
- Default: `Documents\Studio\<Project name>\` (Windows) and `~/Documents/Studio/<Project name>/` (Mac).
  The person can pick another folder in Settings.
- Big working files do NOT live here. Depth frames, check frames and models stay in the app's data folder
  (ARCHITECTURE.md). Reason: a 12 minute take makes 22,000 depth frames, and Documents is often synced by
  OneDrive or iCloud (the engines already keep them out for this reason: make_edit.py, qa_edit.py).
- Windows path limit: the app refuses a project whose folder path is over 100 characters or whose stem (below)
  is over 40. Reason: agent_edit.py stops when its longest file would pass 255 characters.

## 2. Layout
```
<Project>/
  project.json                 the project file (section 3). Written only by the app's UI process
  project.json.bak             the copy before the last write
  <stem>.txt                   the script. Absent for "just talk" and for a video brought in from elsewhere
  takes/
    <stem>_take_01.mp4 ...     recordings (never overwritten; a rejected one is renamed ..._BAD)
    takes_log.csv              the Teleprompter's take log, if it recorded here
    voice_profile.json         the Sound check's settings for these takes, if any
    cam2/<same name>.mp4 .json second camera and its marked seconds, if any
    air/<same name>.wav        second microphone, if any
    <any name>.mp4             a video brought in from elsewhere (no _take_NN in its name)
  edit_v001/  edit_v002/ ...   one folder per build. This is the engines' "edit folder"
  edit_v003_r0/ _r1/ _r1_dropped/   rounds of the fix loop (the engine names them)
  finished/                    THE finished files, one per platform (section 6)
    _previous/                 what a finished file replaced, with the time in its name
  jobs/<job id>/               job.json, events.log, engine.log (CONTRACT_jobs.md)
  editor_settings.json         made by the app for the engines before each job. Never holds a key
  ai_use.json                  what was sent to an AI for this video, and what it cost
  house_rules.md               optional: what the person has already decided, for the reviewers
  WATCH/                       written by the fix loop engine. The app does not show it (section 6)
```

Engine rules behind this layout (all verified by reading the code):
| Rule | Where it comes from |
|---|---|
| The edit folder's parent is the project: `editor_settings.json` is read from the edit folder's parent | review_run.py, broll_find.py, music_find.py |
| ... and from the takes folder's parent | agent_edit.py |
| The script is `<takes' parent>\<stem>.txt`, stem = the take's file name without `_take_NN` | plan_edit.py |
| No script file: the captions come from speech and are kept as `<edit>\<take>_transcript.txt` | plan_edit.py |
| A file with no `_take_NN` in its name is "a finished recording from somewhere else": no look unless named, no microphone settings, lip sync left alone | make_edit.py |
| Second camera is `takes\cam2\<same name>.mp4` (+ `.json` with `spans`) | plan_edit.py |
| `voice_profile.json` beside the take switches the voice clean-up on | make_edit.py |
| Fix loop rounds are `<base>_r0`, `_r1`, a rejected one `_dropped`; a second run uses `<base>_2` | agent_edit.py |
| `WATCH` is made in the edit folder's parent, files named `<ver> WIDE (YouTube) - <take>.mp4` where `<ver>` is the folder name without `edit_` | make_edit.py, agent_edit.py |
| Review rounds are `<edit>\review\round_N` | review_run.py |

So: **edit folders are named `edit_vNNN` and sit directly in the project folder.** Not in a sub-folder: that
would move `editor_settings.json` and `WATCH` out of the project.

`<stem>` is made by the app from the project name: letters, digits, `_` and `-` only, 40 at most. It is stored in
project.json and never changes after the first take, because the take files carry it.

## 3. project.json
UTF-8, no byte-order mark, two-space indent. Written to `project.json.tmp`, flushed, then swapped in; the old
one becomes `project.json.bak`. Paths inside are **relative to the project folder, with forward slashes**, so the
folder can move between computers and systems.

```json
{
  "schema": 1,
  "app_version": "0.1.0",
  "id": "b3c1d7e2-...",
  "name": "Gettysburg Address",
  "stem": "Gettysburg_Address",
  "created": "2026-12-19T15:04:00Z",
  "modified": "2026-12-19T16:40:12Z",
  "state": "edited",
  "script": "Gettysburg_Address.txt",
  "source": "teleprompter",
  "takes": [
    {"file": "takes/Gettysburg_Address_take_03.mp4", "seconds": 98.2, "flag": "", "added": "2026-12-19T15:20:00Z"}
  ],
  "chosen_take": "takes/Gettysburg_Address_take_03.mp4",
  "options": {"shapes": ["16x9", "9x16"], "look": "none", "noisy_room": false, "cuts": [], "pickups": [], "voice": null},
  "edits": [
    {
      "folder": "edit_v001", "made": "2026-12-19T15:31:00Z", "job": "20261219-153100-make",
      "status": "done",
      "take": "takes/Gettysburg_Address_take_03.mp4",
      "options": {"shapes": ["16x9", "9x16"], "look": "none"},
      "videos": {
        "16x9": {"file": "edit_v001/Gettysburg_Address_take_03_16x9.mp4", "check": "PASS", "fails": 0, "warns": 2},
        "9x16": {"file": "edit_v001/Gettysburg_Address_take_03_9x16.mp4", "check": "PASS", "fails": 0, "warns": 1}
      },
      "variants": {"16x9": ["plain"], "9x16": ["plain"]},
      "reviews": [],
      "from": null
    }
  ],
  "kept_edit": "edit_v001",
  "reviewed": null,
  "finished": {
    "16x9": {"file": "finished/YouTube - Gettysburg Address.mp4", "captions": "finished/YouTube - Gettysburg Address.srt",
             "from": "edit_v001/Gettysburg_Address_take_03_16x9.mp4", "sha1": "…", "made": "2026-12-19T16:40:12Z"},
    "9x16": null
  },
  "last_job": {"id": "20261219-153100-make", "kind": "make_video", "status": "done"}
}
```

Field notes:
- `schema`: a whole number. The app opens any older schema and upgrades it in memory; it refuses a newer one
  with "this project was made by a newer Studio" and changes nothing.
- `source`: `teleprompter` or `outside`. It is passed to make_edit.py as `--source`, so the answer does not
  depend on the file name alone.
- `options.look`: `none`, a look's name, or `style:<name>` (make_edit.py accepts all three: `--no-grade`,
  `--look <file>`, `--look style:<name>`).
- `edits[].status`: `running`, `done`, `failed`, `cancelled`, `interrupted`, `dropped` (a fix round the engine
  rejected), `imported`.
- `edits[].from`: the edit a fix-loop build started from, or null.
- `edits[].variants`: which later versions exist for a shape: `plain`, `broll`, `music`, `broll_music`.
- `reviewed`: null, or `{"how": "check_read" | "ai_review", "round": "edit_v001/review/round_1", "at": "..."}`.
- Unknown fields are kept when the file is written back. A later version of the app may add fields.

Nothing in project.json is a secret, and nothing in it is needed by an engine. If it is lost, the app rebuilds
it from the folder (section 5): the folder is the truth, the file is the index plus the person's choices.

## 4. States
The state is **worked out from facts**, each time the project is opened and after every job. The stored value is
only for the project list.

| State | True when |
|---|---|
| `draft` | no usable take: `takes/` is empty or every take is flagged BAD |
| `recorded` | at least one usable take, and no kept edit |
| `edited` | `kept_edit` names a folder whose status is `done` and whose videos and `_QA.json` files exist |
| `reviewed` | `edited`, and `reviewed` is set for the kept edit: the person pressed "I have looked at what the check found", or an AI review round has `findings.json` and every word-changing item in it has an answer in `decisions.json` |
| `ready` | `reviewed`, and for every wanted shape `finished` names a file that exists and whose `from` is the kept edit's newest accepted variant |

A state can go back. A new kept edit clears `reviewed` and `finished` falls to "out of date" (the files stay; the
room says "this is from an earlier edit"). A failing check does not block `ready`: the person decides, and the
room shows the failures beside the button.

## 5. How today's Take Editor outputs map in
The app never renames or moves an engine's files. It records where they are.

| Today | In the project | Who writes it |
|---|---|---|
| `<takes>\..\edit\` (one folder, overwritten by "make it again") | `edit_vNNN\`, a new one per build, passed to make_edit.py as `--out` | engine |
| `<take>_edit.json` (the shot list; hand-editable) | the same file, in the build's folder. `edits[].folder` finds it | plan_edit.py |
| `<take>.srt`, `<take>_notes.txt`, `<take>_transcript.txt` | same | plan_edit.py, take_srt.py |
| `<take>_16x9.mp4` + `.srt` + `.blend`, `<take>_9x16.mp4` + `.blend` | same; listed under `edits[].videos` | edit_take.py |
| `<video>_QA.txt`, `_QA.jpg`, `_QA.json` | same; the verdict and counts are copied into `edits[].videos` from `_QA.json` (`fails`, `warns`, `results`) | qa_edit.py |
| `<take>_graded_<look>.mp4` (+ `.json` stamp), `_cam2_graded_`, `_pickupN_graded_` | same (working files, not shown) | make_edit.py |
| `_build\<take>\` (frames, audio16k.wav, face.json, words.json, source check) and `_build\<take>_log.txt` | same (working files). The log is linked from the job's "what happened" | engines |
| Fix loop rounds `edit_auto_r0`, `_r1`, `_r1_dropped`, `agent_state.json`, `agent_log.json` | `edit_vNNN_rK` (the app passes `--out <project>\edit_vNNN`). Each round is one `edits[]` entry with `from`; a dropped one has status `dropped`. The kept one is read from `agent_log.json` field `final` | agent_edit.py |
| `<edit>\review\round_N\` (facts.json, briefs, PASTE files, evidence, findings_<expert>.json, findings.json, REVIEW.md, review_log.json, decisions.json) | same; each round is listed under `edits[].reviews` with its counts | review_packet.py, review_run.py; `decisions.json` by the app |
| `<edit>\broll\` (PASTE_broll.md, moments.json, broll.json, thumbs, approved.json, media) and `<video>_broll.mp4`, `_broll.srt`, `_broll_check.jpg`, `BROLL_CREDITS.txt` | same; adds `broll` to `variants` | broll_find.py, broll_apply.py; `moments.json` and `approved.json` by the app |
| `<edit>\music\` (PASTE_music.md, reply.json, music.json, approved.json) and `<video>_music.mp4` or `<video>_broll_music.mp4`, `MUSIC_CREDITS.txt`, `DESCRIPTION_CREDITS.txt` | same; adds `music` or `broll_music` | music_find.py, music_apply.py; the reply file and `approved.json` by the app |
| `<edit>\handoff\` | same (Phase 1 does not offer the hand-off) | export_timeline.py |
| `WATCH\` | left where the engine puts it, not shown. `finished\` replaces its purpose | make_edit.py (switched off with `--no-watch`), agent_edit.py (cannot be switched off) |
| `editor_settings.json` in the editor folder or beside the takes folder | a file the app writes in the project folder before each job (CONTRACT_settings_providers.md) | the app |
| `window_options.txt` in the edit folder | not written. `edits[].options` holds the same facts | the app |
| `%LOCALAPPDATA%\Teleprompter\depth`, `%LOCALAPPDATA%\TakeEditor\work` | the app's data folder, by environment variable | engines |

### Opening a folder made by the old tools
"Open a folder" on, say, `Documents\Teleprompter\Gettysburg_Address\` (script, `takes\`, `edit\`, `edit_auto_r1\`,
`WATCH\`): the app adds `project.json` and nothing else. Every folder that holds a `*_16x9.mp4` or `*_9x16.mp4`
is listed as an edit with status `imported`, under its own name. None is "kept" until the person picks one.

### Rebuilding a lost project.json
Scan: the `.txt` at the top gives the stem and script; `takes\*` gives the takes; each `edit_v*` folder gives an
edit (status `done` if it has a video and a `_QA.json`, else `interrupted`); `finished\*` gives the finished
files. Choices that lived only in the file (kept edit, reviewed) are asked again.

## 6. The rule for "the one finished file per platform"
The problem it fixes: today a finished build leaves about ten kinds of file and the person cannot tell which to
upload.

1. `finished\` holds **at most one video per shape**, with a name that says where it goes:
   - wide: `YouTube - <Project name>.mp4`, with `YouTube - <Project name>.srt` beside it (upload as subtitles)
   - tall: `Shorts, Reels, TikTok - <Project name>.mp4` (captions are burned in)
   - `Credits to paste in the description.txt`, only when pictures or music need a credit
2. Only the app writes there, and only when the person presses "This is the one" on a video in the kept edit.
   It is a **copy** (written to a temporary name, then swapped in). The engine's own file stays where it is.
3. The source is the newest version the person accepted for that shape, in this order:
   `<video>_broll_music.mp4`, `<video>_music.mp4`, `<video>_broll.mp4`, `<video>.mp4`. After a pictures or music
   job the room asks "Use this version?"; the answer decides.
4. Replacing moves the old file to `finished\_previous\` with the time in its name. The app never deletes a
   video. The person can clear `_previous` themselves.
5. Every "Open the finished video" and "Show me the file" button in the app points at `finished\` and nowhere
   else. Build folders are reached only through "Earlier versions".
6. Phase 1 has two shapes, so two files. Export presets per platform, each with its rules checked, are build
   list item 22 (Phase 5); they will add files here under the same rule.

## 7. Thin adapters this contract needs (and no engine change)
1. The job host passes the right folders and flags (`--out`, `--source`, `--no-watch`, `--look` or `--no-grade`).
2. The app writes `editor_settings.json` into the project before a job.
3. The app, not a PowerShell window, writes `broll\approved.json`, `music\approved.json` and
   `review\round_N\decisions.json`, in exactly the shapes the engines read (CONTRACT_jobs.md, section 6).
4. The app copies into `finished\`.

## 8. Not verified
- Whether the tall video always has an `.srt` beside it (the wide one does; music_find.py looks for both).
- The full contents of a review round folder: read from the READ ME and from review_run.py, not from
  review_packet.py line by line.
- A new folder per build repeats the face track and the speech timing each time (minutes). Copying those
  working files forward from the last build would save that; agent_edit.py does a version of it between rounds.
  Whether a copied cache gives exactly the same result as a fresh one has not been tested, so Phase 1 does not
  do it. Stream F measures the cost; it is a Phase 3 item if it hurts.
- Opening a project on the other system (made on Windows, opened on a Mac): paths in project.json are relative,
  but the graded picture's stamp holds the take's absolute path (make_edit.py), so the look is applied again
  on the other system, and the `.blend` files may hold absolute paths too (not read).
