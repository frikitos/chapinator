; Inno Setup script for I Suppose Chapinator (compiled by build\build.py).
; Per-user install: no administrator approval needed.

#define AppName "I Suppose Chapinator"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceDir
  #error SourceDir must point at the PyInstaller dist\Chapinator folder
#endif
#ifndef OutputDir
  #define OutputDir "."
#endif

[Setup]
AppId={{8C2B7E4A-5D1F-4C2B-9E33-1A7C0D6F2B91}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Chapinator
DefaultDirName={autopf}\Chapinator
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=Chapinator-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\Chapinator.exe
UninstallDisplayName={#AppName}
CloseApplications=yes
RestartApplications=no
#ifdef IconFile
SetupIconFile={#IconFile}
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\Chapinator.exe"
Name: "{group}\{#AppName} setup wizard"; Filename: "{app}\Chapinator.exe"; Parameters: "--wizard"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Chapinator.exe"; Tasks: desktopicon

[Registry]
; Chapinator may add a one-time "reopen after restart" entry while installing VB-CABLE.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\RunOnce"; ValueName: "ISupposeChapinator"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\Chapinator.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Settings, downloaded speech model and logs. VB-CABLE (if installed) is left alone;
; remove it from Windows Settings > Apps if you no longer want it.
Type: filesandordirs; Name: "{userappdata}\ISupposeChapinator"
Type: filesandordirs; Name: "{localappdata}\ISupposeChapinator"
