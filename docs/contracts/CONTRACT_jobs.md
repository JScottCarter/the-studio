# Contract: jobs (protocol version 1)

A job is one piece of long work: make the video, check it, fix it, review it, add pictures, add music.
The window never runs an engine. It starts a **job host**, and the two talk in lines of text.

```
UI process (job runner)  <-- lines -->  job host (adapter)  -->  engine (unchanged)  -->  Blender
```

The trial proved `STEP`, `RESULT`, `DONE`, `FAILED` with a real engine and a window that stayed alive
(trial\shared\CONTRACT.md, trial\a_pyside\app.py). Those four lines are kept exactly. The rest is added.

## 1. Starting a job
The runner writes `<project>/jobs/<job id>/job.json` and starts:

```
"<PY>" -u -m studio.jobs.host "<project>/jobs/<job id>/job.json"
```

`<job id>` is `YYYYMMDD-HHMMSS-<kind>`. job.json:
```json
{"protocol": 1, "id": "20261219-153100-make", "kind": "make_video",
 "project": "C:/Users/x/Documents/Studio/Gettysburg Address",
 "params": {"take": "takes/Gettysburg_Address_take_03.mp4", "out": "edit_v002", "shapes": ["16x9", "9x16"],
            "look": "none", "source": "teleprompter", "noisy_room": false},
 "tools": {"python": "...", "engines": "...", "blender": "...", "ffmpeg": null, "engine_site": "...",
           "hf_home": "...", "depth": "...", "cache": "..."},
 "ai": {"provider": "none", "relay_url": null, "relay_token": null, "model": null},
 "status": "running", "pid": 0, "started": "2026-12-19T15:31:00Z"}
```
The runner fills `tools` from the setup layer and `ai` from the provider layer. A key is never in this file:
`relay_token` is a random word that is good for this one job on this one computer.

One job runs at a time in Phase 1. A second request is refused with "busy", not queued.

## 2. Lines from the host to the runner (standard output)
UTF-8, one line each, 8,000 characters at most, first word in capitals. The runner ignores a first word it does
not know (and logs it), so a newer host can talk to an older window.

| Line | Meaning | Window shows |
|---|---|---|
| `HELLO 1 <job id>` | first line: protocol version and the job | nothing |
| `STEP <n>/<total> <text>` | step n of total has started. `total` may change during a job (an upright take drops the wide video) | bar at n/total, the text |
| `SUB <n>/<total> <text>` | progress inside the current step. `total` 0 means "not known": a moving bar | second, thin bar; the text |
| `ETA <seconds>` | the host's estimate of the time left for the whole job. `-1` = not known | "about 6 minutes left" |
| `NOTE <info|warn> <text>` | something worth keeping for "what happened" | a list under the bar; `warn` stays visible at the end |
| `ASK <id> <one line of JSON>` | a question. The job waits for `ANSWER` | a panel with the question (section 4) |
| `ARTIFACT <role> <path>` | a file the person may want. Roles: `video_16x9`, `video_9x16`, `captions`, `check_report`, `check_sheet`, `review_notes`, `credits`, `log` | buttons at the end |
| `RESULT <one line of JSON>` | the outcome as data. Once, before `DONE` | values in the finished panel |
| `ALIVE` | every 5 seconds, always | nothing. 30 seconds without one: "not answering" and a Stop button |
| `DONE` | finished and good | green |
| `FAILED <reason>` | finished and not good. One plain sentence | red, the sentence, "Show the details" |
| `CANCELLED` | stopped because the person asked | grey, "Stopped. Nothing of yours was changed." |

Exactly one of `DONE`, `FAILED`, `CANCELLED` ends a job. Exit code: 0 with `DONE`, 1 with `FAILED`, 2 with
`CANCELLED`. If the host ends with no final line, the runner reports `FAILED the job stopped without a result`
(as the trial did).

## 3. Lines from the runner to the host (standard input)
| Line | Meaning |
|---|---|
| `ANSWER <id> <value>` | the answer to `ASK <id>`. For a yes or no question the value is `yes` or `no` |
| `CANCEL` | stop now |

Standard input closing means the window is gone: the host treats it as `CANCEL`.

