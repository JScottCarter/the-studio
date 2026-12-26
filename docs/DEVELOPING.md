# Developing the Studio

What the app is, and how to install it, is in the [README](../README.md). This page is for working on the code.

A test build of the Windows zip comes from the `build` workflow. GitHub puts `Studio-<version>.zip` inside a second zip,
`Studio-zip.zip`: extract that one first. How the zip and the installer are made: [packaging/windows](../packaging/windows/README.md).

**Contributing.** Your change goes out under GPL-3.0-or-later, with the additional permission at the top of
[NOTICE.md](../NOTICE.md). Say in the pull request that you agree to both. A new library, model, font or picture needs its row in
NOTICE.md in the same change. Never commit recordings, keys, or paths from your own computer.

## Edit on the Windows development PC

Double-click **Studio Local.vbs** to open Studio without a command window. This uses
Windows Script Host, the app's Python environment, the existing Blender 5.2.3
installation, and the Python environment and cached models under Blender/tts.
Studio Local downloads no setup packs and does not show the first-run tour. Existing links to **Studio Local.bat** still work,
but Windows may briefly show a command window for the batch file.
Use **Settings → Help → Show log** to find the app log. Each processing job keeps
its own event and engine logs under the project's **jobs** folder.
Choose **New video**, bring in a recording, then choose **Edit** and **Make the video**.
Open an existing project to continue a previous edit. Stop keeps the last completed version.
The local launcher needs the app environment below. For other folder layouts or
systems without Windows Script Host, run this from the activated app environment

    python -m studio --local-edit "<Blender project folder>" "<path to blender.exe>"

No AI is the default. The local editor can prepare a review and asks before sending.
Claude Code and Codex each passed a live Windows [provider test](../studio/providers/README.md)
with an existing subscription sign-in. Metered reviews remain disabled.
The preview command below (`--preview`) uses simulated services.
Keep preview projects separate from real work because its output files are placeholders.

For a full offline reference render, supply the same two paths to
`python tests/e2e/render_window.py`. It copies the reference recording to a new folder
under out/ and runs the Edit screen offscreen. The reference media stays outside Git.

## Models, tools and local test data

The Windows local launcher uses an existing installation. The [pack manifest](../packaging/packs/packs.json)
lists the versions and checksums used by Studio's setup tools.

