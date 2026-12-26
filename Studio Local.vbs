' SPDX-License-Identifier: GPL-3.0-or-later
' Blender ships python.exe only. Start it directly with its console hidden.
Option Explicit
Dim shell, files, python, args, status
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
shell.CurrentDirectory = files.GetParentFolderName(WScript.ScriptFullName)
python = ".venv\Scripts\python.exe"
args = " -m studio --local-edit ""..\..\Blender"" ""..\..\Blender\blender-5.2.3\blender.exe"""
If Not files.FileExists(python) Then
    MsgBox "Studio Local needs its Python environment. Check the .venv folder beside this launcher.", vbExclamation, "Studio Local"
    WScript.Quit 1
End If

On Error Resume Next
status = shell.Run(python & args, 0, True)
If Err.Number <> 0 Then
    MsgBox "Windows could not start Studio Local. Check the app folder and permissions.", vbExclamation, "Studio Local"
    WScript.Quit 1
End If
On Error GoTo 0
' Studio shows its own message for an open editor or missing local tools (exit 2).
If status <> 0 And status <> 2 Then
    MsgBox "Studio Local closed unexpectedly. Check the app log under Settings when you reopen Studio.", vbExclamation, "Studio Local"
End If
WScript.Quit status
