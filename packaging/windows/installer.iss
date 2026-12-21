; Instalador Inno Setup do LiveView (Windows 11 x64).
; Compilado por packaging/windows/build.ps1 (que passa StageDir/AppVersion/OutputDir).
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "build\windows\dist\LiveView"
#endif
#ifndef OutputDir
  #define OutputDir "dist"
#endif

[Setup]
AppId={{8F6C1D0E-4B7A-4F53-9E3D-6C2A1B9E7A10}
AppName=LiveView
AppVersion={#AppVersion}
AppVerName=LiveView {#AppVersion}
AppPublisher=LiveView contributors
AppPublisherURL=https://github.com/Marcio2AA/liveview
AppSupportURL=https://github.com/Marcio2AA/liveview/issues
DefaultDirName={localappdata}\Programs\LiveView
DefaultGroupName=LiveView
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=LiveView-Setup-{#AppVersion}-x64
SetupIconFile=..\icons\liveview.ico
UninstallDisplayIcon={app}\LiveView.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na Área de Trabalho"; GroupDescription: "Atalhos:"; Flags: unchecked

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LiveView"; Filename: "{app}\LiveView.exe"
Name: "{group}\Desinstalar LiveView"; Filename: "{uninstallexe}"
Name: "{autodesktop}\LiveView"; Filename: "{app}\LiveView.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LiveView.exe"; Description: "Abrir o LiveView"; Flags: nowait postinstall skipifsilent
