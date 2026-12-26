# PATCHES

Stream E owns this file. It lists, line by line, every change made to engines/takeeditor/ (WORKSTREAMS.md, stream E).

## Applied 19 December 2026

The seven changes below are applied to Take Editor e7a4e03. The five updated SHA-256 values
are recorded in takeeditor/HASHES.txt. The patch script and diff document the changes.

Two isolated Windows renders of the same recording, one with each detector, found a face in every sample and passed the
check. The shots matched exactly in timing, size and camera. The strict comparison returned DIFFERENT: the two
detectors disagreed about the headroom beside one cut. The lip sync readings were too weak to verify.
These results cover one speaker on Windows.

## Patch 1: the face detector call (7 lines in 5 files)

**Why.** `track_face.ps1` uses Windows' own face detector through PowerShell, so it cannot run on a Mac, and it
sits on the make-a-video path. `studio/faces/track_face.py` does the same job with YuNet through OpenCV: same two
arguments, same output file, same printed lines. Each call changes only the program and the script; the
arguments after them are untouched. Nothing else in any engine changes. `track_face.ps1` itself stays where it is,
unchanged.

**The program.** `os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable`. The job host sets
`STUDIO_ENGINE_PYTHON` to our Python (CONTRACT_jobs.md section 8). It matters in broll_blender.py, which runs
inside Blender, whose own Python has no OpenCV. The local launcher also uses a separate engine environment that can lack OpenCV.

**The script.** `os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py")`: from
`<app>/engines/takeeditor` to `<app>/studio/faces`. The installed layout must keep those two folders in that
relation (integration point I4).

**The old detector stays reachable.** With `STUDIO_FACE_DETECTOR=windows` in the environment, `track_face.py`
runs `engines/takeeditor/track_face.ps1` itself and passes its result through (Windows only). The patched lines
do not change for that: the golden comparison old-against-new is one build with the variable and one without.

| # | File | Line | Before | After |
|---|---|---|---|---|
| 1 | plan_edit.py | 148 | `    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"),` | `    run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),` |
| 2 | plan_edit.py | 221 | `        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"),` | `        run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),` |
| 3 | plan_edit.py | 448 | `        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"),` | `        run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"),` |
| 4 | qa_edit.py | 146 | `rf = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"), work, fj],` | `rf = subprocess.run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"), work, fj],` |
| 5 | fit_look.py | 96 | `    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "track_face.ps1"), pd, fj], capture_output=True, text=True)` | `    subprocess.run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"), pd, fj], capture_output=True, text=True)` |
| 6 | broll_apply.py | 105 | `           "work": os.path.join(bdir, "work"), "track_face": os.path.join(HERE, "track_face.ps1"), "render": not a.no_render}` | `           "work": os.path.join(bdir, "work"), "track_face": os.path.join(HERE, "..", "..", "studio", "faces", "track_face.py"), "render": not a.no_render}` |
| 7 | broll_blender.py | 36 | `    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", job["track_face"], d, fj], capture_output=True)` | `    subprocess.run([os.environ.get("STUDIO_ENGINE_PYTHON") or sys.executable, job["track_face"], d, fj], capture_output=True)` |

What each line is: 1 the take's face track; 2 the second camera's; 3 a pickup's; 4 the check's; 5 the look
fitter's; 6 the path the b-roll job carries; 7 the b-roll's call, inside Blender.

The architect counted seven lines. The real count is seven: a search of every engine file for `track_face` finds
these and three mentions in words (plan_edit.py line 8, focus_track.py line 5, READ ME.txt line 230), which are
left as they are.
In plan_edit.py each call runs over two lines; the second line holds the two arguments and does not change.

### The hashes after the patch (SHA-256, for HASHES.txt)

