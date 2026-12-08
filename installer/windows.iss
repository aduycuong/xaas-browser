; The Windows installer: XaasBrowser-Setup.exe, made by build.py from dist\XaasBrowser (Inno Setup 6).
; Installs for the current user only (no administrator rights), in %LOCALAPPDATA%\Programs\XAAS Browser, with a Start
; menu shortcut, "start with Windows" (on by default) and an uninstaller in Settings > Apps. The app's data
; (%LOCALAPPDATA%\XaasBrowser: pairing, its Chrome profile, logs) stays on uninstall unless the person removes it.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\XaasBrowser"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{6F1B7C2E-4D8A-4E5B-9C3F-2A7D8E1B5C40}
AppName=XAAS Browser
AppVersion={#AppVersion}
AppVerName=XAAS Browser {#AppVersion}
AppPublisher=XAAS
AppPublisherURL=https://xaas.im
AppSupportURL=https://github.com/aduycuong/xaas-browser
DefaultDirName={autopf}\XAAS Browser
DefaultGroupName=XAAS Browser
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=XaasBrowser-Setup
SetupIconFile=..\build\xaas-browser.ico
UninstallDisplayIcon={app}\XaasBrowser.exe
UninstallDisplayName=XAAS Browser
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Closes a running XAAS Browser before files are replaced or removed.
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "startup"; Description: "Start XAAS Browser when Windows starts"; GroupDescription: "Options:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\XAAS Browser"; Filename: "{app}\XaasBrowser.exe"
Name: "{group}\Uninstall XAAS Browser"; Filename: "{uninstallexe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "XAAS Browser"; ValueData: """{app}\XaasBrowser.exe"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
Filename: "{app}\XaasBrowser.exe"; Description: "Open XAAS Browser now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
