# Architecture trial: the contract both candidates build against

Purpose: choose the Studio's app foundation from measurements. Each candidate builds the SAME thin slice.
Nothing here is product code. Do not polish. Do not add features.

## Folders
- `trial\shared\`        this contract, the engine job, the sample files, `measure.py`. READ-ONLY for candidates.
- `trial\a_pyside\`      candidate A, Python with Qt (PySide6). Only candidate A writes here.
- `trial\b_tauri\`       candidate B, Tauri shell (Rust + web view) with Python engines beside it. Only B writes here.
Never write outside your own candidate folder. Never touch the other project folders (reading is fine).
No git commands. No changes to Windows settings. Never work around
Smart App Control or any security block: if something is blocked, stop that step and report exactly what was blocked.

## The slice (one window, four parts)
1. **Camera preview.** The default camera, live, in the window.
2. **Script.** `shared\sample\script.txt` shown large over or under the preview, scrolling up at a steady speed.
3. **Record.** A Record button: 10 seconds of the default camera WITH the default microphone to a video file in
   `<candidate>\out\`. The file must survive the app being killed mid-recording (pick a container or method that does).
4. **Engine job.** A "Run the check" button starts
   `"<engine python>" -u shared\engine_job.py shared\sample\voice.wav`
   as a child process. Engine python: `<engine environment>\Scripts\python.exe`.
   The job protocol is lines on standard output:
   - `STEP <n>/<total> <text>`   progress: show a progress bar at n/total and the text
   - `RESULT <one line of JSON>` the result: show two or three of its values
   - `DONE` or `FAILED <reason>` the end: show a clear finished state (green) or failed state (red)
   The window must stay responsive while the job runs.

## Self-test modes (required: this is how the candidates are measured, no person clicks)
The app's start command must accept:
- `--selftest start`     open the window, wait until the first camera frame is shown, write `out\start.json`
                         `{"ms_to_window": .., "ms_to_first_frame": ..}` (measured from process start), exit.
- `--selftest record10`  start, record 10 s, stop cleanly, write `out\record10.json` `{"file": "<path>"}`, exit.
- `--selftest kill5`     start, begin recording, write `out\kill5.json` `{"file": "<path>", "pid": ..}` once
                         recording has begun, then keep recording until killed from outside.
- `--selftest job`       start, run the engine job, write `out\job.json`
                         `{"steps_seen": .., "result_keys": [...], "ended": "DONE"|"FAILED", "ui_max_stall_ms": ..}`
                         (ui_max_stall_ms: the longest gap between UI timer ticks of 50 ms while the job ran), exit.
Also write `<candidate>\RUN.md`: the exact command that starts the app, and how the environment was made.

## What each candidate reports (in `<candidate>\REPORT.md`, under 500 words)
- What was downloaded (name, version, size on disk) and from where.
- What works, what does not, what was blocked and by what.
- Lines of code written, by language.
- How a signed installer for Windows and for Mac would be made with this foundation, and what it needs
  (certificates, accounts, tools). From documentation; say where you could not verify.
- How this foundation would reach the camera and microphone on a Mac.
- Honest weaknesses of this foundation for a teleprompter + video editor used by non-technical people.
- What was not tested.
Report facts, not a recommendation. The producer compares the two.

## Python for candidate A
Smart App Control blocks unsigned Python builds on this PC. Make the environment from Blender's signed Python:
`"<Blender folder>\5.2\python\bin\python.exe" -m venv <candidate>\.venv`
then install with that venv's pip.
