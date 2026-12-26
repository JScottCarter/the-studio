# Pictures and music, version 2

> For people who work on the code. To use the app, see the [README](../README.md).

Pictures and music are laid on a finished video as a last step. The finished video is never changed. The new file stands
beside it: `<video>_broll.mp4` (pictures), `<video>_music.mp4`, `<video>_broll_music.mp4` (both). `<video>` is
`<take>_16x9` or `<take>_9x16`. Both shapes have the same timing, so one list of choices serves both.
Everything here works with no AI. Times are edit seconds unless the name starts with `take`.

## Rules
- Nothing goes on the internet without a yes for that search. The question shows the words and where they go.
- The libraries are Wikimedia Commons (`commons`), the Library of Congress (`loc`) and NASA (`nasa`). No key, no account.
- A licence is accepted only when it is on the exact list in `engines/takeeditor/media_licences.json`. Unknown is refused.
  NC and ND are always refused. Share-alike is off: for pictures it can be turned on, with a warning; for music never.
- A search that failed says so. It never looks like "0 pictures".
- What could not be measured is said. It is never a pass.

## Files in the edit folder

### `broll/search.json`: a search that waits for a yes, written by the engine (`--plan`) or by the adapter
`{"version": 2, "video", "with_credit": bool, "share_alike": bool, "moments": [{"t0", "t1", "line", "show", "queries": [..], "libraries": [..]}]}`

### `broll/broll.json`: what was found, written by the engine
`{"version": 2, "video", "length", "note", "moments": [{"id", "t0", "t1", "line", "show", "queries", "libraries",
"candidates": [..], "problems": ["one plain sentence each"]}]}`
A new search replaces the moment with the same `t0` and `t1` (to 0.05 s), adds others, and keeps the rest. When it found
nothing because a library failed, the pictures found before stay, with the problem beside them.
`id` is `m<t0 in ms>_<t1 in ms>`. A file of version 1 (no `version`) is read as a list with no candidates.

A **candidate**: `{"id", "source": "commons" | "loc" | "nasa" | "own", "title", "page", "thumb_file" (relative to broll/),
"file" (address, or null for nasa), "asset", "local" (own files: path relative to broll/), "w", "h", "licence" (an id from the list),
"licence_name", "licence_url", "by", "credit" (the maker's own wording, or ""), "credit_needed": bool, "warnings": [..], "query", "checked": "2026-12-25T06:00:00Z",
"evidence": {what the library said, unchanged}}`. `id` is made of letters, digits and _ only, and is stable for a page.

### `broll/approved.json`: the person's choices, written by the Studio
`{"version": 2, "video", "corner": "right" | "left", "approved": [{"t0", "t1", "take0", "take1", "line", "layout", "motion",
"focus": [x, y], "candidate": {..}}]}`
- `layout`: `circle` (picture over the frame, speaker in a circle), `full` (picture alone), `corner` (the talk stays, picture in a corner).
- `motion`: `in`, `out`, `still`. `focus`: 0 to 1 across and down the picture, [0.5, 0.5] at first. The slow move goes to or from it.
- `seconds_set`: true when the person set how many seconds the picture stays. Its end is then not a caption line's end, and a later version
  keeps the seconds, up to the next picture or the end of the video.
- `take0`, `take1`: the same moment in seconds of the recording, or null. A later version uses them to find the place again.
- Moments are at least 1 s, in order, and do not overlap. An own file is copied to `broll/own/` first.

### `music/tracks.json`: the music folder, listened to and measured by the engine
`{"version": 2, "folder", "tracks": [{"rel", "file", "mood", "seconds", "lufs", "peak", "note": {"source", "license", "credit"},
"licence" (id) or null, "refused": sentence or null}]}`

### `music/music.json`: suggestions, from the AI or made from the no-AI choices
`{"version": 2, "video", "length", "folder", "note", "cues": [cue + "why", "mood", "seconds"]}`

