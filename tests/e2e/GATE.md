# The Phase 1 gate, by hand

The gate (WORKSTREAMS.md): a clean Windows PC and a clean Mac install the app, open it, pick an AI, and make
one video from a sample take. This page is what the person at that computer does, what they should see, and
what they write down. The automatic part is `gate_check.py` beside this file.

**Status on Dec 19, 2026: this script cannot be run to the end yet.** The steps are written from the contracts
and the approved design. Each step says which stream it waits for. Nobody has walked it on a clean machine.
Words on the screen are quoted from the contracts where they exist; where the design has not fixed a word the
step says "a button for ..." and the tester writes down the real word.

## Who does it

| | Windows | Mac |
|---|---|---|
| Who | someone who has not used the app | the Mac tester |
| Computer | a clean Windows 11 PC (or virtual machine) that never had the Take Editor, Blender or Python on it, with **Smart App Control ON** | the tester's own Mac, Apple Silicon |
| Never | turn Smart App Control off, click "Run anyway", or change a security setting to get past a step. A block is a result: write it down and stop | open the app with right-click > Open, or change Privacy and Security settings to get past a block. Write it down and stop |

## Before you start, write down

1. The date, your name, the computer (maker, model), the system and its version (Windows: Settings > System >
   About. Mac: Apple menu > About This Mac).
2. Windows: whether Smart App Control is On (Windows Security > App and browser control > Smart App Control).
   Mac: the chip (Apple M-something).
3. Does the computer have an NVIDIA graphics card? (Windows: Task Manager > Performance > GPU. Mac: no.)
4. Free space on the disk, in GB. The first run downloads several GB.
5. The installer's file name and its size.
6. A stopwatch or a clock with seconds. Several steps ask for a time.

Keep one sheet. For every step: the time on the clock, **yes or no** for "you should see", and anything that
surprised you, in your own words. A screenshot of anything unexpected. If a step says no, carry on only if you
can do so without a workaround; otherwise stop there. A gate that stops at step 3 is still a useful result.

## The steps

Step numbers match `gate_check.py`.

### 1. Install  (waits for stream D: the installers and signing)

| | Do | You should see | Write down |
|---|---|---|---|
| 1.1 Windows | Double-click the installer. | The installer opens. **No** blue "Windows protected your PC" box, **no** Smart App Control block, **no** question asking for an administrator. | Any box that appeared, word for word. Who the installer says it is from. |
| 1.1 Mac | Open the disk image. Drag The Studio to Applications. Open it from Applications with a normal double-click. | The app opens. At most the one-time question "an app downloaded from the internet, are you sure you want to open it?". **No** "cannot be opened because the developer cannot be verified", **no** "is damaged". | The exact words of any box. |
| 1.2 | Let the installer finish. | Windows: a Start menu entry named The Studio. Mac: The Studio in Applications. | How long the install took. |

### 2. Open  (the empty window exists today; the real window is stream A)

| | Do | You should see | Write down |
|---|---|---|---|
| 2.1 | Start The Studio (Start menu, or Applications). | One window titled **The Studio**, within a few seconds. | Seconds from the click to the window. |
| 2.2 | Look at the window. | A side bar with five rooms: Script, Record, Edit, Review, Publish. A project list. Settings. | Anything missing. |

### 3. First run: what is downloaded and why  (waits for streams D and A)

| | Do | You should see | Write down |
|---|---|---|---|
| 3.1 | Read the first screen. Do not click yet. | A plain list of what will be downloaded, why each is needed, where it comes from, and how big it is. Before anything is fetched: a sentence if the disk has too little room. | The total size shown. Whether you understood why each thing is needed (yes or no, and which not). |
| 3.2 | Start the download (a button for it). | A bar that moves, with a Pause. You can look around the app while it runs. | Start time and end time. Whether the bar ever stood still for more than a minute. |
| 3.3 | Halfway, press Pause, wait ten seconds, carry on. | It carries on from where it stopped, not from zero. | Yes or no. |
| 3.4 | Wait for the end. | Every item says it is here. Windows: no security box during or after. | Any item that says damaged or missing, and what the screen told you to do. |

