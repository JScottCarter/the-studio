# The Studio for Windows

People get a zip, `Studio-<version>.zip` (`build.py --zip`): download, **Extract All**, double-click **Open the Studio**.
It holds no program made here. **Open the Studio** is Python's own `pythonw.exe`, unchanged under another name, so it
keeps its publisher's signature. On a test PC with Smart App Control on, the unsigned installer below was blocked and
the zip opened (Dec 24, 2026: two builds, one run of each). Windows can still block a file on some PCs. Never ask people
to turn the protection off.

- **Extract All comes first.** Opened inside the zip, the program cannot find its libraries. `Extract All first.txt` in
  the zip says so, and so must every page that links to it.
- **Few files,** because Extract All is slow for each: Python's own library is one file (`python313.zip`).
- **Removing it** is deleting the folder. The downloaded parts and the settings are in `%LOCALAPPDATA%\Studio` and
  `%APPDATA%\Studio`. Projects are in Documents, unless the person chose another folder.

## The installer

One file, `Studio-Setup-<version>.exe`. The person double-clicks it, presses **Install**, then **Finish**. It needs no
administrator rights and no other program. The Studio goes to `%LOCALAPPDATA%\Programs\Studio` and the Start menu.
The parts for making videos are not in it: the Studio shows their size and fetches them when **Get the parts** is pressed.

| File | What |
|---|---|
| `build.py` | gathers Python, the libraries and the app, then makes the zip and the installer. Every download is checked by SHA-256 |
| `requirements.lock` | the libraries it ships, one version each |
| `build-tools.lock` | what the build machine needs (pefile, Pillow): `python -m pip install --require-hashes --only-binary=:all: -r packaging/windows/build-tools.lock` |
| `Studio.iss` | what the installer does, for Inno Setup |
| `Studio.pyw` | what the Start menu opens. A start that fails shows a message and writes `logs\start.log` |
| `start_here.py` | what **Open the Studio** in the zip runs |
| `own_python.py` | keeps another Python 3.13 on the computer out of the zip's Python |
| `check_zip.py` | unzips the Studio and opens it. Only for a throwaway machine |
| `../../tests/studiotest/drive.py` | drives an unzipped Studio without a mouse: parts, a refused folder, a short video, every page. Only for a throwaway machine |
| `check_installer.py` | installs, opens, updates and removes the Studio. Only for a throwaway machine |

`.github/workflows/build.yml` runs both scripts on a fresh Windows machine and keeps the installer with the run.
It publishes nothing.

- **Python** is the publisher's own build from nuget.org, not Blender's: it has `pythonw.exe`, which opens no command window.
- **Child processes** are started with `python.exe` beside it (`studio.core.paths.python_program`). Without a console of
  their own to pass on, Blender and other console programs would each open one.
- **Qt** is cut to the modules in `QT_MODULES`. A new `from PySide6.Qt...` import needs its module added there.
- **Removing it** leaves videos, projects and settings alone, and asks before it removes the downloaded parts.
- **A new library version** needs its new SHA-256 in the lock. numpy and Pillow must match the pack list; a test checks.
- **The first start** is slow on a slow computer, because Windows checks each new library. The installer starts the
  Studio's libraries once (`Studio.pyw --warm`) while its own progress bar shows, so the person does not wait later.
- **An update or removal while the Studio is open** asks for it to be closed first (`AppMutex`).
- **The program folder is replaced whole** by an update, so the shortcut starts outside it and the Studio refuses that
  folder as a place for videos.
- **Licence texts and source addresses** are in `LICENSE`, `NOTICE.md` and `packaging/licences`, and are installed.
- **Not signed,** so Smart App Control can block it, with no way to run it anyway. That is why people get the zip.
