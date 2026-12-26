# The Studio: Phase 1 architecture (Dec 19, 2026)

Phase 1 only. Gate: a clean Windows PC and a clean Mac install the app, open it, pick an AI, and make one video
from a sample take. Engines move in unchanged behind a job protocol. See the CONTRACT files, WORKSTREAMS, RISKS.

## Layers (top to bottom)
| Layer | What it is | Rule |
|---|---|---|
| App shell | One Qt window, five rooms in a side bar, first-run setup, project list | Knows nothing about engines |
| Rooms | Script, Record, Edit, Review, Publish. Phase 1: Edit is real, Review and Publish thin, Script and Record placeholders plus "bring in a video" | Talk only to the runner, settings, providers, project store |
| Job runner | Starts one job at a time, reads protocol lines, cancels, records | The only code that starts a process |
| Engine adapters | One per engine entry point, run inside a "job host" child process | The only code that knows an engine's flags and lines |
| Engines | The Take Editor's Python and Blender scripts, copied in as they are | Not edited, except seven face-detector lines (stream E) |
| Providers | One layer for every AI: Claude Code login, Anthropic, OpenAI-compatible (incl. local), Gemini, No AI | Nothing is sent without a yes |
| Storage | Project folders, settings (config folder), keys (system keychain), tools, models and caches (data folder) | Only the UI process writes project.json |

## Process model
1. **UI process.** Python 3.13 with PySide6. Holds the window, the project store, settings, the provider layer and
   the AI relay (worker threads). Never runs an engine, never blocks on one.
   Why: the trial froze 56 ms at most with the engine in a child process.
2. **Job host** (child of the UI, one per job). `python -u -m studio.jobs.host <job.json>`. The same Python binary
   as the UI, with the engine packages added by PYTHONPATH. It runs the adapter, starts the engine, turns the
   engine's lines into protocol lines and answers the engine's questions.
   Why a host: adapters are tested with no window, from recorded engine output, and cannot take the window down.
3. **Engine** (child of the host). The same Python binary: `python -u make_edit.py ...`.
4. **Blender** (child of the engine, started by the engine itself as today). Blender's own Python runs the
   `-P` scripts. We cannot choose that Python and do not try.

**Two Pythons in all:** ours (3.13, signed by its publisher, in the installer) and Blender's.
Why one of ours: one binary to ship, sign and update. The heavy part (PyTorch, transformers, scipy) is a
separate folder of packages, the "engine site", on PYTHONPATH for job hosts only.
Why 3.13: the engines and the trial both ran on it.

## What ships, what downloads
- **Installer (target under 500 MB):** Python, PySide6, the app, the engine scripts, the face model, a sample take.
- **First-run download, with progress, resumable, checked by hash:** the engine site (PyTorch build picked for the
  machine: NVIDIA, plain processor, or Apple Silicon), the three models (2.2 GB, straight from Hugging Face as
  setup.ps1 does today), Blender 5.2 LTS (straight from blender.org, unchanged).
  Why: a 5 GB installer is slow to sign, host and update; the right PyTorch depends on the machine; and we
  redistribute nobody's binaries.

## Where Blender and ffmpeg sit, and how they are found
- Folders: Windows `%LOCALAPPDATA%\Studio\`, Mac `~/Library/Application Support/Studio/`, each with
  `runtime\blender\<version>\`, `runtime\engine-site\`, `models\hf-cache\`, `cache\`, `logs\`.
- **Blender:** found in this order: the path in settings (advanced), then the downloaded one. Its version is read
  once (`blender --version`) and must be 5.2.x. The app does not search the computer for other Blenders: a wrong
  version fails in odd ways. The host hands it to engines as `TELEPROMPTER_BLENDER`, which every engine reads
  first (verified in make_edit, plan_edit, qa_edit, depth_take, fit_look, review_run, broll_apply, music_find).
- **ffmpeg:** not on the make-a-video path: Blender encodes with its own built-in ffmpeg. A separate one is
  needed only by ffmpeg_render.py and (INSTALL.md) the timeline export; Phase 1 offers neither. The app looks
  for one (settings, then `runtime\ffmpeg\`), reports it, ships none. Which build to ship is a Phase 2 decision.
- **Other paths engines assume** are set by the host as environment variables, no engine edit: `HF_HOME`,
  `HF_HUB_OFFLINE=1`, `TELEPROMPTER_DEPTH`, `PATH` (our Python first, because edit_take.py falls back to a
  program named `python`), and on Mac `LOCALAPPDATA` (engines use it for caches).

## Cancel
The person presses Stop. The runner writes `CANCEL` to the host. The host kills the engine and everything under
it (Blender included), prints `CANCELLED`, exits. If that takes over 5 seconds the runner kills the host's whole
process tree itself. Windows: the host starts in a Job Object that dies with it. Mac: its own process group.
Engines have no gentle stop, so cancel is a kill. That is safe because every build writes into a **new** folder
(`edit_v003`) that the project does not point at until the job ends `DONE`.

## Crash
- **Engine or Blender dies:** the host reports `FAILED <the engine's last sentence>`. The full output is in the
  job's log. The project still points at the last good edit.
- **Host dies:** the runner sees the process end with no final line and shows "stopped without a result".
- **The app dies or is killed:** the host notices (Job Object on Windows, lost parent on Mac) and stops the
  engine, so no Blender renders on unseen. At next start a job still marked "running" becomes "interrupted",
  its folder is kept and labelled, and the person is told in one sentence.
- **The app's own fault:** written to `logs\app.log`; the next start offers the log folder. Nothing is sent.
- **Power loss while writing project.json:** it is written to a temporary file and swapped in; the previous
  copy stays as `project.json.bak`.

## Choices and reasons, in one place
| Choice | Reason |
|---|---|
| Engines as child processes, never imported | They are scripts that run top to bottom and call `sys.exit` |
| One job at a time | The engines share caches by take name; a queue is Phase 3 |
| AI through a relay on 127.0.0.1 | One place for consent, cost and keys; engines never hold a key |
| One face detector on both systems | Same cut on Windows and Mac; one thing to test |
| Plain signed Python, not a frozen exe (first choice) | The shape the trial ran under Smart App Control. Stream D's first spike proves it |

## Not verified
- Anything on a Mac: Blender headless with these scripts, signing, the first-run downloads.
- That downloaded PyTorch files load under Smart App Control on other PCs (they do on this one).
- The `python` fallback in edit_take.py through PATH.
- That the new face detector's boxes suit the engines' thresholds.
- Speed with no NVIDIA card: the engines use CUDA or the plain processor, never Apple's graphics chip.
- That reviews through the relay match today's direct Claude Code reviews.
