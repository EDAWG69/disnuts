; DisnutsSetup.exe: installs dist\disnuts.exe (built by build.ps1), compiled with Inno Setup 6 (free).
;   ISCC.exe /DMyVersion=0.6.0 installer\disnuts.iss      (build.ps1 does this)
;
; What it does, all visible in this file:
;   * copies disnuts.exe to Program Files\Disnuts (only administrators can change it there, which
;     matters because the tunnel service runs it as SYSTEM)
;   * Start menu + optional desktop shortcut, optional "start with Windows" (this user)
;   * registers the disnuts:// link handler (disnuts.exe open-link "<link>", which asks before
;     replacing an existing invite)
;   * registers and starts the DisnutsTunnel service (disnuts.exe tunnel-service --install), so
;     friends never see an admin prompt when they open Disnuts; see SECURITY.md
;   * opens Disnuts at the end as the normal (not elevated) user, which picks up the invite the
;     join page copied
; The uninstaller stops and removes the service, the link handler and the files. Each person's
; own settings (%LOCALAPPDATA%\Disnuts) are left alone.

#ifndef MyVersion
  #define MyVersion "0.0.0"
#endif

[Setup]
AppId={{6F0C2D7E-4B8A-4C5B-9E7D-D15A75C0B1E5}
AppName=Disnuts
AppVersion={#MyVersion}
AppVerName=Disnuts {#MyVersion}
AppPublisher=Disnuts
AppPublisherURL=https://github.com/EDAWG69/disnuts
DefaultDirName={autopf}\Disnuts
DefaultGroupName=Disnuts
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
PrivilegesRequired=admin
UsedUserAreasWarning=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=DisnutsSetup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\disnuts.exe
UninstallDisplayName=Disnuts
CloseApplications=yes
VersionInfoVersion={#MyVersion}
VersionInfoProductName=Disnuts
VersionInfoDescription=Disnuts setup

[Tasks]
Name: "desktopicon"; Description: "Put Disnuts on the desktop"
Name: "startup"; Description: "Start Disnuts when Windows starts"; Flags: unchecked

[Files]
Source: "..\dist\disnuts.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; DestName: "THIRD-PARTY-NOTICES.txt"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Disnuts"; Filename: "{app}\disnuts.exe"
Name: "{autodesktop}\Disnuts"; Filename: "{app}\disnuts.exe"; Tasks: desktopicon
Name: "{userstartup}\Disnuts"; Filename: "{app}\disnuts.exe"; Tasks: startup

[Registry]
Root: HKA; Subkey: "Software\Classes\disnuts"; ValueType: string; ValueName: ""; ValueData: "URL:Disnuts invite"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\disnuts"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\disnuts\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\disnuts.exe"",0"
Root: HKA; Subkey: "Software\Classes\disnuts\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\disnuts.exe"" open-link ""%1"""

[Run]
Filename: "{app}\disnuts.exe"; Parameters: "tunnel-service --install"; StatusMsg: "Setting up the Disnuts connection..."; Flags: runhidden waituntilterminated
Filename: "{app}\disnuts.exe"; Description: "Open Disnuts"; Flags: nowait postinstall runasoriginaluser

[UninstallRun]
Filename: "{app}\disnuts.exe"; Parameters: "tunnel-service --uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveDisnutsService"

[Code]
// An update replaces disnuts.exe, which the running service keeps open: stop it first
// (the [Run] step above starts it again with the new file).
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  Exec(ExpandConstant('{sys}\sc.exe'), 'stop DisnutsTunnel', '', SW_HIDE, ewWaitUntilTerminated, rc);
  if rc = 0 then
    Sleep(2000);
  Result := '';
end;