| File | Before | After the patch |
|---|---|---|
| plan_edit.py | `2ae80ca1409c...` | `fb88bfbac1dbd9c71a75d3f29920c0e36c7a5841d8a985ea167413d89f67e502` |
| qa_edit.py | `ff35112e5717...` | `baa7de9df0383da8ba40a9e9584d742aab1ab9f79d413db3c0b0f5295d44ad6e` |
| fit_look.py | `6a84b4b33446...` | `0ae7a42e64fc4b9baee0ce05057002f25697655099e74e43209fd0518d087e3d` |
| broll_apply.py | `93fe5b4884a1...` | `c37aa9f0b934bc49af6b74a9bf1601a455e9dab691cbcc2bb816f3c76d37718d` |
| broll_blender.py | `eefebbefaba8...` | `da8d9b8b3f4372cc12ac75b8a7cfa969cd5e0c8c9ad617d065a4b81c5121af5c` |

Initial check on a copy of the five files: the script and `patch -p1` both give these hashes,
only the seven lines differ, the files still parse as Python, and `--reverse` gives back the old bytes.

### What the patch changes besides the detector (known, small)

- **A message.** plan_edit.py's `run()` names a failed step by the fifth word of the command. That was
  `track_face.ps1`; with the shorter command it is the last word, the output file: "PLAN step failed: face.json".
  The detector's own last line ("FACE stopped: ...") follows it. Fixing the name would mean a line outside the seven.
- **Speed.** A recording of about two minutes (960 wide) takes a few seconds on a PC, the start of Python included.
- **Words left stale.** Comments that say "Windows' face detector" stay, because only the seven lines may change.
- **`PYTHONPATH`.** The host puts the engine site on `PYTHONPATH`, and `track_face.py` inherits it. If the engine
  site carries its own numpy, that numpy is the one OpenCV gets. Not tried here; to be looked at when the engine
  site exists (I4).

### What the new boxes do to the engines

Every place an engine reads the box. `studio/faces/threshold_impact.py` does the engines' own sums again with the old and the
new detector on the same frames. On one private recording no verdict of the check and no shot size changed; its figures
measure a person's face, so they are not kept here.

| Where | What reads the box | Compared |
|---|---|---|
| make_edit.py 229 | "the face already fills more than 42% of the height": no closer shots | yes |
| plan_edit.py 181-190 | a hand at the face (skin under the chin, 0.10 over the usual) | yes |
| plan_edit.py 713-718, edit_take.py 399-416 | each shot's face, and the enlargement made from it | yes; a shot can be framed slightly wider |
| plan_edit.py 246-247, 268-269, 282, 769-770 | second camera: lean-in stretches, skin and shirt colour match | no |
| plan_edit.py 741, qa_edit.py 185 | lip sync reads the mouth through the box, inside Blender | no |
| qa_edit.py 143-147 | face brightness: dark under 0.36, bright over 0.62 or 0.92 | yes; near a limit the moments listed can change |
| qa_edit.py 152-160 | sharpness around the eyes | yes |
| qa_edit.py 162, 298, 320 | headroom under 0.055 | yes |
| qa_edit.py 163, 312, 320 | the head fills the frame: over 0.66 (0.50 upright) | yes |
| qa_edit.py 304 | the recording itself cuts the head off | no |
| qa_edit.py 337 | a pickup's face size against the take's | no |
| qa_edit.py 573-577 | edit against source: over 0.72 and 1.5 times as large | yes |
| qa_edit.py 258, 350 | no face in a shot; a cut on a turned or hidden face | yes |
| fit_look.py 104-105 | exposure is set from the middle of the box | no |
| focus_track.py 59-60 | the depth at the middle of the face | no |
| broll_blender.py 43 | "the same shot": height within 0.88 to 1.14, centre within 6%, top within 8% | yes |
| broll_blender.py 84-86 | the speaker's circle is sized from the box height | follows the box |

It is one recording of one face: see studio/faces/README.md for what was not measured.

## Patch 2. Empty primary face track, 20 December 2026

In `plan_edit.py` lines 716-724, skip the median calculation when both the shot
and the nearest-frame fallback have no face samples. Use a wide shot anchored
at the center of the active picture with a nominal height of 30% for cropping.
Report the fallback in the plan log. Keep the detector output empty so QA and
sync measurement have no invented detections. The synthetic recording in
`tests/e2e/record_window.py --render` reproduced the previous NaN conversion.
The detector-only hash above remains historical. The combined SHA-256 is
`b175457cb29e91d7071e56bd2c4364223d19d6af54a45c198f308b999f20e095`.