With `--free` it also holds `"look_for": [{"mood", "words", "why"}]`, at most three searches for the free music, and an empty music
folder is no refusal.

### `music/approved.json`: the person's choices, written by the Studio
`{"version": 2, "video", "folder", "approved": [cue]}`. A **cue**: `{"t0", "t1", "track" (rel), "file", "role": "opening" | "ending" | "whole" | "bed" | "effect",
"under": LU below the voice while someone speaks (10 to 34, first 20), "gap": LU below the voice where nobody does (6 to 34, first 14,
never more than "under"), "dips": bool (false = always "under"), "fade_in", "fade_out", "loop": bool}`. Cues do not overlap, except effects. A track that
swells is held back: over any 3 s it is at most 2 LU louder than asked, over any second at most 4.

### The track's note, `<track>.txt`
As before: `source:`, `license:`, `credit:`. The Music page writes `license:` as the exact name from the list.

### `media_licences.json`
`{"version": 1, "licences": [{"id": "cc0", "name": "CC0 1.0", "url", "credit": bool, "share_alike": bool, "pictures": bool, "music": bool,
"codes": [exact codes a library gives, lower case], "names": [exact names, lower case]}]}`. For music also: `own` ("My own work"),
`permission` ("I have written permission"), and the YouTube Audio Library's, for videos on YouTube only. Licences of other
music sites are not on the list until somebody has read their terms. `ported` lists the countries of the older Creative
Commons licences: `cc-by-3.0-de` is read as `cc-by-3.0` with Germany's name and address.

How pictures are found and put in order:
- Commons has a small number of places for programs in its search among files and answers "too busy" when they are taken. The
  engine then asks its plain search (`gsrqdprofile=perfield_builder`), and that one first for 15 seconds. Questions are 4 s apart.
- The library's own order counts most. A picture moves back when its page lacks words of the search, when it is of today and the
  search names a year long ago, when it is a map nobody asked for, or when it is small.
- The names (words with a capital letter) that all searches of one moment share are its subject. A picture without the subject in its title or groups, and a
  second file of the same picture (by its title or by how it looks), and one an AI made, are offered only when there are fewer than 6 others. At most 12 are offered.

The Library of Congress is slow and often fails (errors 520, 522 and 503 of its own server, seen on Dec 25 and 26, 2026):
- It allows 20 questions a minute and shuts out for an hour who asks more, so questions are 6.5 s apart. Each picture is a question.
- Beside other libraries it is asked last, with the first search of a moment (the next one only while there are fewer than 6
  pictures), and begins no new question after 90 s of a whole search.
- In a search, its first error or 25 s without an answer end it: searches leave it alone for 10 minutes and go on. The download of a chosen picture still asks it.
- When the other libraries gave enough, this is a sentence in the moment's `notes`, not in its `problems`.

A page on Commons can name two licences. Its answer about the licence then holds only the freest, so the engine also asks for
the page's categories, to the last one, and refuses a "public domain" picture that is also in a category of another licence. A CC BY picture may be in those of other
versions of CC BY, and of no other licence. A share-alike picture, which only comes when it is asked for, is not checked so.
It also refuses a page that may be deleted, and one with several makers when the licence asks for a credit. The credits file
asks to keep the lines of NASA's pictures: NASA wants to be named as the source.

## What the engine leaves beside the new video
- `<new video name>_CREDITS.txt`: pictures and music that are in that file, with title, maker, page, licence, licence address,
  what was changed, and the date the licence was read. `DESCRIPTION_CREDITS.txt` is a copy of the newest one.
- `<new video name>.srt` when the finished video has one.
- `<new video name>_check.json`: `{"version": 1, "problems": [..], "not_measured": [..]}` in the form of EDIT_DESCRIPTION.md.
- `_build/<new video name>_extras.json`: `{"version": 1, "from": {"file", "size", "mtime_ns"}, "approved_sha256"}`, with music also `"tracks": [{"file",
  "track": [size, mtime_ns], "note": the same or null}]`. It tells whether the file is still up to date with its source, the choices and the
  tracks. It is written last: a video that has none was not finished.
  `"credits": false` means its credits could not be written (it is then not exported), and `"whole": false` that its credits or a picture that the
  next try may get are missing. Such a video counts as one to make again. `"pictures"` and `"music"` hold what is in it.