### 4. Pick an AI, or No AI  (waits for streams C and A)

| | Do | You should see | Write down |
|---|---|---|---|
| 4.1 | Read the "pick an AI" screen. | First: the AI apps already on this computer (the Claude app, the Codex app), each saying Found or Not found. Then **No AI**, with the same weight as the others. Pasting a key is under Advanced, not a first choice. | Which apps it says are found. Is that true for this computer? |
| 4.2 | **For the gate, choose No AI.** | A sentence that nothing of yours leaves this computer. The app carries on; nothing asks for a key or a sign-in. | The sentence. |
| 4.3 (only if an AI app is installed and signed in here; do it after step 7) | Go to Settings, choose that app, press "Check my AI". | An answer in plain words within about a minute: it answered, or what is wrong and what to do. | The answer and the seconds. |

### 5. Bring in the sample take  (waits for stream A; the sample take waits for the owner)

| | Do | You should see | Write down |
|---|---|---|---|
| 5.1 | On the first-run screen choose to open the sample (a button for it). If there is none, use "Bring in a video" and pick the sample take the tester was given. | A project opens. The Edit room shows the take: one person talking, 30 to 45 seconds. | The project's name. Where the app says the project folder is. |
| 5.2 | Look at the Script and Record rooms. | An honest note that recording comes in the next version, and "Bring in a video". Nothing that looks broken. | Anything that looked like an error. |

### 6. Make the video  (waits for streams B and A; on the Mac also stream E, the face detector)

| | Do | You should see | Write down |
|---|---|---|---|
| 6.1 | In the Edit room: the take is picked. Leave the look at none. Leave wide and tall as they are. | One button: "Make the video". | Which shapes were ticked. |
| 6.2 | Press "Make the video". Start the stopwatch. | Steps with plain names, in this order: Looking at your recording, Planning the cuts, Making the wide video, Making the tall video, Checking the wide video, Checking the tall video. A time left, labelled "about". A Stop button. | The clock time at each step's start. The first "about" time shown. |
| 6.3 | While it works, move the window, open Settings and come back. | The window never freezes. During "Making the ... video" the bar moves without a number: that is expected. | Any freeze longer than two seconds, and at which step. |
| 6.4 | Wait for the end. Stop the stopwatch. | A finished panel: the videos, the check's verdict for each (PASS or FAIL with its lines), "This is the one". **A check that says FAIL does not fail the gate**: the video was still made. | Total minutes. The check's verdict and every FAIL and WARN line, word for word. |
| 6.5 | If it stops with an error instead. | One plain sentence saying what went wrong and at which step, and where the details are. | The sentence, word for word. Send the log file it names. Stop here. |

### 7. Find the finished file  (waits for stream A)

| | Do | You should see | Write down |
|---|---|---|---|
| 7.1 | In the finished panel, or the Publish room, press "Show me the file". | The system's file window opens on the finished video (Explorer on Windows, Finder on Mac). | The full path of the file. |
| 7.2 | Play the wide video in the system's own player. | Picture and sound from start to end. The cuts change the size of the shot. The voice is at a normal loudness. | Length in seconds. Anything wrong you saw or heard, with the time in the video. |
| 7.3 | Play the tall video. | The same, upright, with the words burned in as captions that can be read and match what is said. | The same. |
| 7.4 | Close the app. Open it again. Open the project. | The project is in the list. The finished videos are still there. Nothing says "interrupted". | Yes or no. |
| 7.5 Windows | Open Task Manager > Details. | No `blender.exe` and no extra `python.exe` left running after the app is closed. | What was left, if anything. |
| 7.5 Mac | Open Activity Monitor and search for Blender and Python. | Nothing of the Studio's left running. | What was left, if anything. |

