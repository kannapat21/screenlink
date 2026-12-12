; Inno Setup script: one-click installer for ScreenLink (Windows)
; Built by CI:  iscc packaging\windows\ScreenLink.iss
#define AppVersion GetEnv("SCREENLINK_VERSION")
#if AppVersion == ""
  #define AppVersion "2.4.0"
#endif

[Setup]
AppId={{6C1F6E3A-6E1B-4D3C-9B8E-5C2B7A1D4F10}
AppName=ScreenLink
AppVersion={#AppVersion}
AppPublisher=ScreenLink
DefaultDirName={autopf}\ScreenLink
DefaultGroupName=ScreenLink
DisableProgramGroupPage=yes
OutputDir=..\..\dist
OutputBaseFilename=ScreenLink-Setup-{#AppVersion}
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\ScreenLink.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
LicenseFile=..\..\LICENSE

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: checkedonce

[Files]
Source: "..\..\dist\ScreenLink\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\ScreenLink"; Filename: "{app}\ScreenLink.exe"
Name: "{autodesktop}\ScreenLink"; Filename: "{app}\ScreenLink.exe"; Tasks: desktopicon

[Run]
; Allow the AirPlay engine through Windows Firewall on EVERY network type: Windows
; marks most home Wi-Fi as "Public", where a private-only rule silently blocks the
; iPhone. First remove old rules for the engine, incl. "block" rules Windows creates
; when someone pressed Cancel on the firewall prompt.
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=all program=""{app}\_internal\engine\bin\uxplay.exe"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""ScreenLink AirPlay"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""ScreenLink AirPlay"" dir=in action=allow program=""{app}\_internal\engine\bin\uxplay.exe"" profile=any enable=yes"; Flags: runhidden
Filename: "{app}\ScreenLink.exe"; Description: "Open ScreenLink"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""ScreenLink AirPlay"""; Flags: runhidden; RunOnceId: "fw"