- `_build/<video>_layers.json`: what was laid on the finished video `<video>`, for a program that lays it again:
  `{"version": 1, "pictures": part, "music": part}`, either may be missing. A part is `{"video": the file it is in, "from",
  "approved_sha256", "layers": [..]}`. A picture: `{"rec", "n"` (frames of the edit)`, "layout", "motion", "picture", "over"` (prepared files,
  relative to the edit folder)`, "corner", "circle": [centre x, centre y, diameter], "box": [x, y, w, h], "title"}`. A track: `{"at", "n",
  "rate": 48000, "in", "length", "track", "file", "role", "loop", "cross", "fade_in", "fade_out"` (samples)`, "levels": [[sample of the video, dB], ..]}`, straight
  lines between the points; the fades are not in them. What is used of the track's file begins at its sample `in` and is `length` samples
  long; with `loop` it starts again every `length` - `cross` samples. The edit's own `_segs.json` is not touched.
A new video is written under another name and put in place only when it is whole. `broll_apply.py --no-render` writes only
`<video>_broll_try.blend` and `<video>_broll_try_check.jpg`.

## Engine commands and lines
Every line starts with `BROLL ` or `MUSIC `, as before. A refusal is one sentence on the error stream with exit code 1.

| Command | What | Lines the adapter reads |
|---|---|---|
| `broll_find.py <edit> --video V --ai manual` | writes PASTE_broll.md | `nothing was sent. Paste ...` |
| `broll_find.py <edit> --video V --plan [--with-credit] [--share-alike]` | broll/moments.json (the AI's reply) to broll/search.json, by the rules | `left out the moment at <t> s: <why>`, `planned <n> moment(s)` |
| `broll_find.py <edit> --video V --search` | runs broll/search.json, writes broll.json and thumbs | `searching <library> for "<words>"`, `problem: <sentence>`, `found <n> picture(s) for "<show>" (<k>/<total>)`, `total <moments> moment(s), <n> picture(s)`, `wrote <path>` |
| `broll_apply.py <edit> --video V` | makes `V_broll.mp4` | `downloading "<title>" from <library>`, `left out "<title>": <why>`, `laying <n> picture(s) ...`, `frame <k>/<total>`, `check WARN <sentence>`, `not measured: <what>`, `wrote <file>`, `credits: <file>` |
| `music_find.py --make-folder [--folder F]` | as before | `the folder is ready: <path>` |
| `music_find.py <edit> --list [--folder F]` | writes music/tracks.json | `listening to <rel> (<k>/<total>)`, `refused <rel>: <why>`, `listed <n> track(s), <m> usable` |
| `music_find.py <edit> --video V [--folder F] [--free] --ai manual [--reply R]` | as before; writes music.json version 2 | as before |
| `music_apply.py <edit> --video V [--on V_broll]` | makes `<on>_music.mp4`, picture copied | `refused <track>: <why>`, `laying <n> piece(s) of music ...`, `the finished sound is <l> LUFS, true peak <p> dB`, `check WARN ...`, `not measured: ...`, `wrote`, `credits:` |
| `music_apply.py <edit> --video V --preview T0 T1 --out W.wav` | the mixed sound of that stretch, to listen to | `wrote <file>` |

## Jobs
| Kind | Params (optional in brackets) | Result |
|---|---|---|
| `broll_find` | `edit`, `video`, [`with_credit`, `share_alike`] | asks to send the captions, then asks again before the search with the words shown. `{"list", "moments", "pictures", "warnings"}` or `{"sent": false}`, with `"captions_sent": true` when only the search was refused |
| `broll_search` | `edit`, `video`, `t0`, `t1`, `line`, `words` (1 to 4 strings), `libraries`, [`with_credit`, `share_alike`] | no AI. Asks, then searches. The same result |
| `broll_apply` | `edit`, `shapes`, [`music`] | makes the pictures version of each shape; with `music` true also lays the approved music on it. `{"videos": {shape: file}, "variant": "broll" or "broll_music", "variants": {shape: variant}, "warnings": [..]}`. When the music of one shape fails, that shape comes out as `broll` |
| `music_list` | `edit`, [`folder`] | `{"list": "<edit>/music/tracks.json", "tracks", "usable"}` |
| `music_find` | `edit`, `video`, [`folder`], [`free`: also asks what free music to look for] or `make_folder`: true, [`folder`] | as before |
| `music_preview` | `edit`, `video`, `t0`, `t1` | `{"sound": "<edit>/music/preview.wav"}` |
| `music_apply` | `edit`, `shapes`, [`pictures`] | with `pictures` true the music goes on the pictures version, which is made first when it is missing or out of date. Result as `broll_apply`, variant `music` or `broll_music` |

After a job that made videos the room calls `project.accept(edit, shape, variant)`. `edits[].accepted[shape]` names the version that
is watched, exported and posted. Choosing "plain" goes back to the video without them. Nothing is deleted.
Each shape is accepted with its own entry of `variants`. "Include my music" and "Include my pictures" on the two pages say whether the
other part goes in too. An export keeps the size and time of its source (`finished[shape].source`), so a video that was made again can be
exported again. The credits go beside each export, in a file that starts with the video's name and ends in " - credits to paste in the
description.txt". The one file that an older Studio wrote for both shapes stays until no export needs it.

## Pages (inside the Edit room)
`studio/rooms/pictures.py`: `PicturesPage(room)`; `studio/rooms/music_page.py`: `MusicPage(room)`. Both are QWidgets with
`open(folder)` (an edit folder), `leaving()` (keeps unfinished choices), and signals `back` and `made(folder)`. `room` is the Edit
room: `room.project`, `room.services` (start_job, job_busy, pick_file, pick_folder, open_link, settings), `room.win` (say, job_started,
job_ended). A page shows its own job with `JobView`. Edit opens them from the finished panel.

## Free music

`studio/rooms/free_music.py` (no Qt) and `studio/rooms/free_music_card.py` (the part on the Music page). One source: Incompetech, music by
Kevin MacLeod, whose site offers its list to programs (https://incompetech.com/agent-section/).

- The site is asked only after a press: for `pieces.json` and `genre.json`, then for each piece that is played or used. The page says so
  before the first press. The search runs on this computer. Each question carries the project's address in its User-Agent, nothing else.
- Only `https://incompetech.com/music/royalty-free/` is ever asked, also after a redirect. A piece is offered only when the list gives it
  the exact address of CC BY 4.0, a credit line and a length.
- The list is kept in the Studio's cache (`free_music/list.json`). After a week the page says it is old and offers "Update the list"; it is
  never renewed by itself. The newest 30 pieces that were played are kept there too.
- "Use this track" copies the piece into the mood folder that fits (`calm`, `upbeat`, `dramatic` for dark or tense music, `intro` when it is under 30 s), writes its note with the piece's page, `CC BY 4.0` and the credit line
  from the list, and makes the music folder when there is none. From there it is a track like any other.
- This works while a video is being made. Only the measuring of the new track then waits for "Look again".

## A new version takes them over

`studio/rooms/carry.py`, called by EditRoom when a make_video is done. The new version gets the pictures and the music of the version the
person was on, by the rules of "Bring over". When that one never had any, the nearest older version of the same recording counts, so a
plain version in between loses nothing. What was in the video in use there is laid on the new video by the page's own job, right after it;
what was only chosen, or left out, stays chosen. A picture whose original is not on this computer is never fetched without a press.
`carried` in the version's entry of project.json: `{"from": folder, "said": [sentences], "left_out": {shape: variant}}`. A review that was
asked for follows when the pictures and the music are in.
