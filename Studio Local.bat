@echo off
rem Compatibility for existing links. Open Studio Local.vbs directly to avoid even a brief cmd window.
start "" "%SystemRoot%\System32\wscript.exe" //nologo "%~dp0Studio Local.vbs"