## Patch 3. Playback loudness and shot transitions

In `qa_edit.py` the same-size cut check describes its dissolve exclusion. After
`_sf.facts`, use `snd.lufs` rounded to one decimal for overall playback loudness.
The mono mix remains useful for tone, gaps and relative sentence measurements.

In `review_packet.py` the shot loop reports `transition_in` from the exported
frame map, distinguishing a planned join when the map is unavailable. The picture
review prompt asks the reviewer to check that field. Before assembling `facts`,
prefer the same playback value from `snd` for cached QA files. No audio samples,
render parameters or existing reviews are changed. Updated SHA-256 values are
recorded in `takeeditor/HASHES.txt`.

## Patch 4. Exact frame rates, and total silence, 22 December 2026

**Why.** On clips from elsewhere the picture ran ahead of the sound: +144 ms at 144 s of a 29.97 clip, about +200 ms at
120 s of a 23.976 one with cuts. `edit_take.py` snapped cuts to the true rate but picked frames, and played them, at the
rate rounded to a whole number. That is 1 ms for each second of the TAKE (not of the edit), and at each cut the piece's
length was rounded once more, so joins moved too. Takes at exactly 24, 25 or 30 are unchanged.

Separately, stretches of digital silence put the measured room noise at -140 dB, so ordinary pauses counted as voice:
one clip got no cuts, and the check passed it with "longest pause 0.0 s".

New file `true_timing.py` (standard library, numpy only for the sound): `exact_rate`, `sound_range`, `picture_drift`.

| File | Change |
|---|---|
| edit_take.py | the scene, frame picking, captions, fade and `_segs.json` use the exact rate; a second camera and a pickup count frames at their own rate (`src_fps` in each part); the noise floor for the first and last word leaves out total silence |
| grade_take.py | the exact rate: Blender's own 23.976 is a hair off and the graded file came out at 24 |
| lip_sync.py, cam_sync.py | the true rate, so the measurement itself does not drift |
| qa_edit.py | the sound is mixed down at the true rate; total silence left out of the noise floor; new line: picture and sound keep step through the edit (warns over 70 ms, fails over 120 ms) |
| plan_edit.py | total silence left out of the noise floor in `voice_pauses`; those stretches are still pauses |
| prep_take.py | prints the rate with six decimals |
| ffmpeg_render.py, mlt_render.py, export_timeline.py | read the exact rate from `_segs.json` (they expected a whole number) |

`studio/jobs/grade_timing.py` loads `true_timing.py`, so a graded picture is counted by the same rule.
In plan_edit.py and qa_edit.py the import sits on an existing line, so Patch 1's line numbers still hold.
Not changed: `pause_trim.py`, `edit_podcast.py` and `review_packet.py` hold similar noise-floor sums.

## Patch 5. Words past the end of the sound, 23 December 2026

**Why.** A 176 s clip closes on 9 s of totally silent end card. Whisper filled it with some 60 "Thank you"s, four of
them at 195.65 s, and hung the real last "you." on its far side. The edit kept the end card and a wrong caption.

`true_timing.py` gains `without_muted_end` and `words_inside`. In `take_srt.py` the recogniser is no longer given a totally
silent end (samples within one step of 16-bit zero; half a second is kept), all three calls to it go through `hear`,
which drops words that start at or after the end of the sound and stops a word that runs over it, and no word's end
passes the end of the file. Muted stretches elsewhere are left alone: real words are sometimes timed inside them.

## Patch 6. A pickup or second camera at another frame rate, 23 December 2026

**Why.** Patch 4 counts such a clip's first frame at the clip's own rate, but `mlt_render.py` and `export_timeline.py` still
read it at the edit's: a 25 fps second camera beside a 29.97 take ran 0.8 s behind in the MLT video, and a pickup 98 s
into its file started 16 s early. The check looked at the main camera's pieces only and passed both.

`true_timing.py` gains `at_rate`; both programs use it for where a piece starts, and MLT for where a dissolve does. The hand-off's
XML names each file's own rate. Accounts without `src_fps` are read as before. `picture_drift` measures pickups and the second
camera too, each with its own rate, start and correction, and `qa_edit.py` warns when a video has no account to measure by.

