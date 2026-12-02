; Inno Setup script for Ferospark LDM (per-user install, no admin rights needed).
; Built by build-windows.ps1, which passes AppVer, AppSrc, OutDir and Icon.
#define AppName "Ferospark LDM"

[Setup]
AppId={{6C2E7B1A-8F3D-4E52-9B7A-FE05A2B1D0C4}
AppName={#AppName}
AppVersion={#AppVer}
AppVerName={#AppName} {#AppVer}
AppPublisher=Ferospark
AppPublisherURL=https://github.com/matewinslet/LinuxDownloader
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=Ferospark_LDM-{#AppVer}-Windows-x64-Setup
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\{#AppName}.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
LicenseFile={#AppSrc}\LICENSE.txt

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start LDM in the tray when I sign in to Windows (recommended for the browser extension)"; GroupDescription: "Startup:"

[Files]
Source: "{#AppSrc}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; Tasks: desktopicon

[Registry]
; Same value LDM's own View > Start with System toggle writes, so either can undo it.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppName}.exe"" --background"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM ""{#AppName}.exe"" /F"; Flags: runhidden; RunOnceId: "KillLDM"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