### 8. Send back

1. The sheet.
2. The check's report for each video (the `_QA.txt` file beside the finished video) and the check's picture
   sheet (`_QA.jpg`).
3. From the edit folder: the `_edit.json` file and the `_QA.json` file. The tech lead runs
   `python tests/reference/compare.py <golden> <your edit folder>` on them; it needs no video.
4. The app's log (Settings shows where it is; `logs/app.log` in the app's data folder) and the job's
   `engine.log` from `<project>/jobs/<the newest folder>/`.
5. Windows: the Smart App Control and Code Integrity events of the hour (Event Viewer > Applications and Services
   Logs > Microsoft > Windows > CodeIntegrity > Operational), exported, even when nothing was blocked.

## The gate is passed when

- Windows and Mac both reach the end of step 7 with yes at every "you should see", with no workaround, and
- the finished videos play, and
- the check ran on each video (its verdict, PASS or FAIL, is attached; a FAIL is read by the tech lead and either
  accepted with a reason or fixed), and
- `gate_check.py` on that machine prints no FAIL, no "fake" and no WAIT.

## The automatic part: gate_check.py

    python tests/e2e/gate_check.py --out out/gate_check.json

It walks the same seven steps as far as a machine can and prints one line per step: `PASS real`, `PASS fake`
(checked on a stand-in; says which stream it waits for), `WAIT` or `FAIL`.

What it does today, and what waits:

| Step | Today | Waits for |
|---|---|---|
| 1 Install | nothing: WAIT | stream D: an installer to run and a signature to check |
| 2 Open | real: starts `python -m studio --selftest start` from the source tree and reads the result file (window up, its title, milliseconds) | stream D: the same from the installed app. Stream A: the real window |
| 3 First run | on `fake_setup`: every pack ready, `tools()` gives the eight places the job host needs | stream D: `studio/setup/api.py` (integration point I4) |
| 4 Pick an AI | on `fake_providers`: No AI is among the first three choices, can be chosen, and then no AI job is offered | stream C: `studio/providers/api.py` (I3) |
| 5 Bring in the take | a made-up project folder and a stand-in take | stream A: the project store. The owner: the sample take |
| 6 Make the video | on `fake_runner`, through the jobs interface of amendment 3: start, the steps, finished "done", the result names one wide video | stream B: `studio/jobs/api.py` (I1). Stream A: `--selftest gate` (start, open the sample project, run make_video, write a result file, exit) |
| 7 Find the file | the file the result names is there with its check report (stand-in files). With `--edit <folder>` it judges a real finished edit instead, and with `--golden <folder>` compares the two | stream B: a real video. Stream A: the finished panel and `finished/` |

A real layer is used only when it is asked for: `--real setup`, `--real setup,providers,jobs` or `--real all`.
Nothing is real by default, because a module that is half built and merely imports must not change what this
script says (on Dec 19 the half-built setup module did exactly that). At each integration point the layer's name
is added to the command the build machines run. None of the three has been tried with `--real` and passed.

Unless `--own-folders` is given, the script points STUDIO_HOME at a temporary folder for the whole run, so it
cannot change anybody's settings. The hand gate on a clean machine is the only place for `--own-folders`.

Run against a finished edit (real files, no engine is started):

    python tests/e2e/gate_check.py --edit "<the edit folder>"

## Not verified

- Every "you should see" above is what the contracts and the design say will be there. None has been seen on a
  clean machine. The button words in steps 3, 5 and 6 may differ in the built app.
- Whether a signed build passes Smart App Control and Gatekeeper (RISKS.md risks 1 and 2).
- The Event Viewer path in 8.5 is from memory of where Windows keeps these events; check it on the test machine.
- How long step 6 takes on a computer with no NVIDIA card, and on the Mac (RISKS.md risk 7). The first testers'
  times are the first numbers anyone will have.
- That a Mac build can make a video at all: it needs stream E's face detector (the engines call a Windows-only
  one today).