Not changed: in the video Blender makes, a clip at another rate still plays one source frame for each frame shown, so it runs out of
step (0.2 s a second for 25 in 29.97). The check now fails such a video.

## Patch 7. Words only: licence, private details, contact address, 25 December 2026

**Why.** The code is about to be public. README.md still gave the old licence, against LICENSE, and some comments named the owner's
devices or quoted private words and recordings.

| File | Change |
|---|---|
| README.md | the licence is GPL-3.0-or-later |
| README.md, INSTALL.md | a line at the top sends people to the Studio |
| READ ME.txt, lip_sync.py, plan_edit.py | a webcam's make and model taken out of the text or comment |
| edit_take.py, take_srt.py | pieces of a real recording's words taken out of comments |
| make_edit.py, TakeEditor.cs | quotes taken out of comments |
| broll_find.py | the name it gives to picture libraries now holds the project's address, as Wikimedia asks |

Nothing else changes, and every line stays where Patch 1 lists it.

## Patch 8. Voice clean-up by name, and styles without a graphics driver, 25 December 2026

**Why.** The clean-up ran only when `voice_profile.json` lay beside the takes. The Teleprompter's sound check wrote it and
nothing in the Studio does, so recordings made in the Studio were never cleaned. Separately, `grade_take.py` never said what
draws a picture style. Blender's default is the graphics card, and with no working driver Blender crashes.

| File | Change |
|---|---|
| make_edit.py (2 lines), edit_take.py (1 line) | `STUDIO_VOICE_PROFILE`, when set, is the profile to use instead of the one beside the take. A name that is not there means no clean-up, except with `--deep-clean` |
| make_edit.py (1 line) | the clean-up's own report is printed too, not only kept in the log: the Studio can tell whether it ran |
| edit_take.py (1 new line) | `STUDIO_SOUND_PYTHON`, when set, is the Python that runs `voice_clean.py` instead of the `python` on PATH |
| edit_take.py (`MADE`) | `STUDIO_VOICE_TRACK`, when set, is a WAV as long as the take's own sound and in time with it. The cut voice is taken from it. The first and last word, the cuts, the captions and the timing still come from the take's own sound |
| voice_clean.py | with a profile: a voice over 7.5 minutes goes through in pieces, to need less memory, and a result that is silent is refused, so the edit keeps the voice as it was |
| grade_take.py | `STUDIO_STYLE_DEVICE=CPU` makes the processor draw the style |
| voice_master.py (new, ours) | the last loudness step: BS.1770 and a true-peak limiter, numpy only, in blocks. `voice_chain.limit` and `master` use it |
| voice_denoise.py (new, ours) | noise (DPDFNet) and echo (dereverb_room) with ONNX Runtime, as a program of its own |
| voice_chain.py | `room_echo` ("low", "likely", "severe", "uncertain") from the voice's swing, in `measure`; `tuned` corrects the tone once by its own result |
| voice_chain.py, voice_clean.py | sound is read and written in pieces and in 32 bits: an hour needs 2.4 GB instead of 5.1 GB, with the same result bit for bit |
| voice_clean.py | with a profile: `STUDIO_VOICE_TOOLS`, `STUDIO_VOICE_NOISE`, `STUDIO_VOICE_STRENGTH`, `STUDIO_VOICE_ECHO`, and `"auto": true` in the profile (the tone is chosen after the noise is out) |
| sound_check.py | the score and the advice use `room_echo`: an echo that could not be measured no longer counts as a dry room |
| sound_check.py | a program with functions, no longer one long script. The samples are cleaned as a take is (`voice_chain.quieter`, then the profile, then -14 LUFS), the tone is chosen from the cleaned voice, and the saved profiles hold no `"auto"`. A bad recording is left out by name (`left_out`), `--fixed-level`, `--desc` as JSON, a level that is not known, plain sentences, `SOUND` progress lines, work side by side in threads, and files that replace the older ones only when all are ready |
| voice_chain.py | `asked`, `networks`, `quieter`, `chosen`, `through` and `loud` came out of voice_clean.py unchanged in what they do, so both programs share them; `process` is `still` and then `shape`; digital silence inside a recording no longer counts as its room noise in `talking` |
| voice_blend.py | the delay is followed piece by piece as a straight line between the samples (50 ppm drift, an hour long, either polarity), the crossover goes lower for a mic that stops lower, levels are matched without the room noise and up to 40 dB apart, gaps in the second mic keep the first one's top end, and a second mic with too much room noise is refused. `info["why"]` says why |
| voice_chain.py, sound_check.py | a voice cut flat inside the microphone is noticed at any volume (`clipped`), a pure hum costs 2 points, and a microphone that went silent while another heard the voice is told and costs points |
| voice_blend.py | `blend(clear_at=)`: how clear the second mic must be, so that a whole take can get one decision |
| voice_master.py | the loudness is measured in smaller pieces: the same result, twice as fast |

