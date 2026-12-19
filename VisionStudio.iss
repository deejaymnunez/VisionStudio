; Inno Setup script for Vision Studio (VisionStudio).
; Build with:  ISCC.exe VisionStudio.iss   (after PyInstaller has produced the folder dist\VisionStudio, with
; VisionStudio.exe and its _internal folder of libraries)

#define MyAppName "Vision Studio"
; The build workflow passes the real numbers with /DMyAppVersion=26.1 /DMyAppVersionInfo=26.1.0.3; these are only the fallback.
#ifndef MyAppVersion
  #define MyAppVersion "26.0"
#endif
#ifndef MyAppVersionInfo
  #define MyAppVersionInfo "26.0.0.1"
#endif
#define MyAppPublisher "Vision Records"
#define MyAppExeName "VisionStudio.exe"

[Setup]
AppId={{8D2F5B1A-3C47-4E6A-9B10-5F7A2C9E4D31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersionInfo}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf32}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
SetupIconFile=VisionStudio.ico
OutputDir=installer
OutputBaseFilename=VisionStudioSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
UsePreviousPrivileges=no
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; Remove shortcuts left by earlier builds that used the old name.
Type: files; Name: "{autoprograms}\Vision Radio.lnk"
Type: files; Name: "{autodesktop}\Vision Radio.lnk"
; The libraries of the previous build are removed before the new ones are copied, so none are left over.
; Builds before 26.1 build 5 were one file and have no _internal folder; then nothing is removed.
Type: filesandordirs; Name: "{app}\_internal"

[Dirs]
; Playlists live inside the program folder, for example C:\Program Files (x86)\Vision Studio\Playlists,
; and every user is allowed to write to it so the app can save playlists there.
Name: "{app}\Playlists"; Permissions: users-modify
; Logs (one file per day plus errors.log) live next to Playlists, for example C:\Program Files (x86)\Vision Studio\Logs.
Name: "{app}\Logs"; Permissions: users-modify
; Voice tracks recorded in the queue are saved here.
Name: "{app}\VoiceTracks"; Permissions: users-modify
; Live-show recordings (MP3 plus optional cue sheet) are saved here unless another folder is chosen in Settings.
Name: "{app}\Recordings"; Permissions: users-modify
Name: "{app}\Logos"; Permissions: users-modify
; The daily folder report is saved here.
Name: "{app}\Reports"; Permissions: users-modify
; Keyboard layout files (Station Playlist, other automation systems) are kept here.
Name: "{app}\Layouts"; Permissions: users-modify

[Files]
; The whole program folder: VisionStudio.exe plus _internal (Qt, the Vision Browser, FFmpeg and the rest). Installed
; once, it starts in a second or two, where the old one-file program unpacked all of this on every launch.
Source: "dist\VisionStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

; Folder paths and settings are kept across installs and updates, so nothing is cleared here.

[Run]
; Launches the app right after install. Folders are then chosen in the Settings tab.
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
; An update started by the program itself runs silently with /RELAUNCH=1 and opens the program again when it is done.
Filename: "{app}\{#MyAppExeName}"; Flags: nowait runasoriginaluser; Check: RelaunchRequested

[Code]
{ Earlier builds kept playlists in Documents\VisionStudio\Playlists. On install they are moved to the
  program folder (Playlists) and the old Documents\VisionStudio folder is removed. }
procedure MoveOldPlaylists();
var
  OldRoot, OldPlaylists, NewPlaylists, FileName: String;
  FindRec: TFindRec;
begin
  OldRoot := ExpandConstant('{userdocs}\VisionStudio');
  OldPlaylists := OldRoot + '\Playlists';
  NewPlaylists := ExpandConstant('{app}\Playlists');
  if not DirExists(OldRoot) then Exit;
  ForceDirectories(NewPlaylists);
  if DirExists(OldPlaylists) then
  begin
    if FindFirst(OldPlaylists + '\*', FindRec) then
    begin
      try
        repeat
          if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
          begin
            FileName := FindRec.Name;
            if not FileExists(NewPlaylists + '\' + FileName) then
              FileCopy(OldPlaylists + '\' + FileName, NewPlaylists + '\' + FileName, True);
          end;
        until not FindNext(FindRec);
      finally
        FindClose(FindRec);
      end;
    end;
  end;
  DelTree(OldRoot, True, True, True);
end;

function RelaunchRequested(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    MoveOldPlaylists();
end;
