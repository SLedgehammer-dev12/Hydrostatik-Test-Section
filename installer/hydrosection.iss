#ifndef MyAppVersion
  #define MyAppVersion "1.2.2"
#endif

[Setup]
AppId={{8E4C7A91-5D32-4B8E-9A14-7C2F6E9D3A55}
AppName=HydroSection
AppVersion={#MyAppVersion}
AppVerName=HydroSection v{#MyAppVersion}
AppPublisher=HydroSection - Boru Hatti Hidrostatik Test Bolumleme
DefaultDirName={autopf}\HydroSection
DefaultGroupName=HydroSection
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
CloseApplications=force
OutputDir=..\release
OutputBaseFilename=HydroSection-v{#MyAppVersion}-Windows-x64-Setup
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\icons\HydroSection.ico
UninstallDisplayIcon={app}\HydroSection.exe
#if VER >= EncodeVer(6,3,0)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#else
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
#endif

[Languages]
#if FileExists(AddBackslash(CompilerPath) + "Languages\Turkish.isl")
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\HydroSection\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\HydroSection"; Filename: "{app}\HydroSection.exe"
Name: "{autodesktop}\HydroSection"; Filename: "{app}\HydroSection.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HydroSection.exe"; Description: "{cm:LaunchProgram,HydroSection}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM HydroSection.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM "HydroSection-v*.exe"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;