With no variable set, the voice_*.py and sound_check.py changes and the extra report line remain. The Studio sets them in `studio/jobs/adapters/make_video.py` and `looks.py`.

## Patch 9. The edit, up to the methods agreed on 25 December 2026

**Why.** Everything the older programs could do comes into the first version, with better methods where the review of the
methods found one. What is written down between the programs is in `docs/EDIT_DESCRIPTION.md`; the jobs are in amendment 19.

| File | Change |
|---|---|
| align_words.py (new, ours) | times every word from the sound itself, says how sure each time is, and lists what was said twice |
| take_srt.py | uses it, and writes words.json version 2; the spacing of joined words is mended; captions break where the video is cut |
| models/silero_vad_16k.safetensors (new), voice_spans.py (new, ours) | where somebody speaks, run in numpy, beside the older measure of loudness |
| plan_edit.py | `--pauses`; pauses found by both measures; pickups matched to the take; joins chosen by how the two pictures differ; `not_measured` |
| cam_sync.py, lip_sync.py, true_timing.py | no frame is kept in memory; a reading that chance can make is not used; two clocks that run apart are followed; every shot can have its own lag |
| jump_look.py, pickup_match.py (new, ours) | how a cut will look; a pickup's color and loudness beside the take's |
| edit_take.py, render_common.py, mlt_render.py, export_timeline.py, ffmpeg_render.py | the exact rate of every file; the description written last; one hand-off folder for each program; `--copy-clips` |
| sound_join.py, voice_return.py (new, ours) | joins in the sound; a voice that comes back from another program is compared before it is used |
| qa_edit.py, qa_predict.py (new, ours) | the same measures, and the same form of a fault, before the video is made and after |
| repair.py (new, ours) | from a fault to a change of the options. It never cuts a spoken word |
| make_edit.py | `--fix`: faults are looked for on paper, mended there in at most four looks (a batch of repairs that does not help is tried again in halves), the video is made once, checked, and made at most once more. The finished one waits in `first_video` with a list of its files; `--put-back` brings it back after a stop. Every fault left is in `fixes.json` with its reason |
| literal_words.py | splits long sound without holding all of it |
| prep_take.py, lip_sync.py, edit_take.py | a recording's sound is read by ffmpeg, so it starts with the first picture and keeps the file's clock (`clock.txt` marks an analysis made this way; an older one is still read the old way): Blender also plays the coder's lead-in, about 20 ms. Blender keeps no old frames, which filled up to 8 GB |
| READ ME.txt | the hand-off's new options |

## Patch 10. Pictures and music, 25 December 2026

**Why.** The Teleprompter's Take Editor could add pictures and music. The Studio can too now, with an AI or without one.
The files, commands and lines are in `docs/PICTURES_AND_MUSIC.md`; the jobs are in amendment 20.

