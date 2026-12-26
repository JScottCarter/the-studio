# The podcast: what the page asks for, and what the builder writes down

> For people who work on the code. To use the app, see the [README](../README.md).

The Podcast page writes a request, the job `podcast` runs `engines/takeeditor/edit_podcast.py` with it, and the builder
leaves an account, `podcast.json`, beside the finished files. The page reads only the account. Contract: amendment 26.

All times are seconds. A time "in the take" counts from the first sample of the take's own sound. A time "in the podcast"
counts from the first sample of the finished file. Paths in a request are relative to the project, with forward slashes.

## The request (`params["episode"]` of the job)

Only `parts` is needed. A missing field has the value shown.

```json
{
  "parts": [
    {"take": "takes/Talk_take_02.mp4",
     "start": null, "end": null,
     "text_starts": 0.0, "script": "Talk.txt",
     "cuts": [[41.20, 43.85]]}
  ],
  "gap": 0.6,
  "pauses": {"on": true, "sentence": 0.65, "comma": 0.40, "hesitation": 0.20},
  "clean": true,
  "strength": "auto",
  "echo": false,
  "blend": true,
  "lufs": -16.0,
  "music": [
    {"file": "podcast/sounds/theme.mp3", "place": 0, "start": 0.0, "length": 20.0, "level": -2.0,
     "under_before": 0.0, "under_after": 0.0, "under_level": -22.0}
  ],
  "bed": {"file": "podcast/sounds/bed.mp3", "level": -24.0, "dip": 6.0, "parts": []},
  "title": "", "show": "", "author": "", "description": "", "cover": null,
  "chapters": null,
  "m4a": false,
  "target": [7, 9]
}
```

| Field | Meaning |
|---|---|
| `parts` | the takes in playing order. `start` and `end` (in the take) are exact when given; otherwise the part runs from just before its first word to just after its last. `text_starts`: nothing before it is looked at (the countdown) |
| `script` | the text this take was read from, or `null`. It gives the transcript its spelling, the slips of the kind `script`, and chapters: a line that starts with `#` is a heading. A text that does not fit the take is not used |
| `cuts` | what the person ticked to be left out, in the take. The builder never adds one by itself |
| `pauses` | the longest a pause may be after a sentence, after a comma, and inside a phrase. Pauses are only shortened |
| `blend` | a second microphone's recording is mixed in when it is there: `<take>.voice_second.wav` beside the take, or `takes/air/<take>` from the older Teleprompter. `<take>.voice.json` beside the take, from a sound check, sets how the voice is cleaned. When it was made for the microphone's raw track, `<take>.voice_raw.wav`, the voice comes from that track, lined up with the take by `studio/jobs/voice_track.py`. Where that does not work, the take's own sound is used and measured afresh, and a warning says so. With `clean` off the take's own sound is always used |
| `strength` | `auto`, `light` or `strong`, as in Edit |
| `music` | a piece that is shorter than asked is played to its end. Pieces the listener hears on their own. `place` is the part it follows: 0 is before the first (an intro), the number of parts is after the last (an outro). `length` is how long it is heard on its own, at least 1.5 seconds. `level` is its loudness against the voice in dB. Its quiet stretches are never longer than the voice they go under. `under_before`: it starts this long before the voice stops, quietly. `under_after`: it goes on quietly this long after the voice comes back. `under_level`: how loud it is under the voice |
| `bed` | music under the voice, looped. `level` is its loudness against the voice while someone speaks; in a pause of a second or more it comes up by `dip` dB. `parts`: under which parts (1 is the first); empty means all |
| `chapters` | `null`: suggested ones are used. Otherwise a list of `{"title", "part", "at"}`: `at` is a time in that part's take, or `null` for the part's beginning. An empty list means no chapters |
| `target` | minutes, only to say whether the length is inside it. `null` says nothing |

## The account (`podcast.json`, in the podcast's folder)

```json
{
  "version": 1,
  "request": {},
  "files": {"mp3": "Talk.mp3", "wav": "Talk.wav", "m4a": null, "srt": "Talk.srt", "vtt": "Talk.vtt",
            "text": "Talk - transcript.txt", "notes": "Talk - show notes.txt"},
  "seconds": 412.6,
  "channels": 1,
  "check": {"lufs": -16.0, "true_peak": -1.4, "ok": true, "problems": []},
  "target": "inside",
  "parts": [{"take": "takes/Talk_take_02.mp4", "from": 3.1, "to": 218.4, "at": 20.0, "until": 224.9,
             "keep": [[3.1, 40.9], [41.6, 80.0]]}],
  "pauses": {"count": 31, "seconds": 18.2},
  "slips": [{"part": 1, "start": 41.20, "end": 43.85, "at": 57.1, "text": "so the reason, so the reason",
             "kind": "restart", "sure": true, "cut": false}],
  "chapters": [{"title": "Welcome", "part": 1, "at": null, "seconds": 0.0}],
  "warnings": []
}
```

- `slips` are possible misspeaks: a line begun again (`restart`), a word or phrase said twice (`repeat`), or words that
  differ from the script (`script`). `start` and `end` (in the take) are what would be left out; a `script` slip has
  `end: null` when nothing can be cut. `at` is its time in this podcast, `null` when it was cut. `sure`: two models heard it.
- The person is never told that a slip is certain: a `script` slip is often a word on purpose.
- `keep` holds the stretches of the take that are in the podcast, in order. `at` and `until` are the part's place in it.
- `chapters[].seconds` is the chapter's time in the podcast. The other three fields can go back into a request as they are.
- `check` is about the finished MP3 after it was decoded again. `ok` counts the M4A too, and a problem of it begins with "M4A:".
- `target`: `"inside"`, `"short"`, `"long"` or `null`.

Files are named after `title`, or the project when there is none. The folder is `podcast/v001`, `v002`, ...: an earlier
podcast is never overwritten. `podcast/_work` holds cleaned voices and heard words, so making it again is quick. It can be
deleted at any time.