## 4. Asking the person
```
ASK q1 {"kind":"send","title":"Send this to your AI?","to":"Claude, through your Claude Code sign-in","what":["the captions","the check's measurements","12 small still pictures of the video"],"not_sent":["the video","the sound"],"most_tokens":41000,"most_cost_usd":0.31,"cost_basis":"price list of 2026-12-01","default":"no"}
```
| `kind` | Use | Answer |
|---|---|---|
| `send` | before anything goes to an AI or an outside service. Fields: `to`, `what`, `not_sent`, `most_tokens`, `most_cost_usd` (or null), `cost_basis`, `also` (other places it goes, such as "the search words go to Wikimedia Commons") | `yes` / `no` |
| `confirm` | a plain yes or no about the work itself | `yes` / `no` |
| `choose` | pick one of `options` (`[{"id","label"}]`) | an option id |

Rules:
- No answer is `no`. A closed window is `no`. There is no "always yes" in Phase 1: the question is asked every
  time (today's rule in agent_edit.py: a settings file is never a yes).
- A `send` question is built by the host from the provider layer's estimate and the engine's own printed
  figures. The engine's raw "will send to http://127.0.0.1..." sentence is never shown.
- The answer is written to `events.log` with the time. On `yes`, the runner tells the relay to accept this job's
  token (CONTRACT_settings_providers.md). Before that the relay refuses it.

## 5. Cancel, and what is left behind
1. Runner writes `CANCEL`.
2. Host kills the engine and every process under it, writes `CANCELLED.txt` into the build folder, prints
   `CANCELLED`, exits 2.
3. If the host has not ended after 5 seconds, the runner kills the host's process tree.
   Windows: the host is started inside a Job Object set to kill on close (the trial's kill test used
   `taskkill /T /F`, which is the fallback). Mac: the host is its own process group; `SIGTERM`, then `SIGKILL`.
4. The runner sets `jobs/<id>/job.json` status to `cancelled`. The project file is not touched: it still points
   at the last good edit. The half-made folder stays, marked, and is listed under "Earlier versions" as stopped.

The same holds when the app itself dies: the host sees its input close (and on Windows the Job Object ends it).

## 6. What a job leaves on disk
`<project>/jobs/<job id>/`:
- `job.json`: the request, then `status` (`running`, `done`, `failed`, `cancelled`, `interrupted`), `ended`, `reason`.
- `events.log`: every protocol line in both directions, each with a time.
- `engine.log`: everything the engine printed, both of its output streams, unchanged.

Files the **app** writes for an engine to read, in the engine's own shape (verified against the PowerShell
windows that write them today):
- `<edit>/broll/approved.json`: `{"approved_at": "YYYY-MM-DD HH:mm", "video": <broll.json's "video">, "approved": [{"t0", "t1", "line", "show", "candidate": <the candidate object from broll.json, whole>}]}` (broll_window.ps1; read by broll_apply.py).
- `<edit>/music/approved.json`: `{"approved_at", "video": <music.json's "video">, "approved": [<the cue objects from music.json, whole>]}` (music_window.ps1; read by music_apply.py, which needs each cue's `file` and `track`).
- `<edit>/review/round_N/decisions.json`: `{"decided": "YYYY-MM-DD HH:mm", "decisions": [{"key": "<action type>@<t0 with one decimal>", "answer": "yes"|"no", "ask": "<the sentence shown>", "action": <the finding's action, whole>}]}` (review_decide.ps1; read by agent_edit.py).
- `<edit>/broll/moments.json`: the AI's reply as a JSON object with a `moments` list (read by broll_find.py `--search-only` with `json.load`, so it must be clean JSON, not a chat reply with text around it).

## 7. Time estimates
The engines print few. make_edit.py prints "(about N min)" for the look and "about a minute" for the first
evaluation; nothing during a render (it filters Blender's frame lines out). So:
- The host keeps `timings.json` in the app's data folder: for each step, seconds taken per minute of take, on
  this computer. `ETA` = the sum of the steps still to come, from that history.
- First run on a computer: the READ ME's figure, three minutes per minute of video with no look.
- `ETA` is sent at each `STEP` and every 30 seconds. It is labelled "about" in the window. It is never a promise.
- Inside a render there is no real progress to show in Phase 1: the thin bar moves without a number. Real
  progress needs the engine to pass Blender's frame lines through, which is an engine change and so not Phase 1.

## 8. The environment every engine gets
Set by the host. No engine is edited for these.

| Variable | Value | Why (verified in the code) |
|---|---|---|
| `TELEPROMPTER_BLENDER` | the Blender binary | every engine looks here first |
| `HF_HOME`, `HF_HUB_OFFLINE=1` | the models folder; never go online | engines set `HF_HOME` only when they find a `tts` folder, else they inherit ours |
| `TELEPROMPTER_DEPTH` | `<data>/cache/depth` | make_edit.py; without it and without `LOCALAPPDATA` the path would be relative |
| `LOCALAPPDATA` (Mac only) | `<data>/cache` | make_edit.py (fitted looks), qa_edit.py (work frames) |
| `PYTHONPATH` | the engine site | PyTorch, transformers, scipy live there |
| `PATH` | our Python's folder first | edit_take.py runs a program named `python` for voice_clean.py and voice_polish.py when it finds no `tts\.venv\Scripts\python.exe` |
| `PYTHONIOENCODING=utf-8`, `PYTHONUNBUFFERED=1` | | lines arrive whole and at once (TakeEditor.cs sets the first today) |
| `TAKEEDITOR_WINDOW=1` | | agent_edit.py then prints `AGENT ASK ...` and reads one line, instead of a typed prompt |
| `TAKEEDITOR_NO_DECIDE=1` | | agent_edit.py then never opens the PowerShell tick-box window |
| `STUDIO_ENGINE_PYTHON` | our Python | the new face detector's call sites (stream E) |
| `TAKEEDITOR_FFMPEG` | only when an ffmpeg was found | set to a missing file it stops the run (render_common.py), so it is left out otherwise |
| removed: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL`, `TELEPROMPTER_TTS` | | review_run.py reads the first four; no engine may reach an AI except through the relay |
| `OPENAI_API_KEY` (AI jobs only, after the removal above) | the job's relay token | review_run.py sends it as the bearer word; the relay checks it. It is not a real key |

`TELEPROMPTER_TTS` is left unset on purpose: with no `tts` folder found, the engines use our `HF_HOME` and our
`python`. The helper `run_fast.ps1` is used by make_edit.py only when the file exists beside it; in the app's
layout it does not, so plain Blender is run. No change needed.

## 9. Every engine entry point
`PY` = our Python. `E` = `<app>/engines/takeeditor`. All are run as `"PY" -u "E/<script>" ...` with the
environment above and the project folder as the working folder. Engine messages that end a run with a sentence
(`sys.exit("...")`) arrive on the error stream with exit code 1; the host reads both streams.

### 9.1 Make the video: `make_video` (on the Phase 1 gate)
```
PY -u E/make_edit.py "<take>" --out "<project>/edit_vNNN" --shapes 16x9,9x16 --no-watch --source teleprompter|outside
      [--no-grade | --look "<look file>" | --look style:<name>] [--deep-clean] [--cut a-b,...] [--pickup "t0-t1=<file>"] [--voice <wav>]
```
Steps the adapter counts before it starts: Evaluate, Plan, Look (only when a look is on), Render (one per shape),
Check (one per shape).

| Engine line (as printed) | Protocol line |
|---|---|
| `==== <take name>` | `HELLO` has been sent; nothing more |
| `SOURCE ...` (three possible lines) | `NOTE info` |
| `LOOK fitting the <style> style to this take (about a minute)...` | `STEP` Look, text "Fitting the look" |
| `EVALUATE looking at the recording as it came (about a minute)...` | `STEP 1/N Looking at your recording` |
| `EVALUATE good <text>` / `EVALUATE NOTE <text>` | `NOTE info` |
| `EVALUATE FIX  <text>` | `NOTE warn` |
| first `PLAN ...` line | `STEP 2/N Planning the cuts` |
| later `PLAN <text>` lines, e.g. `PLAN reading frames and audio...`, `PLAN finding your face in 197 frames...`, `PLAN timing the script's words (Whisper)...` | `SUB 0/0 <text>` |
| `PLAN warning: <text>` | `NOTE warn` |
| two-space lines after the plan (`   12.30- 24.80   12.5 s  wide    (...)`) | log only |
| `SHAPE this take is upright ...` | `NOTE warn`, and N goes down by two |
| `DEPTH finding depth ...`, `GRADE applying the look ...`, `GRADE reusing ...`, `FOCUS ...` | `STEP` Look on the first; `SUB 0/0 <text>` after |
| `EDIT 16x9...` / `EDIT 9x16...` | `STEP` Render: "Making the wide video" / "Making the tall video" |
| `EDIT shot ...`, `EDIT frames ...`, `EDIT sound ...` | log only (`EDIT sound: the recording clipped ...` is `NOTE warn`) |
| `EDIT wrote <file> <n> MB` | `ARTIFACT video_16x9|video_9x16 <file>` |
| any line holding ` not applied` | `NOTE warn` |
| `QA checking <file>...` | `STEP` Check: "Checking the wide video" / "the tall video" |
| `QA <name>: PASS|FAIL  (<f> fail, <w> warn)` and the `QA   <LEVEL>  <text>` lines under it | `NOTE warn` for each FAIL and WARN line; `ARTIFACT check_report` and `check_sheet` |
| `QA <file>: PASS|FAIL (read <path>)` | kept for `RESULT` |
| `CHECK THIS before you publish: <text>` | `NOTE warn` |
| `DONE <take> in <n> s  (log: <path>)` | `ARTIFACT log`, then `RESULT`, then `DONE` once the exit code is 0 |
| exit code not 0; last line `The edit stopped at the step '<step>'. What went wrong: <reason>. Details: <log>` | `FAILED <reason>` and `ARTIFACT log` |
| other first-moment refusals (`I cannot find that take: ...`, `There is no look named ...`, `Blender was not found ...`) | `FAILED <the sentence>` |

`RESULT` is built by the adapter from the files, not from printed text:
`{"edit": "edit_v002", "videos": {"16x9": {"file", "check": "PASS"|"FAIL", "fails", "warns", "report", "sheet"}, ...}, "warnings": [...], "seconds": n}`
(read from each `<video>_QA.json`: `fails`, `warns`, `results`).

Note: a check that FAILS does not fail the job. make_edit.py accepts exit code 2 from the check and carries on;
the job ends `DONE` with `"check": "FAIL"` in the result, and the room shows what failed.

### 9.2 The check on its own: `check`
```
PY -u E/qa_edit.py "<video.mp4>" [--plan "<edit>/<take>_edit.json"] [--out-dir <folder>]
```
It prints nothing until the end, then `QA <name>: PASS|FAIL  (f fail, w warn)` and one `QA   <LEVEL>  <text>`
line per finding. Exit 0 = no fail, **2 = the video has a fault (the job is still `DONE`)**, anything else with a
`QA ...` sentence on the error stream = `FAILED`.
Adapter: `STEP 1/1 Checking the video`, a moving `SUB`, then `NOTE` lines, `ARTIFACT`s, `RESULT` from `_QA.json`.

### 9.3 Fix it on this computer, no AI: `fix`
```
PY -u E/agent_edit.py "<take>" --out "<project>/edit_vNNN" [--from "<project>/<kept edit>"] --shapes 16x9,9x16
      --rounds <n> --ai off --ask -- <the make options the edit was built with>
```
| Engine line | Protocol line |
|---|---|
| `AGENT round 0: building <folder>` / `AGENT round 0 is the existing edit <folder>` | `STEP 1/(rounds+2) Building the starting edit` |
| `AGENT first check: f fault(s), w warning(s)` | `NOTE info` |
| `AGENT round <k>, trying: <what>` | `STEP (k+1)/... Trying a fix`, `SUB 0/0 <what>` |
| `AGENT round <k>, not done: <what> (<why>)` | `NOTE info` |
| `  GRADE ...`, `  EDIT wrote ...`, `  QA ...` (two spaces in front: the build inside a round) | `SUB 0/0 <text>` |
| `AGENT check after round <k>: ...`, `AGENT round <k> kept`, `AGENT round <k> dropped: ...` | `NOTE info` |
| `AGENT WARNING: ...` | `NOTE warn` |
| `AGENT nothing left that a computer can fix`, `AGENT stopped at <n> round(s) ...` | `NOTE info` |
| `AGENT building <shapes> of the kept round` | last `STEP`: "Making the other shape" |
| `AGENT done in <n> min: <final folder> (f fault(s), w warning(s)). Watch folder: <path>` | `RESULT` (kept folder from `agent_log.json`, field `final`), `DONE` |
| the `REVIEW of ...` text printed after it | `ARTIFACT review_notes` (the same text is in `WATCH`) |
| exit not 0, `AGENT the edit could not be made: <why>` | `FAILED <why>` |

### 9.4 Make it, fix it, then review it: `make_fix_review`
As 9.3 with `--ai openai_api --ai-url <relay>/v1 --ai-model <model> --ai-tier text|pictures [--ai-experts a,b]
--ai-rounds 1|2 --token-budget <n>`. The engine's AI is always "OpenAI-compatible at the relay", whatever the
person chose (CONTRACT_settings_providers.md).
| Engine line | Protocol line |
|---|---|
| `AGENT this run would use your AI. ...`, `AGENT   to: ...`, `AGENT   what: ...`, `AGENT   how much: ...` | read, not shown |
| `AGENT ASK send it when the time comes?` | `ASK q1 {"kind":"send",...}`. On `yes` the host writes `y` and a new line to the engine; on `no`, `n` |
| `AGENT no AI will be used in this run: nothing leaves this PC.` | `NOTE info` |
| `AGENT asking the experts (...)` | `STEP` "Your AI is reviewing the edit" |
| `  REVIEW <expert> ok|FAILED ...` | `SUB n/total <expert>` |
| `AGENT the review: a fix(es) the editor can make, b it cannot, c wait for your yes` | `NOTE info` |
| `AGENT <n> thing(s) wait for your yes (the window was not opened: test run)` | `RESULT` gets `"waiting_round": <folder>`; the room then shows the tick boxes and writes `decisions.json` |

### 9.5 Carry out a review's fixes: `apply_review`
```
PY -u E/agent_edit.py "<take>" --from "<edit>" --review "<edit>/review/round_N" --out "<project>/edit_vNNN" --ai off --ask -- <make options>
```
Run after the room has written `decisions.json`. Lines as 9.3.

### 9.6 Review the video (AI), changing nothing: `review`
Two passes of the same engine, so the estimate comes from the engine and no figure is copied into the adapter.
```
pass 1 (input closed):  PY -u E/review_run.py "<edit>" --provider openai_api --api-url <relay>/v1 --model <model>
                               --tier text|pictures [--experts a,b] --token-budget <n> [--take <name>] [--shape 16x9|9x16]
pass 2 (after a yes):   the same command with --yes
```
| Engine line | Protocol line |
|---|---|
| `PACKET <why>: checking the video first (a few minutes)...` | `STEP 1/3 Checking the video first` |
| `PACKET for the <role>: about ...`, `PACKET all six reviewers together: about <n> tokens ...`, `PACKET wrote <folder>` | `STEP 1/3 Putting the facts together`; figures kept |
| `REVIEW NOTE: this video was made ... before the editor was last changed ...` | `NOTE warn` |
| `REVIEW already answered, not sent again: <names>` | `NOTE info` |
| `REVIEW will send to ...: <k> reviewer(s), ..., about <w> words ... about <n> tokens ...`, `REVIEW also: ...`, `REVIEW what leaves this PC: ...` | figures kept for the question |
| pass 1 ends `REVIEW nothing sent` (exit 1). **Expected.** | `ASK q1 {"kind":"send",...}` built from the kept figures and the provider's estimate |
| pass 1 ends `REVIEW stopped, nothing was sent: this review would be about <n> tokens ... over the limit ...` | `FAILED` with a plain sentence and the way out (fewer reviewers, or text only) |
| answer `no` | `RESULT {"sent": false}`, `DONE` |
| pass 2: `REVIEW <expert>  ok  <s>s, <in> tokens in, <out> out` / `... FAILED: <error>` | `STEP 2/3 Your AI is reviewing`, `SUB n/total <expert>`; a failed expert is `NOTE warn` |
| `REVIEW <expert> <n> full-size frame(s) sent ...` | `NOTE info` |
| `REVIEW left out <n> finding(s) ...` | `NOTE info` |
| `REVIEW <n> finding(s) from <k> reviewer(s): a the editor can fix, b need your yes, c for a person to look at, d that software cannot fix...` | `STEP 3/3 Sorting what they found`; kept for `RESULT` |
| `REVIEW wrote <path>/REVIEW.md` | `ARTIFACT review_notes`, `RESULT` (counts read from `findings.json`), `DONE` |
| `REVIEW no reviewer gave a usable answer (...)` | `FAILED` |

Why not the engine's own window mode (`--gui`): that mode opens a PowerShell tick-box window when a finding
changes the words (review_run.py), which does not exist on a Mac. The two-pass route opens nothing.
Pass 2 reuses pass 1's round folder: review_run.py picks "the newest round while it is unfinished".

### 9.7 Add pictures, the research: `broll_find`
```
pass 1:  PY -u E/broll_find.py "<edit>" --video <video name> --ai manual [--with-credit]
         prints: BROLL nothing was sent. Paste <...>/PASTE_broll.md into any AI chat, ...      (exit 0)
host:    ASK send (the captions, about <n> words; also: "the search words go to Wikimedia Commons, the Library of
         Congress and NASA"). On yes: the text of PASTE_broll.md goes through the relay; the reply's JSON object is
         written to <edit>/broll/moments.json. A reply that is not the JSON object is asked for once more.
pass 2:  PY -u E/broll_find.py "<edit>" --video <video name> --ai manual --search-only [--with-credit]
```
`--ai manual` stays on pass 2: without `--ai`, broll_find.py reads `editor_settings.json` and stops when it names
"off" or an API provider, even for a search only.
| Engine line (pass 2) | Protocol line |
|---|---|
| `BROLL left out the moment at <t> s: <why>` | `NOTE info` |
| `BROLL the Library of Congress is refusing requests for now ...` | `NOTE warn` |
| `BROLL the search of <library> for "<q>" failed (...)` | `NOTE warn` |
| `BROLL <m:ss> to <m:ss>  "<what to show>": <n> picture(s)` | `SUB k/total <what to show>` |
| `BROLL <n> moment(s), <m> picture(s) to choose from. ...` and `BROLL wrote <path>/broll.json` | `RESULT {"list": "<edit>/broll/broll.json", "moments": n, "pictures": m}`, `DONE` |

The room then shows the list (it replaces broll_window.ps1) and writes `approved.json`.
With "No AI" the job is not offered. The engine's own switch-off messages are never reached because `--ai` is
always given.

### 9.8 Add pictures, the video: `broll_apply`
```
PY -u E/broll_apply.py "<edit>" [--corner left]
```
| Engine line | Protocol line |
|---|---|
| `BROLL downloading "<title>" from <library>` | `STEP 1/2 Fetching the pictures you chose`, `SUB k/n <title>` |
| `BROLL could not download it, ...`, `BROLL "<title>" is not a picture this PC can open ...`, `BROLL <title> is a film: ...` | `NOTE warn` |
| `BROLL laying <n> picture(s) into the video (...)...` | `STEP 2/2 Making the new video` |
| `BROLL wrote <file>` | `ARTIFACT video_16x9|video_9x16`, then `RESULT`, `DONE` |
| `BROLL credits: <file>` | `ARTIFACT credits` |
| `BROLL the video was not made. The reason is in <log>`, `BROLL nothing has been approved ...`, `BROLL no picture is approved ...`, `BROLL none of the approved pictures could be used ...` | `FAILED <sentence>` |

This engine finds the face through `track_face.ps1` inside Blender (broll_blender.py). Stream E changes that call.

### 9.9 Add music, the suggestions: `music_find`
```
pass 1:  PY -u E/music_find.py "<edit>" --video <video name> [--folder <music folder>] --ai manual
         prints: MUSIC refused <track>: <why> (one per refused track), then
                 MUSIC nothing was sent. Paste <...>/PASTE_music.md into any AI chat, ...       (exit 0)
host:    ASK send (the captions and the names, moods and lengths of the tracks; no sound). On yes the text of
         PASTE_music.md goes through the relay and the reply is saved to <edit>/music/reply_from_app.txt
pass 2:  PY -u E/music_find.py "<edit>" --video <video name> [--folder <music folder>] --ai manual --reply "<that file>"
```
| Engine line | Protocol line |
|---|---|
| `MUSIC refused <track>: <why>` | `NOTE warn` |
| `MUSIC there is no music folder yet (...)`, `MUSIC no track in <folder> can be used ...`, `MUSIC none of the tracks could be opened as sound.` | `FAILED <sentence>` |
| `MUSIC left out the suggestion at <t> s: <why>` | `NOTE info` |
| `MUSIC <m:ss> to <m:ss>  <track>, <n> dB under the voice: <why>` | `SUB 0/0 <track>` |
| `MUSIC <n> suggestion(s). ...` | `RESULT {"list": "<edit>/music/music.json", "suggestions": n}`, `DONE` |

Also `PY -u E/music_find.py --make-folder [--folder <f>]` (prints `MUSIC the folder is ready: <path>`): a one-line
job behind the Settings button "Make its folders".

### 9.10 Add music, the video: `music_apply`
```
PY -u E/music_apply.py "<edit>" [--on <video name>]
```
| Engine line | Protocol line |
|---|---|
| `MUSIC refused <track>: <why>` | `NOTE warn` |
| `MUSIC laying <n> piece(s) of music under <file> (...)...` | `STEP 1/1 Making the new video` |
| `MUSIC the finished sound is <l> LUFS, peak <p> dB` (may end `: LOUDER than the series' -14, turn the music down`) | `NOTE info`, or `warn` when it ends that way |
| `MUSIC wrote <file>` | `ARTIFACT video_...`, `RESULT`, `DONE` |
| `MUSIC credits: <file>` | `ARTIFACT credits` |
| `MUSIC the video was not made. The reason is in <log>`, `MUSIC nothing has been approved ...`, `MUSIC no approved track can be used ...` | `FAILED <sentence>` |

### 9.11 Entry points with no adapter in Phase 1
| Engine | Why not now |
|---|---|
| `broll_run.py`, `music_run.py` | they open the PowerShell list windows; the adapters above run the find and apply steps themselves |
| `review_packet.py make / check` | run by review_run.py; `check` (prints `CHECK <role> ok ...`, exit 2 when a findings file is not valid) is used by the tests |
| `export_timeline.py <edit> [--shape] [--raw] [--take]` (ends `EXPORT <n> shots, <s> s -> <folder>`) | the hand-off to another editor is not on the Phase 1 list. A one-step adapter when wanted |
| `ffmpeg_render.py`, `mlt_render.py` (lines `FFMPEG ...`, `MLT ...`) | alternative renderers; need ffmpeg or melt, which Phase 1 does not ship |
| `fit_look.py` | run by make_edit.py for `--look style:<name>` |
| `plan_edit.py`, `prep_take.py`, `take_srt.py`, `depth_take.py`, `focus_track.py`, `grade_take.py`, `edit_take.py`, `lip_sync.py`, `cam_sync.py` | steps inside make_edit.py; never started by the app |
| `edit_podcast.py`, `sound_check.py`, `voice_*.py`, `pause_trim.py`, `literal_words.py`, `audacity_ctl.py`, `grade_take.py --serve`, `tune_ui.py` | podcast, sound check and look tuning: Phase 2 and later |
| Teleprompter `recorder.ps1` | Windows-only camera and microphone helper. It is not a job: it stays open and answers one line per command (`init`, `start <path>`, `stop` -> `ok ...`). Replaced in Phase 2 by the app's own capture |
| Teleprompter `whisper_follow.py` | not a job: a helper that is fed microphone sound and prints `ready <device>`, `vad 1|0`, `level <0..1>`, `hyp <text>`. Phase 2 gives it its own small "stream helper" contract |

## 10. Testing an adapter with no engine
Each adapter has recorded engine output ("transcripts") in `tests/transcripts/<kind>/<case>.txt`: the real lines of
a real run, with exit code. `tests/fakes/fake_engine.py` replays one, line by line with pauses, and can be told
to stop for input at an ASK or to die halfway. An adapter is correct when, fed each transcript, it emits the
expected protocol lines (`<case>.expected.txt`). This is how four people work without a 3 minute render per test.

## 11. Not verified
- The exact wording of every engine line above was read from the code on Dec 19, 2026. The engines have no
  tests; a reworded print breaks an adapter silently. The transcripts in section 10 are the guard.
- The two-pass review (pass 1 ending "nothing sent" by design) has not been run.
- That `music_find.py --reply` and `broll_find.py --search-only` behave the same when the reply came through
  the relay as when a person pasted it.
- The Job Object on Windows and the process group on Mac killing Blender in every case (Blender started by an
  engine started by the host).
- Whether Blender's own frame lines could be passed through for real progress without changing make_edit.py.