| File | Change |
|---|---|
| media_licences.json, media_licence.py (new, ours) | the exact list of licences, and the only place that decides on one. Before, a text that held the words "public domain" was enough |
| broll_find.py | rewritten: `--plan` and `--search` instead of `--search-only`; no AI is called from here; a failed library is a problem with a sentence; the Library of Congress is asked through its documented address at most ten times a minute; NASA pictures that name another owner are refused; the Internet Archive is gone (it only had films); `fetch_picture` reads the licence again |
| broll_find.py, again | a file that is sent on to another server is left out alone: the library stays in use, and the log names that server |
| broll_find.py, its pace | after an answer that took over a second, Commons is left alone for five seconds, as Wikimedia's robot policy asks |
| extras_common.py (new, ours) | what both last steps share: the edit's account, the check, the credits, what is up to date, the layers |
| broll_apply.py, broll_blender.py | rewritten: three layouts, a slow move, captions kept over the picture, only the pictures' stretches made again, the sound copied |
| music_find.py | the exact licences; tracks measured by loudness; a list without an AI |
| music_apply.py, music_mix.py (new, ours) | the level is set against the measured voice, the music dips where somebody speaks, one loudness step on the whole, the picture copied, a preview |
| broll_run.py, broll_window.ps1, music_run.py, music_window.ps1 | removed: the Studio's pages replace them. The old window's buttons "Add pictures" and "Add music" (TakeEditor.cs) no longer work; the Studio does not open that window |
| READ ME.txt, README.md | the two sections |

## Patch 11. A second camera recorded by the Studio, 25 December 2026

**Why.** The Studio records a second camera without sound, on the same clock as the take, and writes beside it when it
started, where it filmed, which lines are its own and, when known, its delay (`"schema": 2, "sound": false`). The programs
expected sound in that file, guessed the camera's lines from the size of the face, and corrected its color by brightness only.
Files from the older Teleprompter are treated as before. The face patch's line numbers in `plan_edit.py` still hold.

| File | Change |
|---|---|
| prep_take.py | a file without sound is prepared and writes no `audio16k.wav` (an older one there is removed) |
| lip_sync.py | `--sound`: the wav to listen to when the file itself is silent |
| plan_edit.py | for such a file: start difference 0, `lag_by` "clock", no drift; lines only from its own notes, and a plain message when there are none; a shot stays where the camera filmed; `picture_late_how` beside `picture_late` and `picture_late_measured`; `cam2["contrast"]` |
| cam2_delay.py (new, ours) | the camera's own delay: lips, with the head's movement beside them, then a flash or a remembered delay. A flash in the take outweighs weak lips, and that is said. With none of them it is listed in `not_measured` |
| cam2_match.py (new, ours) | contrast from 0.8 to 1.25 for the second camera, kept only when frames it was not fitted on come out at least 15% closer |
| edit_take.py | the contrast joins the gain and the gamma of the second camera's picture. The description holds the values used, so FFmpeg and the other editors need no change |
| grade_take.py, make_edit.py | `--contrast c,r,g,b`, after `--gain` and before the look |

## Patch 12. Another program may put the look on, 25 December 2026

**Why.** From look version 2 on (amendment 25) the Studio draws picture styles itself, without Blender. Older versions keep
`grade_take.py`, which is not changed.

| File | Change |
|---|---|
| make_edit.py | two optional hooks, `grade_command` and `grade_stamp`. With them the three grades (main camera, second camera, pickups) run that command with the same options, less `--depth` and `--focus`, and no depth or focus is worked out |
| make_edit.py | the three grades go through one small function, `grade`. Without the hooks it starts Blender with the same command as before |

The Studio's side is `LookHooks` in `studio/jobs/studio_edit.py`.

## Patch 13. The podcast without Blender, 25 December 2026

**Why.** Everything the older programs could do comes into the first version, and the first version makes a podcast with FFmpeg.
The request and the account are described in `docs/PODCAST.md`; the job is in amendment 26. Borrowed code: none.

| File | Change |
|---|---|
| edit_podcast.py (rewritten, ours) | takes one request and leaves one account, `podcast.json`. Every take is cleaned on its own and kept for next time. Words come from `take_srt.py`, so they are heard once. Chapters, tags, cover, captions, transcript and show notes. The finished MP3 is decoded again and measured. It says why a second microphone was left out |
| podcast_sound.py (new, ours) | joins, the room in the gaps, pieces of music, quiet music that gives way to the voice, saving with FFmpeg |
| pause_trim.py (rewritten, ours) | the words' own times and the silences decide, no second listening; slips also from what was begun again. The options are the same |
| Make Podcast.bat | starts the speech Python instead of Blender |
| READ ME.txt | what changed in the podcast's files |

