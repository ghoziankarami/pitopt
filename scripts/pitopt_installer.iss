; SPDX-License-Identifier: AGPL-3.0-only
; Copyright (c) 2026 Orebit (Ghozian Islam Karami)
; Inno Setup installer script for PitOpt Windows desktop app (per-user install, no Admin required).

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\.tmp-build\dist\PitOpt"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif
#ifndef OutputBase
  #define OutputBase "PitOpt-Setup-windows-x64"
#endif

[Setup]
AppId={{8F3A4D1E-5B72-4E9C-A612-2D8F9E4A1B3C}
AppName=PitOpt
AppVersion={#AppVersion}
AppPublisher=Orebit
AppPublisherURL=https://orebit.id/pitopt
AppSupportURL=https://github.com/ghoziankarami/pitopt/issues
DefaultDirName={localappdata}\Programs\PitOpt
DefaultGroupName=PitOpt
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBase}
SetupIconFile=..\assets\icons\PitOpt.ico
UninstallDisplayIcon={app}\PitOpt.exe
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PitOpt"; Filename: "{app}\PitOpt.exe"
Name: "{autodesktop}\PitOpt"; Filename: "{app}\PitOpt.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PitOpt.exe"; Description: "{cm:LaunchProgram,PitOpt}"; Flags: nowait postinstall skipifsilent
