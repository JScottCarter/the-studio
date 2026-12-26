@echo off
rem Drag the chosen takes (one per segment) onto this file. They are joined in FILE-NAME order,
rem trimmed to the first and last word, cleaned with the Sound check's voice settings (voice_profile.json beside the
rem takes), pauses tightened (add --no-trim after --clean below to keep the pauses as spoken), set to -16 LUFS, and saved
rem as podcast.wav + podcast.mp3 in a "podcast" folder beside the takes folder, with a transcript and podcast.json, which
rem lists possible misspeaks to check by ear. Music: also drop a file named music... (played on its own after
rem part 1) and / or bed... (quietly under the voice); set where and how loud on the MUSIC line below.
rem Name segment scripts part1, part2, ... so the order is right.
if "%~1"=="" (echo Drag one take per segment onto this file. & pause & exit /b)
set "PY=%~dp0..\Blender\tts\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%~dp0tts\.venv\Scripts\python.exe"
set MUSIC=--music-after 1 --music-start 0 --music-len 600 --music-db -2 --bed-db -24
rem A dragged path with an ampersand in it and no space arrives cut in two (Windows does not quote it). The whole
rem command line is still in CMDCMDLINE: drop_args.py reads the dragged paths from there. Typed at a prompt, %* is used.
setlocal EnableDelayedExpansion
set "TE_DROP=!cmdcmdline!"
set "TE_BAT=%~nx0"
if "!TE_DROP:%~nx0=!"=="!TE_DROP!" goto typed
"%PY%" "%~dp0drop_args.py" edit_podcast.py --sort --clean --name podcast %MUSIC%
echo.
if errorlevel 1 (echo It did not finish: see the lines above. No podcast was made.) else (echo Done. Check the length in the last line above against 7-9 minutes.)
pause
rem "exit", not "exit /b": the rest of a path cut at an ampersand must not be run as a command after this file ends.
exit
:typed
setlocal DisableDelayedExpansion
"%PY%" "%~dp0edit_podcast.py" --sort --clean --name podcast %MUSIC% %*
echo.
if errorlevel 1 (echo It did not finish: see the lines above. No podcast was made.) else (echo Done. Check the length in the last line above against 7-9 minutes.)
pause