The options of `edit_podcast.py` stay, but for `--lead`, `--hold` and `--fade`, which no window ever set. `podcast_pauses.txt`,
`podcast_untrimmed.wav` and `podcast_voice_only.wav` are not written any more: `podcast.json` holds the pauses and the slips.

## Patch 14. Found by the review before the first version, 25 December 2026

| File | Change |
|---|---|
| make_edit.py, plan_edit.py, depth_take.py | Blender is started with `--python-exit-code 1`: without it a script that stopped in the middle ended well, and half a video could replace a whole one |
| qa_edit.py | the older answer about lip sync is removed before a new one is asked for |
| edit_podcast.py | a second microphone left out for lack of memory is tried again next time, and the reason is said each time |

## Patch 15. Words only, before the first public version, 25 December 2026

**Why.** Some comments and examples described one person's face, room, clothes or way of speaking. Two files now name the code
they follow.

| File | Change |
|---|---|
| colorist.md, copy-editor.md (.claude/agents), house_rules.example.md, READ ME.txt | examples that fit anybody |
| fit_look.py, focus_track.py, grade_take.py, make_edit.py, plan_edit.py, qa_edit.py | the same, in comments and one help text |
| voice_denoise.py, voice_spans.py | the introduction says whose code the steps follow |

No program step changes, and every line stays where it was.

## Patch 16. Found by the second review before the first version, 25 December 2026

| File | Change |
|---|---|
| plan_edit.py | `align_words` is there before the words of the script are looked at: a script with a word that begins with a sign, as `"Hello`, `--` or `$5`, stopped every video |
| edit_take.py | a voice given back in two channels is laid 3 dB lower: Blender plays two channels that much louder than one |
| music_apply.py | a voice that was held below the usual loudness to keep its tone stays there when music is added |
| review_run.py | what goes to an address on this computer goes there without the proxy that is set for the internet |
| TakeEditor.cs | the buttons for pictures and music say that these are in the Studio now, where the older lists are not there |

## Patch 17. The microphone's raw track in a podcast, 25 December 2026

**Why.** The older Teleprompter recorded the take itself without Windows' voice processing when its sound check chose that, and the
podcast used that sound. The Studio keeps it in a file beside the take.

| File | Change |
|---|---|
| edit_podcast.py | the voice comes from `<take>.voice_raw.wav`, with the sound check's settings, lined up by the Studio's `voice_track.py`. A second microphone is lined up by it too, which holds for long takes. Without that program: as before. A raw track that is missing or does not fit is said in the podcast's warnings. A damaged settings file no longer stops a podcast |

## Patch 18. Words only: nothing measured on a private recording, 25 December 2026

**Why.** Some comments, and the evidence under Patch 1, gave times, words and figures from one person's test recording. The
examples now fit anybody.

| File | Change |
|---|---|
| edit_take.py, plan_edit.py, qa_edit.py, review_run.py, take_srt.py | the same reasons, in comments, without the recording's details |

No program step changes, and every line stays where it was.

## Patch 19. One picture size, 26 December 2026

**Why.** A change of size at a cut hides that the speaker moved, but it looks like zooming in and out. The owner does not want it.

| File | Change |
|---|---|
| plan_edit.py, pickup_match.py | `--one-size`: only wide shots, one size for each camera from start to end, and no order for another size is followed. The picture is aimed anew, at the same size, only when the speaker has moved by more than half a head. A line read again takes the size of the shot beside it. The plan says `one_size` |
| make_edit.py | `--one-size` is passed on |
| repair.py | a jump in such a plan is reported, never hidden with another size |
| qa_edit.py | a long shot is no finding in such a plan |

Without the option every step is as before.

## Patch 20. The whole look on the second camera, 26 December 2026

**Why.** Beside a strongly orange main camera, a neutral webcam can need less blue than the old limit of 0.5 allowed. The match
stopped there without a word, so the second camera stayed pale under the same style. It also got no background blur, no
retouching and no light on the face, a rule made for Blender's looks.

