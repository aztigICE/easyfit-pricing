; Inno Setup 6 script for EasyFit Pricing.
; packaging\build.ps1 builds the app first and passes /DAppVersion=<version from main.py>.
;
; Installs for the current Windows user only (no administrator password), into
; %LOCALAPPDATA%\Programs\EasyFit Pricing. The shop data lives separately in
; %LOCALAPPDATA%\EasyFit Pricing and is never touched by installing, updating or uninstalling.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "EasyFit Pricing"
#define AppExe "EasyFit Pricing.exe"

[Setup]
; Keep this AppId forever: it is how a new installer recognises an existing install.
AppId={{9C608BC9-8B5E-418A-B299-71811DA40371}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=EasyFit
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
; main.py holds this mutex while the app is open, so Setup asks to close it first.
AppMutex=EasyFitPricing.Running
OutputDir=..\dist
OutputBaseFilename={#AppName} Setup {#AppVersion}
SetupIconFile=easyfit.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Clear the previous version's libraries so an update never mixes old and new files.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent() then
    MsgBox('EasyFit Pricing was removed. Your items, sales and backups were kept in:' + #13#10 +
           ExpandConstant('{localappdata}\EasyFit Pricing') + #13#10#13#10 +
           'Installing EasyFit Pricing again will pick them up.', mbInformation, MB_OK);
end;
