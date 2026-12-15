#ifndef MyAppVersion
  #define MyAppVersion "0.5.4"
#endif

[Setup]
AppId={{8C6F2E1A-5B3D-4A9E-9F1C-2D7E8A4B6C10}
AppName=ObyG
AppVersion={#MyAppVersion}
AppPublisher=HunderBlade
AppPublisherURL=https://github.com/HunderBlade/ObyG
DefaultDirName={autopf}\ObyG
DefaultGroupName=ObyG
AllowNoIcons=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
OutputDir=..\dist
OutputBaseFilename=ObyG-Setup
SetupIconFile=icon.ico
CloseApplications=force
CloseApplicationsFilter=*.exe
RestartApplications=no
UninstallDisplayIcon={app}\ObyG.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\ObyG\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ObyG"; Filename: "{app}\ObyG.exe"
Name: "{autodesktop}\ObyG"; Filename: "{app}\ObyG.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ObyG.exe"; Description: "{cm:LaunchProgram,ObyG}"; Flags: nowait postinstall skipifsilent runasoriginaluser
Filename: "{app}\ObyG.exe"; Flags: nowait skipifnotsilent runasoriginaluser
