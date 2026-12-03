; Inno Setup Script for Elicius Energy Offline USB Datalogger
; Produces: offline_desktop/dist_installer/Elicius_Energy_Offline_Setup.exe

#define MyAppName "Elicius Energy Offline Datalogger"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Elicius Energy / Lakshmi Electrical Drives Limited"
#define MyAppExeName "EliciusEnergyOffline.exe"

[Setup]
AppId={{8E94A2F4-7B1D-4E53-9F6A-2C81E71B44D0}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\EliciusEnergyOffline
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist_installer
OutputBaseFilename=Elicius_Energy_Offline_Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\EliciusEnergyOffline\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\EliciusEnergyOffline\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
