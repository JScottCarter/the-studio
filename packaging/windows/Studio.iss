; The Windows installer. SPDX-License-Identifier: GPL-3.0-or-later
; Made by build.py with Inno Setup. For one person, without administrator rights: Install, then Finish.

#define Python "{app}\python\pythonw.exe"

[Setup]
AppId={{8C0B7A52-6E0F-4C0B-9B53-2D1B6E4B7F19}
AppName=The Studio
AppVersion={#Version}
AppVerName=The Studio {#Version}
AppPublisher=Scott Carter
AppPublisherURL=https://github.com/JScottCarter/the-studio
VersionInfoVersion={#Version}
OutputBaseFilename=Studio-Setup-{#Version}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Studio
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
; Qt 6.12 needs Windows 10 version 1809 or later
MinVersion=10.0.17763
WizardStyle=modern
SetupIconFile=..\..\studio\shell\studio.ico
UninstallDisplayIcon={app}\app\studio\shell\studio.ico
Compression=lzma2/max
SolidCompression=yes
; the Studio holds this name while it is open: installing over it or removing it asks for it to be closed first
AppMutex=ScottCarter.Studio
CloseApplications=yes
RestartApplications=no

[Messages]
SetupAppRunningError=The Studio is open.%n%nClose it, then press OK to carry on. Press Cancel to install later.
UninstallAppRunningError=The Studio is open.%n%nClose it, then press OK to carry on. Press Cancel to keep the Studio.
ReadyLabel1=Ready to install The Studio for you on this computer.
ReadyLabel2a=Click Install to carry on.
ReadyLabel2b=Click Install to carry on.%n%nWhen you first open the Studio, it shows the size of the parts it needs for making videos. Nothing more is downloaded until you press "Get the parts".
FinishedHeadingLabel=The Studio is ready
FinishedLabel=The Studio is installed. You can open it from the Start menu at any time.

[InstallDelete]
; A newer version replaces these folders whole, so no file of the older one is left among them.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\The Studio"; Filename: "{#Python}"; Parameters: "-I ""{app}\app\Studio.pyw"""; WorkingDir: "{localappdata}"; \
  IconFilename: "{app}\app\studio\shell\studio.ico"; AppUserModelID: "ScottCarter.Studio"; \
  Comment: "Write, record, edit, review and publish videos"

[Run]
Filename: "{#Python}"; Parameters: "-I ""{app}\app\Studio.pyw"" --warm"; WorkingDir: "{localappdata}"; \
  StatusMsg: "Getting the Studio ready for its first start. This can take a minute or two..."
Filename: "{#Python}"; Parameters: "-I ""{app}\app\Studio.pyw"""; WorkingDir: "{localappdata}"; Description: "Open the Studio now"; \
  Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"

[Code]
{ The parts the Studio fetched are several GB. Only a yes from the person removes them. Videos, projects and
  settings are elsewhere and are never touched. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Data: String;
  Names: array of String;
  I: Integer;
begin
  if Step <> usPostUninstall then Exit;
  Data := ExpandConstant('{localappdata}\Studio');
  if not (DirExists(Data + '\runtime') or DirExists(Data + '\models') or DirExists(Data + '\downloads')
    or DirExists(Data + '\set_aside')) then Exit;
  if SuppressibleMsgBox('Also remove the parts the Studio downloaded? They can take several GB, and the Studio would fetch them '
    + 'again if you install it later.' + #13#10#13#10 + 'Your videos and projects stay either way.',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) <> IDYES then Exit;
  Names := ['runtime', 'models', 'downloads', 'packs', 'cache', 'set_aside'];
  for I := 0 to GetArrayLength(Names) - 1 do DelTree(Data + '\' + Names[I], True, True, True);
end;