| Component | Official source | Purpose |
|---|---|---|
| Blender | [Blender releases](https://download.blender.org/release/Blender5.2/) | Rendering the edit |
| FFmpeg | [FFmpeg downloads](https://ffmpeg.org/download.html) | Recording, audio and video processing. The Windows build is [gyan.dev's](https://www.gyan.dev/ffmpeg/builds/) |
| Whisper Small English | [OpenAI](https://huggingface.co/openai/whisper-small.en) | Speech transcription |
| Wav2Vec2 | [Facebook](https://huggingface.co/facebook/wav2vec2-large-960h-lv60-self) | Word timing |
| Depth Anything V2 Small | [Depth Anything](https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf) | Background depth and blur |
| Moonshine streaming tiny | [Moonshine AI](https://huggingface.co/moonshine-ai/moonshine-streaming-tiny) | Following the voice in the script strip |
| DPDFNet and dereverb_room | [Ceva](https://huggingface.co/Ceva-IP/DPDFNet), [audiojs](https://huggingface.co/audiojs/dereverb-room) | Noise and echo out of a voice |
| Robust Video Matting | [its releases](https://github.com/PeterL1n/RobustVideoMatting/releases/tag/v1.0.0) | Finding the person, for a soft background |
| ONNX Runtime | [PyPI](https://pypi.org/project/onnxruntime/1.32.0/) | Running the three networks above |
| Silero VAD | [Silero](https://github.com/snakers4/silero-vad) | Finding speech. Its weights are in the repository |
| YuNet | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | Bundled [default face detector](../studio/faces/README.md) |

You can edit your own footage without the developer's test recordings. Keep recordings,
extracted frames, calibration data and renders outside Git. Tests that require private
reference media skip when it is absent. See the [reference test guide](../tests/reference/README.md)
for the local folder layout.

## Run it (developers)

From the top folder, with a Python 3.13 that has PySide6:

    python -m studio                      opens the Studio: first run, its parts, then real video jobs
    python -m studio --preview            opens the simulated preview: nothing is downloaded or made
    python -m studio --selftest start     opens the preview, writes out\selftest_start.json, closes by itself
    python tests\run_tests.py             runs the automated suite through pytest

The Studio downloads nothing until **Get the parts** is pressed. That is about 6.7 GB on a Windows PC with an
NVIDIA card, 3.8 GB on one without, and 3.1 GB on a Mac. When the parts are here, each one is started once
(`studio/setup/load_check.py`). If one does not start, or Windows blocks it, the Studio names it and **Make the video**
stays off. Two limits today. The engine for computers without an NVIDIA card was installed on a clean Windows 11 virtual machine; the
one for NVIDIA cards was not. On a Mac, everything that makes or reads video or sound needs your own ffmpeg, chosen in
Settings under Advanced, and the camera lock, raw microphones, global keys and hiding the strip are Windows only. On
Windows ffmpeg is one of the parts.

The Studio uploads nothing. **Publish** shows where the finished video is, and the steps for posting it on YouTube, TikTok
and Instagram by hand.

Where Smart App Control blocks unsigned Pythons, make the environment from Blender's signed Python:

    cd "C:\Tools\blender-5.2.3"
    copy blender.crt\vcruntime140*.dll 5.2\python\bin
    copy blender.crt\msvcp140*.dll 5.2\python\bin
    cd <this folder>
    "C:\Tools\blender-5.2.3\5.2\python\bin\python.exe" -m venv .venv
    .venv\Scripts\python.exe -m pip install PySide6-Addons opencv-python-headless Pillow keyring pytest

The two copy lines matter on a new PC: without Microsoft's runtime files beside it, Blender's Python does not start.

Use `python tests/run_tests.py -v` to see individual test names.

## Where things are

| Folder | What | Who |
|---|---|---|
| `docs/contracts/` | the three contracts, frozen at version 1, and AMENDMENTS.md | a change is a pull request every stream owner reads |
| `studio/core/` | paths, safe file writes, the log, version numbers | tech lead |
| `studio/core/fakes/` | a fake job runner, fake providers and settings, a fake setup | tech lead. Streams build on these until the real ones land |
| `studio/shell`, `rooms`, `project`, `__main__.py` | the window and the project store | stream A |
| `studio/jobs` | the job runner and the engine adapters | stream B |
| `studio/settings`, `providers` | settings, keys, the AI layer | stream C |
| `studio/setup`, `packaging/` | first-run downloads, installers | stream D |
| `studio/faces`, `engines/PATCHES.md` | the face detector | stream E |
| `engines/takeeditor/` | the Take Editor's scripts at commit e7a4e03, with HASHES.txt | changes and new files are listed in engines/PATCHES.md |
| `studio/look`, `studio/light`, `studio/camera2` | picture styles without Blender, the light check, the second camera | amendments 23 to 25 in docs/contracts |
| `docs/` | the [podcast](PODCAST.md), [pictures and music](PICTURES_AND_MUSIC.md) and [edit description](EDIT_DESCRIPTION.md) files |
| `tests/` | the test runner, fake engine, recorded engine output | stream F (Step 0 made the first pieces) |

No file belongs to two streams. What a stream needs from another it gets through a contract or a fake.

## Rules that hold everywhere

- Nothing of the person's is sent anywhere without a yes, each time. "No AI" sends nothing to an AI; a picture
  search sends its words to the picture libraries after a yes.
- A key is never in a file the app writes.
- The app never deletes a recording the person kept or a finished video.
- Work that makes a video runs as a job, in a process of its own. Recording, the previews and the sound check start their own helpers.
