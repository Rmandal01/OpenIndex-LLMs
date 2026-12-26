; Builds Index-Setup.exe. Run packaging\build.ps1 rather than this file directly.
#define Version "0.1.0"

[Setup]
AppId={{6B1F3C2A-8E4D-4F7B-9A51-1D2C3E4F5A6B}
AppName=Index
AppVersion={#Version}
AppPublisher=Index
DefaultDirName={autopf}\Index
DefaultGroupName=Index
DisableProgramGroupPage=yes
; Installs for this Windows user only, so no administrator prompt.
PrivilegesRequired=lowest
OutputDir=..\build\installer
OutputBaseFilename=Index-Setup
SetupIconFile=index.ico
UninstallDisplayIcon={app}\Index.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

; Files a new version no longer has would otherwise stay behind.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\app\Index\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Index"; Filename: "{app}\Index.exe"
Name: "{autodesktop}\Index"; Filename: "{app}\Index.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Index.exe"; Description: "Open Index"; Flags: nowait postinstall skipifsilent

; Uninstalling removes the program only. Conversations stay in %LOCALAPPDATA%\Index
; and API keys stay in Windows Credential Manager, so reinstalling keeps everything.
