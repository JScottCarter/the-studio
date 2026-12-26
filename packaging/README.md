Stream D owns this folder: windows/ mac/ packs/ sign/. Contract: WORKSTREAMS.md stream D and ARCHITECTURE.md.

The Windows installer is in `windows/` (see its README). It ships Python's own build and puts Microsoft's `msvcp140*.dll`
and `vcruntime140*.dll` beside its `python.exe`. A new Windows does not have them, and the downloaded parts would not start.