| File | Change |
|---|---|
| cam2_match.py | the measurement of skin and shirt moved here from plan_edit.py. Pillow is imported only where a picture is opened, because edit_take.py uses this file inside Blender. A color may go down to 0.12. When one would have to go above 2.4, all three are scaled together, so the color stays right. What still falls short is said as a warning (`cam2["short"]`) |
| plan_edit.py | uses it. A plan that is kept gets the new numbers when its old ones are exactly those of the old limits. Numbers a person wrote stay, and a plan the Studio only carried over still counts as that (`carried`). Not during a review (`"review"` in plan_written.json): it changes only what was chosen |
| make_edit.py | with the Studio's own look (patch 12) the second camera gets blur, retouching and face light too, from its own `face.json`. With Blender's nothing changes |

## Patch 21. Too dark a look is known before it is drawn, 26 December 2026

**Why.** That a look makes too much of the picture black was found in the finished video only. The look was then softened, and
every recording was drawn a second time, which doubled the longest step.

| File | Change |
|---|---|
| make_edit.py | with the Studio's own look (patch 12), `too_dark` of the hooks is asked in every look on paper. It is given the descriptions of the videos, so it looks at the framed picture, as qa_edit.py does. What it finds are faults for repair.py: a softer look that helps is in the first drawing, and one that does not is never drawn. If it cannot be measured, that is said as not measured, and the finished video is checked as before |

## Patch 22. What can be mended before the drawing is, 26 December 2026

**Why.** The check on paper found a jump one second before the longest step began, had no repair for it, and the video was drawn
with it. The softer look tried for a picture that is too dark was one step, and was refused whole when that was not enough.

| File | Change |
|---|---|
| edit_take.py | `held`: where the camera runs on from the shot before with nothing cut out, and the two framings differ by less than the check's own limit (`SAME_SCALE`), the shot before keeps its framing. Such a change was a jump, never a choice. Shots the plan moves after the speaker are left as they are, and so is a head that would come near the top edge. A shot carried through a cut goes with the one before it |
| qa_predict.py | `shots_of` counts a second camera's pieces in that file's own frames, so one at another frame rate is known to run on |
| repair.py | a look that is still too dark with its Blacks and Shadows raised loses half of its Contrast and of what it darkens (Exposure), then more. Only for a fault, not for a warning |
| make_edit.py | a look that is too dark gets three repairs on paper instead of two. A fault that is still there is named before the video is made |

In the Studio's own `too_dark` (studio/jobs/studio_edit.py) the two cameras' faces are compared on the same few frames, so the
second camera's brightness is set before the drawing too, and not after it.

`graded` marks a picture that lacks a part of the look ("less" in its .json), so the Studio does not take it over into a new version.

## Patch 23. A doubled word is counted, 26 December 2026

**Why.** Where the script itself has a word twice in a row, no double of it was ever listed, also when it was said three times or at
another place. And "that that" was never listed at all.

| File | Change |
|---|---|
| align_words.py | with a script, a word said more often in a row than the script has it at that place is listed (`_in_a_row`), whatever the word. With no script "that that" and "had had" are listed as doubtful, so they must be heard before they are cut, and they do not move the word times |
| take_srt.py | writes `counted`, so that words from before are heard again when the cuts are planned anew |
| make_edit.py | fixes.json says how often such a word is said and how often the script has it, and leaves it out when enough of them are cut |

Nothing is cut by this. What the script has twice and was said twice is not listed.

## Patch 24. Small finds of a real video, 26 December 2026

| File | Change |
|---|---|
| qa_edit.py, qa_predict.py | `dark_cause`: "it was recorded this dark" is said only when the look adds at most 3 points of black. `softer_face`: the two cameras' sharpness is a fault only when it is also one with the eyes brought to one size, because a camera shown smaller looks sharper. The text says that the Studio cannot mend it, and what to do at the next recording |
| repair.py, make_edit.py | a look that is too dark is first softened by a quarter, then by half as before, so a face is not made brighter than needed. One look on paper more |

## Patch 25. A line break kept from an earlier version, 26 December 2026

**Why.** A caption fix picked in a review was lost as soon as the cuts were planned anew.

| File | Change |
|---|---|
| edit_take.py | a caption fix with `kept` is looked for by its words near its time, is left out when they no longer stand together. The two halves of a moved phrase hold together or not at all; without them, a wording typed later for one half is left out too, and said |
