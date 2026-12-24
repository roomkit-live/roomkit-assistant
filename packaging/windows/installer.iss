; The Windows installer, made with Inno Setup from the folder PyInstaller builds.
; From the repository root:
;   ISCC /DAppVersion=1.2.3 packaging\windows\installer.iss
; It installs for the current user, so Windows never asks for an administrator.

#ifndef AppVersion
  #error Give the version: ISCC /DAppVersion=1.2.3 packaging\windows\installer.iss
#endif
#ifndef Source
  #define Source "..\..\dist\roomkit assistant"
#endif
#define AppName "roomkit assistant"
#define AppExe AppName + ".exe"
#define Site "https://github.com/roomkit-live/roomkit-assistant"

[Setup]
; Never change AppId: an update finds the installed version by it.
AppId={{32C3D182-D563-47B7-8D40-9407218CCAD7}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=roomkit
AppPublisherURL={#Site}
AppSupportURL={#Site}/issues
AppUpdatesURL={#Site}/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
ShowLanguageDialog=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
; An update quits the running app first: Windows locks the files it uses.
CloseApplications=yes
RestartApplications=no
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
OutputDir=..\..\dist
OutputBaseFilename=roomkit-assistant-Windows-Setup

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[CustomMessages]
en.QuitFirst=roomkit assistant is running. Right-click its icon near the clock and choose Quit, then click Retry.
fr.QuitFirst=roomkit assistant est ouvert. Faites un clic droit sur son icône près de l'horloge et choisissez Quit, puis cliquez sur Réessayer.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Modules of the previous version would still be imported, and its metadata read.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The program only: conversations, settings and keys stay.
Type: filesandordirs; Name: "{app}\_internal"

[Code]
function AppRunning: Boolean;
var
  App: TFileStream;
begin
  Result := False;
  if FileExists(ExpandConstant('{app}\{#AppExe}')) then
    try
      // Windows refuses to open the program of a running app for writing.
      App := TFileStream.Create(ExpandConstant('{app}\{#AppExe}'), fmOpenReadWrite or fmShareExclusive);
      App.Free;
    except
      Result := True;
    end;
end;

// The uninstaller does not close the app itself: it would leave half of it behind.
function InitializeUninstall: Boolean;
begin
  Result := True;
  while Result and AppRunning do
    Result := SuppressibleMsgBox(CustomMessage('QuitFirst'), mbError, MB_RETRYCANCEL, IDCANCEL) = IDRETRY;
end;
