#ifndef MyAppVersion
  #define MyAppVersion "0.6.1"
#endif


#define MyAppName "FlitKey"
#define MyAppPublisher "FlitKey contributors"
#define MyAppExeName "FlitKey.exe"

[Setup]
AppId={{9B0E7E77-2D82-4D3A-9D0A-3EE3D1D2C3F1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\FlitKey
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=..\dist\windows
OutputBaseFilename=FlitKey-Setup-{#MyAppVersion}-x64
SetupIconFile=..\build\windows\flitkey.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
AppMutex=FlitKey_SingleInstance_Mutex
CloseApplications=force
CloseApplicationsFilter=*.exe
Compression=lzma
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "..\build\windows\dist\FlitKey\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "FlitKey"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch FlitKey"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
