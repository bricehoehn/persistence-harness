; The installer and the uninstaller. Compiled by build.py, which gives every value below.
; Per user, no administrator. It puts a version into a folder of its own and names it in
; current.txt as the last act; the version before stays. Nothing is touched before it is proven
; that no run, no machine and nothing else of the program is still at work.
;   /VERYSILENT /SUPPRESSMSGBOXES   without questions; anything that would need one is refused
;   /START                          open the program afterwards (for an update), also when it was refused
;   /IFIDLE                         stop no run: refuse while one works (for an update)
;   /GOBACK                         allow an older version over a newer one without asking
;   /UNPACK /DIR=<empty folder>     only unpack: no entries, no shortcuts (build.py looks at the result)
#ifndef Tree
  #error Compile this with build.py
#endif
; Label: what people see in place of the number, for a preview.
#ifndef Label
  #define Label Version
#endif
#if Test == "1"
  #define Shown Name + " " + Label + " (TEST BUILD)"
#else
  #define Shown Name + " " + Label
#endif
#define Folder "app-" + Version

[Setup]
AppId={#Id}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Shown}
AppPublisher={#Publisher}
#ifdef Address
AppPublisherURL={#Address}
#endif
UninstallDisplayName={#Shown}
UninstallDisplayIcon={app}\{#Name}.exe
VersionInfoVersion={#Version}.0
VersionInfoDescription={#Shown} setup
VersionInfoCompany={#Publisher}
VersionInfoCopyright=Copyright 2026 {#Publisher}
DefaultDirName={userpf}\{#Name}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
SetupArchitecture=x64
MinVersion=10.0.22000
SetupMutex={#Id}.setup
; Programs are asked to end by Host.exe, never ended by Windows' restart manager.
CloseApplications=no
RestartApplications=no
Uninstallable=not Unpacking
CreateUninstallRegKey=not Unpacking
LicenseFile={#Tree}\{#Folder}\licences\LICENSE.txt
SetupIconFile={#Icon}
WizardStyle=modern dynamic
; The same pictures on a light and on a dark ground; one for each size of the screen's letters.
#define Side "setup-side-100.bmp,setup-side-150.bmp,setup-side-200.bmp"
#define Corner "setup-corner-100.bmp,setup-corner-150.bmp,setup-corner-200.bmp"
WizardImageFile={#Side}
WizardImageFileDynamicDark={#Side}
WizardSmallImageFile={#Corner}
WizardSmallImageFileDynamicDark={#Corner}
Compression=lzma2/max
SolidCompression=yes
OutputDir={#Out}
OutputBaseFilename={#SetupName}
; The commit's time (UTC) on every file, so that the same commit gives the same installer.
TouchDate={#Date}
TouchTime={#Time}
#ifdef Sign
SignTool=release
SignedUninstaller=yes
#endif

#if Test == "1"
[Messages]
BeveledLabel=TEST BUILD - not for release
#endif

[Tasks]
Name: desktop; Description: "Put an icon on the &desktop"; Check: FirstTime
Name: signin; Description: "&Start with Windows (in the background, without a window)"; Flags: unchecked; Check: FirstTime

[Files]
Source: "{#Tree}\{#Folder}\*"; DestDir: "{app}\{#Folder}"; Flags: recursesubdirs createallsubdirs ignoreversion touch
Source: "{#Tree}\*"; DestDir: "{app}"; Flags: ignoreversion touch

[Icons]
Name: "{userprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"; WorkingDir: "{app}"; AppUserModelID: "{#Id}"; Check: not Unpacking
Name: "{userprograms}\{#Name} - Emergency stop"; Filename: "{app}\Emergency stop.cmd"; WorkingDir: "{app}"; IconFilename: "{sys}\imageres.dll"; IconIndex: 93; Check: not Unpacking
Name: "{userdesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; WorkingDir: "{app}"; AppUserModelID: "{#Id}"; Tasks: desktop

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#Name}"; ValueData: """{app}\{#Name}.exe"" --hidden"; Tasks: signin

[UninstallDelete]
Type: files; Name: "{app}\current.txt"
Type: files; Name: "{app}\current.txt.new"

[Run]
Filename: "{app}\{#Name}.exe"; Description: "Open {#Name}"; Flags: postinstall nowait skipifsilent; Check: not Unpacking
; A page on this PC, in the user's own browser.
Filename: "{app}\{#Folder}\app\docs\HOW-TO.html"; Description: "Open the how-to"; Flags: postinstall shellexec nowait skipifsilent skipifdoesntexist unchecked; Check: not Unpacking

[Code]
const
  Mark = 'made-by-app.txt';
  Link = $400;
  Nothing = $FFFFFFFF;
  Looks = 5;

var
  Began, Switched, Reopen, AlsoData, Alone, RulesGone: Boolean;
  Kept: String;
  Changing: THandle;

function GetFileAttributes(Name: String): DWORD; external 'GetFileAttributesW@kernel32.dll stdcall';
function MoveFileEx(From, Target: String; Flags: DWORD): Boolean; external 'MoveFileExW@kernel32.dll stdcall';
function OwnSession(Process: DWORD; var Session: DWORD): Boolean; external 'ProcessIdToSessionId@kernel32.dll stdcall';
function OwnProcess: DWORD; external 'GetCurrentProcessId@kernel32.dll stdcall';
function MakeMutex(Security: THandle; Owned: DWORD; Name: String): THandle; external 'CreateMutexW@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean; external 'CloseHandle@kernel32.dll stdcall';

function Asked(Switch: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Switch) = 0 then Result := True;
end;

function Unpacking: Boolean;
begin
  Result := Asked('/UNPACK');
end;

function Data: String;
begin
  Result := ExpandConstant('{localappdata}\{#Name}');
end;

function IsLink(Path: String): Boolean;
var
  Attributes: DWORD;
begin
  Attributes := GetFileAttributes(Path);
  Result := (Attributes <> Nothing) and (Attributes and Link <> 0);
end;

{ While this name is held, neither the launcher nor Host.exe opens (they look for it themselves).
  False: another setup or uninstaller holds it. }
function Hold: Boolean;
begin
  Result := not CheckForMutexes('Local\{#Id}.changing');
  if Result then Changing := MakeMutex(0, 0, 'Local\{#Id}.changing');
end;

procedure Release;
begin
  if Changing <> 0 then CloseHandle(Changing);
  Changing := 0;
end;

{ ---- versions ---- }

{ The program folder. Setup's first pages come before Inno knows it; it is always this one. }
function Home: String;
begin
  if IsUninstaller then Result := ExpandConstant('{app}') else Result := ExpandConstant('{userpf}\{#Name}');
end;

function IsVersion(Name: String): Boolean;
var
  Parsed: Int64;
begin
  Result := (Copy(Name, 1, 4) = 'app-') and StrToVersion(Copy(Name, 5, 99), Parsed);
end;

{ Line 0: the version in use; line 1: the one before it, while the new one has not shown yet that it works. }
function Named(Line: Integer): String;
var
  Lines: TArrayOfString;
begin
  Result := '';
  if LoadStringsFromFile(Home + '\current.txt', Lines) and (GetArrayLength(Lines) > Line) then
    Result := Trim(Lines[Line]);
  if Line = 1 then
    if Pos('previous=', Result) = 1 then Delete(Result, 1, 9) else Result := '';
  if not IsVersion(Result) or not FileExists(Home + '\' + Result + '\Host.exe') then Result := '';
end;

function AnyVersion: Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(ExpandConstant('{app}\app-*'), Found) then
    try
      repeat
        if IsVersion(Found.Name) then Result := True;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

function FirstTime: Boolean;
begin
  Result := not Unpacking and not RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#Id}_is1');
end;

{ ---- proving that nothing is at work ---- }

{ The value of every line of place.txt that is a full path (rules: harness\place.py). False: the file is there
  and cannot be read, or does not say where the machine is; then the look at the programs is strict. }
function Places(var Found: TStringList): Boolean;
var
  Raw: AnsiString;
  Text, Value: String;
  Lines: TStringList;
  Full: Boolean;
  I: Integer;
begin
  Result := True;
  if not FileExists(Data + '\place.txt') then Exit;
  Result := LoadStringFromFile(Data + '\place.txt', Raw);
  if not Result then Exit;
  Result := False;
  Text := UTF8Decode(Raw);
  Lines := TStringList.Create;
  try
    Lines.Text := Text;
    for I := 0 to Lines.Count - 1 do begin
      if (Pos('=', Lines[I]) < 2) or (Pos('#', Lines[I]) = 1) then Continue;
      Value := Trim(Copy(Lines[I], Pos('=', Lines[I]) + 1, 9999));
      if CompareText(Copy(Value, 1, 14), '%LOCALAPPDATA%') = 0 then
        Value := ExpandConstant('{localappdata}') + Copy(Value, 15, 9999);
      StringChangeEx(Value, '/', '\', True);
      Full := (Copy(Value, 2, 2) = ':\') and (Length(Value) > 3) and (Pos('\..', Value) = 0);
      if Full then Found.Add(RemoveBackslashUnlessRoot(Value));
      if Pos('machine=', Lines[I]) = 1 then begin
        Result := Full or (Value = '');
        { The second machine, if there is one, is always beside it. }
        if Full then Found.Add(ExtractFilePath(RemoveBackslashUnlessRoot(Value)) + 'machine-2');
      end;
    end;
  finally
    Lines.Free;
  end;
end;

{ The user's own engine programs, as setup wrote them down (harness\own_engine.py). }
procedure OwnEngines(Found: TStringList);
var
  Name: String;
  Lines: TArrayOfString;
  I: Integer;
begin
  Name := Data + '\storage\engines\programs.txt';
  if not FileExists(Name) then Exit;
  if not LoadStringsFromFile(Name, Lines) then RaiseException('the list of own engines could not be read');
  for I := 0 to GetArrayLength(Lines) - 1 do
    if Trim(Lines[I]) <> '' then Found.Add(Trim(Lines[I]));
end;

function Within(Text: String; Folders: TStringList): Boolean;
var
  I: Integer;
begin
  Result := False;
  { The engine's line names the program itself, not its folder. }
  Text := Lowercase(Text) + '\';
  for I := 0 to Folders.Count - 1 do
    if Pos(Lowercase(AddBackslash(Folders[I])), Text) > 0 then Result := True;
end;

{ Looks through the list of running programs. '' only when it could be read and none of ours is in it.
  Strict, by the same rule as Programs.Look in app\windows\Shared.cs: when the place file does not say where
  engine and machine are, every such program of this session counts, and every ssh with a "keys" folder. }
function Working: String;
var
  Locator, Service, List, One, Value: Variant;
  Folders: TStringList;
  Windows, Name, Plain, Path, Line: String;
  Session, Its, Process: DWORD;
  I: Integer;
  Ours, Whole, Strict: Boolean;
begin
  Result := '';
  Folders := TStringList.Create;
  try
    try
      Strict := not Places(Folders) or (Alone and not FileExists(Data + '\place.txt'));
      Folders.Add(ExpandConstant('{app}'));
      Folders.Add(Data);
      OwnEngines(Folders);
      if not OwnSession(OwnProcess, Session) then RaiseException('the session is not known');
      Windows := ExpandConstant('{win}\');
      StringChangeEx(Windows, '\', '\\', True);
      Locator := CreateOleObject('WbemScripting.SWbemLocator');
      Service := Locator.ConnectServer('.', 'root\cimv2');
      { Windows' own programs are left out here, except those that may work for us: reading each takes time. }
      List := Service.ExecQuery('SELECT ProcessId, SessionId, Name, ExecutablePath, CommandLine FROM Win32_Process'
        + ' WHERE (ExecutablePath IS NOT NULL AND NOT ExecutablePath LIKE "' + Windows + '%") OR Name = "cmd.exe" OR Name = "powershell.exe"'
        + ' OR Name = "ssh.exe" OR Name = "Host.exe" OR Name LIKE "python%" OR Name LIKE "llama-server%" OR Name LIKE "qemu-system%"');
      Whole := False;
      for I := 0 to List.Count - 1 do begin
        One := List.ItemIndex(I);
        Process := One.ProcessId;
        Its := One.SessionId;
        Name := One.Name;
        Value := One.ExecutablePath;
        if VarIsNull(Value) then Path := '' else Path := Value;
        Value := One.CommandLine;
        if VarIsNull(Value) then Line := '' else Line := Value;
        { This program itself must be in the list, or the list is not whole. }
        if Process = OwnProcess then Whole := True;
        { The uninstaller lies in the program folder; an update's setup file lies in the data folder, and has
          "-" for each blank of its name there, as on the page that it was downloaded from. }
        Plain := Name;
        StringChangeEx(Plain, '-', ' ', True);
        if (Process = OwnProcess) or (Pos('unins', Name) = 1) or (Pos('{#StringChange(SetupName, "-", " ")}', Plain) = 1) then Continue;
        Name := Lowercase(Name);
        Ours := Within(Path, Folders);
        { Programs of Windows that work for us are known by what they were started with. }
        if (Name = 'cmd.exe') or (Name = 'powershell.exe') or (Name = 'ssh.exe') or (Pos('python', Name) = 1) or (Name = 'msedgewebview2.exe') then
          Ours := Ours or Within(Line, Folders);
        { One that does not let itself be looked at counts by its name. }
        if (Its = Session) and (Strict or (Path = '')) then
          Ours := Ours or (Pos('llama-server', Name) = 1) or (Pos('qemu-system', Name) = 1);
        if Strict and (Name = 'ssh.exe') then Ours := Ours or (Pos('\keys\', Lowercase(Line)) > 0);
        if (Its = Session) and (Path = '') then
          Ours := Ours or (Name = 'host.exe') or (Name = 'ssh.exe') or (Pos('python', Name) = 1);
        if Ours and (Path = '') and (Its = Session) then
          Name := Name + ' (number ' + IntToStr(Process) + ' in Task Manager; it cannot be looked at and may belong to another program that runs as administrator: close that one first)';
        if Ours and (Pos(Name, Result) = 0) then begin
          if Result <> '' then Result := Result + ', ';
          Result := Result + Name;
        end;
      end;
      if not Whole then RaiseException('the list of programs is not whole');
    except
      Result := 'not known (' + GetExceptionMessage + ')';
    end;
  finally
    Folders.Free;
  end;
end;

{ '' when nothing is at work. What is just ending gets its moment. }
function LookAgain: String;
var
  I: Integer;
begin
  for I := 1 to Looks do begin
    Result := Working;
    if Result = '' then Break;
    Log('At work: ' + Result);
    if I < Looks then Sleep(2000);
  end;
  if Result = '' then Log('Nothing is at work') else Result := 'still there: ' + Result;
end;

{ '' when run, machine, background host and window are proven gone; else what is still there. }
function StillThere(Reason: String): String;
var
  Version, Host, Words: String;
  Code, I: Integer;
  Output: TExecOutput;
begin
  Result := '';
  Alone := False;
  if not AnyVersion and not DirExists(Data) then Exit;
  Alone := True;
  Version := Named(0);
  if Version <> '' then begin
    Host := ExpandConstant('{app}\') + Version;
    Words := '--quit --for-' + Reason;
    if Asked('/IFIDLE') then Words := Words + ' --if-idle';
    try
      if ExecAndCaptureOutput(Host + '\Host.exe', Words, Host, SW_SHOWNORMAL, ewWaitUntilTerminated, Code, Output) then begin
        for I := 0 to GetArrayLength(Output.StdOut) - 1 do Result := Result + Trim(Output.StdOut[I]) + ' ';
        Result := Trim(Result);
        Log('Host.exe: ' + IntToStr(Code) + ' ' + Result);
        { Behind "all gone" stands what the user has to know, if anything. }
        if (Code = 0) and (Reason = 'uninstall') then
          if GetArrayLength(Output.StdOut) > 1 then
            if not UninstallSilent then MsgBox(Trim(Output.StdOut[1]), mbInformation, MB_OK);
        if Code = 0 then Alone := False
        else if (Result <> '') and (Pos('not known', Result) = 0) then Exit;
      end;
    except
      Log(GetExceptionMessage);
    end;
  end;
  { Its word is not enough, and a damaged installation has none to give: the list of programs decides. }
  Result := LookAgain;
end;

function Unchanged(Left: String): String;
begin
  Log('Nothing was changed; ' + Left);
  Result := 'Nothing was changed, because {#Name} is still at work or that could not be ruled out.' + #13#10#13#10
    + '(' + Left + ')' + #13#10#13#10
    + 'Stop the run in the program and try again. If the program does not answer: Start menu, "{#Name} - Emergency stop", '
    + 'then restart the PC and try again.';
end;

{ ---- installing ---- }

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Before, Left: String;
  Installed, This: Int64;
begin
  Result := '';
  if Unpacking then begin
    if (ExpandConstant('{param:DIR}') = '') or DirExists(ExpandConstant('{app}')) then
      Result := '/UNPACK needs /DIR= with a folder that does not exist yet.';
    Exit;
  end;
  if CompareText(ExpandConstant('{app}'), ExpandConstant('{userpf}\{#Name}')) <> 0 then begin
    Result := '{#Name} is always installed in ' + ExpandConstant('{userpf}\{#Name}') + '.';
    Exit;
  end;
  if IsLink(ExpandConstant('{app}')) then begin
    Result := ExpandConstant('{app}') + ' is a link to another place. Nothing was changed.';
    Exit;
  end;
  Before := Named(0);
  if (Before <> '') and StrToVersion(Copy(Before, 5, 99), Installed) and StrToVersion('{#Version}', This)
    and (ComparePackedVersion(This, Installed) < 0) and not Asked('/GOBACK') then
    if WizardSilent or (MsgBox('Version ' + Copy(Before, 5, 99) + ' is installed, which is newer than this one ({#Version}).' + #13#10#13#10
        + 'A run that the newer version has worked on may refuse to start in the older one. Go back all the same?',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES) then begin
      Result := 'Nothing was changed. Version ' + Copy(Before, 5, 99) + ' stays.';
      Exit;
    end;
  WizardForm.PreparingLabel.Caption := 'Closing {#Name}. If a run is at work, it is stopped properly first; that can take some minutes.';
  WizardForm.PreparingLabel.Visible := True;
  WizardForm.Refresh;
  if not Hold then begin
    Result := '{#Name} is being installed or removed by another window just now. Nothing was changed.';
    Exit;
  end;
  Left := StillThere('update');
  if Left <> '' then begin
    Result := Unchanged(Left);
    Release;
    Reopen := Before <> '';
  end;
end;

{ The licence page only when its text is new to this PC. }
function ShouldSkipPage(PageID: Integer): Boolean;
var
  Known: String;
begin
  Result := False;
  if (PageID <> wpLicense) or (Named(0) = '') then Exit;
  Known := Home + '\' + Named(0) + '\licences\LICENSE.txt';
  if FileExists(Known) then Result := GetSHA256OfFile(Known) = '{#Licence}';
end;

procedure RemoveOlder(Keep: String);
var
  Found: TFindRec;
  Folder: String;
begin
  if FindFirst(ExpandConstant('{app}\app-*'), Found) then
    try
      repeat
        Folder := ExpandConstant('{app}\') + Found.Name;
        if IsVersion(Found.Name) and (Found.Name <> '{#Folder}') and (Found.Name <> Keep)
          and FileExists(Folder + '\place-pointer.txt') and not IsLink(Folder) then
          if not DelTree(Folder, True, True, True) then Log('Not removed whole: ' + Folder);
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

{ The data folder is made, or proven, one that no other user of the PC can change (vm\private.py), before
  any part of the program writes into it. }
function DataClosed: Boolean;
var
  Version: String;
  Code: Integer;
begin
  Version := ExpandConstant('{app}\{#Folder}');
  Result := Exec(Version + '\.venv\Scripts\python.exe', '-B -c "import sys; from vm.private import private_folder; private_folder(sys.argv[1])" "' + Data + '"',
    Version, SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  if not Result then Log('The data folder could not be closed to other users: ' + IntToStr(Code));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Before, Text, Current, Why: String;
begin
  if Unpacking then Exit;
  if CurStep = ssInstall then Began := True;
  if CurStep <> ssPostInstall then Exit;
  { Going back means the last version that has shown that it works. }
  Before := Named(1);
  if Before = '' then Before := Named(0);
  Text := '{#Folder}' + #13#10;
  if Before = '{#Folder}' then Before := '';
  if Before <> '' then Text := Text + 'previous=' + Before + #13#10;
  Current := ExpandConstant('{app}\current.txt');
  { Looked at again: copying took a while, and an old version may have been opened by hand. }
  Why := LookAgain;
  if Why <> '' then Why := 'Something of {#Name} was started meanwhile (' + Why + '). Stop it and run this setup again.'
  else if not DataClosed then Why := 'The folder ' + Data + ' belongs to another account, is a link, or can be changed by other users of this PC. '
    + 'Nothing in it was changed. Move it to another place, or take the rights of others away, and run this setup again.'
  { 9: in place of the old one, and on the disk before this goes on. }
  else if not (SaveStringToFile(Current + '.new', Text, False) and MoveFileEx(Current + '.new', Current, 9)) then
    Why := 'The file ' + Current + ' could not be written.';
  Switched := Why = '';
  if Switched then RemoveOlder(Before)
  else SuppressibleMsgBox('Version {#Version} was put in place, but not switched on. ' + Why, mbError, MB_OK, IDOK);
  Release;
  Reopen := Named(0) <> '';
end;

{ Broken off while files were written. }
procedure DeinitializeSetup;
var
  Code: Integer;
  Broken: Boolean;
begin
  Broken := Began and not Switched and (Changing <> 0);
  if Broken then begin
    Release;
    Reopen := Named(0) <> '';
  end;
  { Only here: entries of [Run] come before the switch. An update that was refused or broke off has closed the
    program all the same: then the version in use opens again, and says that the update was not installed. }
  if Reopen and Asked('/START') then
    ExecAsOriginalUser(ExpandConstant('{app}\{#Name}.exe'), '', ExpandConstant('{app}'), SW_SHOWNORMAL, ewNoWait, Code);
  if Broken then
    SuppressibleMsgBox('The installation was not finished. Your runs, models and settings were not touched. If this version was installed before, '
      + 'its files may be damaged now: run this setup again to repair them. Another version stays in use as it was.', mbError, MB_OK, IDOK);
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := 0;
  if not Switched and not Unpacking then Result := 20;
end;

{ ---- uninstalling ---- }

function Size(Folder: String): Int64;
var
  Found: TFindRec;
  Inner: Int64;
begin
  Result := 0;
  if IsLink(Folder) then Exit;
  if FindFirst(Folder + '\*', Found) then
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') and (Found.Attributes and Link = 0) then begin
          Inner := Found.SizeHigh;
          Inner := Inner * 65536 * 65536 + Found.SizeLow;
          if Found.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then Inner := Size(Folder + '\' + Found.Name);
          Result := Result + Inner;
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

function FileBytes(Path: String): Int64;
var
  Found: TFindRec;
begin
  Result := 0;
  if FindFirst(Path, Found) then begin
    Result := Found.SizeHigh;
    Result := Result * 65536 * 65536 + Found.SizeLow;
    FindClose(Found);
  end;
end;

function Large(Bytes: Int64): String;
begin
  Result := Format('%.2f GB', [Bytes / 1024.0 / 1024.0 / 1024.0]);
end;

{ A folder that setup makes in "models": what is made of a model has 8 more signs behind its name. }
function ModelFolder(Name: String): Boolean;
var
  Made: TStringList;
  Sign: Integer;
begin
  Made := TStringList.Create;
  try
    Made.CommaText := 'search,strata-settings,{#ModelFolders}';
    Result := Made.IndexOf(Name) >= 0;
    Made.CommaText := '{#MadeFolders}';
    if Made.IndexOf(Copy(Name, 1, Length(Name) - 9)) >= 0 then begin
      Result := Name[Length(Name) - 8] = '-';
      for Sign := Length(Name) - 7 to Length(Name) do
        if Pos(Name[Sign], '0123456789abcdef') = 0 then Result := False;
    end;
  finally
    Made.Free;
  end;
end;

{ A file that setup loads into "models": its name and its exact size, since a user's own file can have
  the same name; or what lies beside one while it is loaded. }
function ModelFile(Name: String; Bytes: Int64): Boolean;
var
  Files: TStringList;
  Ending: String;
  I: Integer;
begin
  Files := TStringList.Create;
  try
    Files.CommaText := 'in-place.json=,{#Models}';
    Result := (Name = 'in-place.json') or (Files.IndexOf(Name + '=' + IntToStr(Bytes)) >= 0);
    Ending := ExtractFileExt(Name);
    if (Ending = '.part') or (Ending = '.own') or (Ending = '.lock') then begin
      Name := Copy(Name, 1, Length(Name) - Length(Ending)) + '=';
      for I := 0 to Files.Count - 1 do
        if Pos(Name, Files[I]) = 1 then Result := True;
    end;
  finally
    Files.Free;
  end;
end;

{ In "models" only what setup made there: a model the user put there stays, and so does every link. }
procedure AddModels(Names: TStringList; Folder: String);
var
  Found: TFindRec;
  Bytes: Int64;
  Ours: Boolean;
begin
  if not IsLink(Folder + '\models') and FindFirst(Folder + '\models\*', Found) then
    try
      repeat
        Bytes := Found.SizeHigh;
        Bytes := Bytes * 65536 * 65536 + Found.SizeLow;
        if Found.Attributes and Link <> 0 then Ours := False
        else if Found.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then Ours := ModelFolder(Found.Name)
        else Ours := ModelFile(Found.Name, Bytes);
        if Ours then Names.Add('models\' + Found.Name);
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  Names.Add('models');
end;

{ Whether a file that setting up the second machine wrote (app\second_machine.py) names this folder. }
function Noted(FileName, Folder: String): Boolean;
var
  Raw: AnsiString;
  Text: String;
begin
  Result := False;
  if not FileExists(FileName) or not LoadStringFromFile(FileName, Raw) then Exit;
  Text := UTF8Decode(Raw);
  StringChangeEx(Text, '/', '\', True);
  StringChangeEx(Text, '\\', '\', True);
  StringChangeEx(Text, '%LOCALAPPDATA%', ExpandConstant('{localappdata}'), True);
  StringChangeEx(Text, '"', #10, True);
  StringChangeEx(Text, #13, #10, True);
  StringChangeEx(Text, 'machine=', #10, True);
  Result := Pos(#10 + Lowercase(Folder) + #10, Lowercase(#10 + Text + #10)) > 0;
end;

{ What this program made in a folder: in its own data folder the names below, in a folder chosen by
  the user those of the three that the file it left there names. Nothing else is ever deleted. }
function MadeHere(Folder: String): TStringList;
var
  Lines: TArrayOfString;
  Name: String;
  I: Integer;
begin
  Result := TStringList.Create;
  if CompareText(Folder, Data) = 0 then begin
    Result.CommaText := 'host,logs,updates,webview,storage,first-run,backups,connections,engine,machine,settings.json,place.txt,place-2.txt,stop-generation,backup-places.json';
    { Only what setting up the second machine noted as its own (app\second_machine.py). }
    if Noted(Folder + '\place-2.txt', Folder + '\machine-2') or Noted(Folder + '\host\second-machine.json', Folder + '\machine-2') then Result.Add('machine-2');
    AddModels(Result, Folder);
  end else if LoadStringsFromFile(Folder + '\' + Mark, Lines) and (GetArrayLength(Lines) > 0) and (Trim(Lines[0]) = '{#Id}') then begin
    for I := 1 to GetArrayLength(Lines) - 1 do begin
      Name := Trim(Lines[I]);
      if (Name = 'engine') or (Name = 'machine') or (Name = 'machine-2') then Result.Add(Name);
      if Name = 'models' then AddModels(Result, Folder);
    end;
    Result.Add(Mark);
  end;
end;

{ The folder chosen in setup, when this one is what setup made in it: place.txt names the machine, the
  engine and the models there, and the mark lies above them. Otherwise the folder as it is. }
function ChosenFor(Folder: String): String;
var
  Names: TStringList;
  Up, Below: String;
begin
  Result := Folder;
  Up := Folder;
  while Length(ExtractFileDir(Up)) > 3 do begin
    Below := ExtractFileName(Up);
    Up := ExtractFileDir(Up);
    Names := MadeHere(Up);
    try
      if Names.IndexOf(Below) >= 0 then Result := Up;
      if Names.Count > 0 then Exit;
    finally
      Names.Free;
    end;
  end;
end;

{ The data folder first, then the folders outside it that place.txt names, each once. }
function DataFolders: TStringList;
var
  Chosen: TStringList;
  Folder: String;
  I: Integer;
begin
  Result := TStringList.Create;
  if DirExists(Data) then Result.Add(Data);
  Chosen := TStringList.Create;
  try
    if not Places(Chosen) then Log('place.txt cannot be read');
    for I := 0 to Chosen.Count - 1 do begin
      Folder := Chosen[I];
      if FileExists(Folder) then Folder := RemoveBackslashUnlessRoot(ExtractFilePath(Folder));
      if Pos(Lowercase(Data) + '\', Lowercase(Folder) + '\') <> 1 then Folder := ChosenFor(Folder);
      if DirExists(Folder) and (Length(Folder) > 3) and (Pos(Lowercase(Data) + '\', Lowercase(Folder) + '\') <> 1)
        and (Result.IndexOf(Folder) < 0) then Result.Add(Folder);
    end;
  finally
    Chosen.Free;
  end;
end;

{ Whether anything in the folder was made by this program, and how much. }
function Goes(Folder: String; var Bytes: Int64): Boolean;
var
  Names: TStringList;
  Path: String;
  I: Integer;
begin
  Bytes := 0;
  Result := False;
  if IsLink(Folder) then Exit;
  Names := MadeHere(Folder);
  try
    Result := Names.Count > 0;
    for I := 0 to Names.Count - 1 do begin
      Path := Folder + '\' + Names[I];
      if Names[I] = 'models' then Continue;  { its files are named one by one }
      if DirExists(Path) then Bytes := Bytes + Size(Path)
      else if not IsLink(Path) then Bytes := Bytes + FileBytes(Path);
    end;
  finally
    Names.Free;
  end;
end;

procedure DeleteData(Folder: String);
var
  Names: TStringList;
  Path: String;
  I: Integer;
begin
  if IsLink(Folder) then begin
    Kept := Kept + #13#10 + Folder + '  (a link to another place)';
    Exit;
  end;
  Names := MadeHere(Folder);
  try
    if Names.Count = 0 then begin
      Kept := Kept + #13#10 + Folder + '  (' + Large(Size(Folder)) + ', your own)';
      Exit;
    end;
    for I := 0 to Names.Count - 1 do begin
      Path := Folder + '\' + Names[I];
      { A link is taken away itself; what it leads to stays. DelTree does the same further down. }
      if DirExists(Path) then begin
        if IsLink(Path) or (Names[I] = 'models') then RemoveDir(Path) else DelTree(Path, True, True, True);
      end else DeleteFile(Path);
    end;
  finally
    Names.Free;
  end;
  if not RemoveDir(Folder) then Kept := Kept + #13#10 + Folder + '  (' + Large(Size(Folder)) + ', holds something else or is in use)';
end;

procedure AskAboutData;
var
  Form: TSetupForm;
  Words: TNewStaticText;
  Box: TNewCheckBox;
  List: TNewMemo;
  Go, Back: TNewButton;
  Folders: TStringList;
  I: Integer;
  Bytes: Int64;
  Text, Going: String;
begin
  Folders := DataFolders;
  Text := '';
  Going := '';
  try
    for I := 0 to Folders.Count - 1 do begin
      Text := Text + Folders[I] + '  (' + Large(Size(Folders[I])) + ')';
      if Goes(Folders[I], Bytes) then Going := Going + Folders[I] + '  (' + Large(Bytes) + ')' + #13#10
      else Text := Text + '  - your own, always stays';
      Text := Text + #13#10;
    end;
  finally
    Folders.Free;
  end;
  if Text = '' then Exit;
  Form := CreateCustomForm(ScaleX(460), ScaleY(250), False, True);
  try
    Form.Caption := 'Uninstall {#Name}';
    Words := TNewStaticText.Create(Form);
    Words.Parent := Form;
    Words.SetBounds(ScaleX(12), ScaleY(12), Form.ClientWidth - ScaleX(24), ScaleY(40));
    Words.AutoSize := False;
    Words.WordWrap := True;
    Words.Caption := 'The program is removed. Your runs, models and the model''s machine are kept, unless you choose otherwise. They are here:';
    List := TNewMemo.Create(Form);
    List.Parent := Form;
    List.SetBounds(ScaleX(12), ScaleY(56), Form.ClientWidth - ScaleX(24), ScaleY(90));
    List.ReadOnly := True;
    List.ScrollBars := ssVertical;
    List.Text := Text;
    Box := TNewCheckBox.Create(Form);
    Box.Parent := Form;
    Box.SetBounds(ScaleX(12), ScaleY(158), Form.ClientWidth - ScaleX(24), ScaleY(20));
    Box.Caption := '&Delete my runs, models and machine too';
    Go := TNewButton.Create(Form);
    Go.Parent := Form;
    Go.SetBounds(Form.ClientWidth - ScaleX(188), ScaleY(212), ScaleX(84), ScaleY(26));
    Go.Caption := '&Uninstall';
    Go.ModalResult := mrOk;
    Go.Default := True;
    Back := TNewButton.Create(Form);
    Back.Parent := Form;
    Back.SetBounds(Form.ClientWidth - ScaleX(96), ScaleY(212), ScaleX(84), ScaleY(26));
    Back.Caption := 'Cancel';
    Back.ModalResult := mrCancel;
    Back.Cancel := True;
    if Form.ShowModal <> mrOk then Abort;
    if Box.Checked then begin
      if MsgBox('Delete your data for good? This cannot be undone:' + #13#10#13#10 + Going + #13#10
        + 'Everything in the folders "engine", "machine" and "machine-2" goes, also files you put there yourself. Other files that {#Name} did not make itself stay where they are, also a model of your own in "models".', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) <> IDYES then Abort;
      AlsoData := True;
    end;
  finally
    Form.Free;
  end;
end;

{ Only letters (accented Latin ones too: an account's name is in the path), digits and a few signs, in a
  full path without "..". Rules for a program in any other folder stay, and the user is told. }
function PlainPath(Path: String): Boolean;
var
  I, Sign: Integer;
begin
  Result := (Copy(Path, 2, 2) = ':\') and (Length(Path) > 3) and (Pos('..', Path) = 0);
  for I := 1 to Length(Path) do begin
    Sign := Ord(Path[I]);
    if (Sign >= $C0) and (Sign <= $24F) and (Sign <> $D7) and (Sign <> $F7) then Continue;
    if Pos(Path[I], 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ._-()\:') = 0 then Result := False;
  end;
end;

{ A value for PowerShell as nothing but hexadecimal digits: it can never be read as a command. }
function Digits(Value: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to Length(Value) do Result := Result + Format('%.4x', [Ord(Value[I])]);
end;

{ The firewall rules of the model's machine need an administrator. Asked only if there are any. Only rules
  of our group for a program in the machine's folder: another user's stay. }
procedure RemoveFirewallRules;
var
  Shell, Rules, Values: String;
  Folders: TStringList;
  Refused: Boolean;
  Code, I: Integer;
begin
  Shell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Folders := TStringList.Create;
  try
    Refused := not Places(Folders);
    Folders.Add(Data);
    Values := '';
    for I := 0 to Folders.Count - 1 do
      if not PlainPath(Folders[I]) then Refused := True
      else begin
        if Values <> '' then Values := Values + ',';
        Values := Values + '''' + Digits(Folders[I] + '\') + '''';
      end;
  finally
    Folders.Free;
  end;
  { Windows' own modules only, as in app\admin_step.ps1. }
  Rules := '$env:PSModulePath = [Environment]::SystemDirectory + ''\WindowsPowerShell\v1.0\Modules'';'
    + ' $f = @(foreach ($v in @(' + Values + ')) { -join ([regex]::Matches($v, ''....'') | ForEach-Object { [char][Convert]::ToInt32($_.Value, 16) }) });'
    + ' $all = @(Get-NetFirewallRule -Group (-join ([regex]::Matches(''' + Digits('{#Name}') + ''', ''....'') | ForEach-Object { [char][Convert]::ToInt32($_.Value, 16) })) -ErrorAction SilentlyContinue);'
    + ' $r = @($all | Where-Object { $p = [string]($_ | Get-NetFirewallApplicationFilter).Program; @($f | Where-Object { $p.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count }); ';
  Log('Firewall rules: ' + Rules);
  if not Exec(Shell, '-NoProfile -NonInteractive -Command "' + Rules + 'if ($r.Count) { exit 10 }; if ($all.Count) { exit 11 }"',
    '', SW_HIDE, ewWaitUntilTerminated, Code) then Code := 11;
  Log('Firewall rules: ' + IntToStr(Code));
  if Code = 10 then begin
    RulesGone := not UninstallSilent and ShellExec('runas', Shell, '-NoProfile -NonInteractive -Command "' + Rules + '$r | Remove-NetFirewallRule -ErrorAction Stop"',
      '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
    if not RulesGone then Refused := True;
    Code := 11;
  end;
  if Refused and (Code = 11) then
    Kept := Kept + #13#10 + 'Windows Firewall: rules of the group "{#Name}" (an administrator can remove them)';
end;

{ What the program or Windows wrote for it after the installation. }
procedure RemoveEntries;
var
  Keys: TArrayOfString;
  Value: String;
  I: Integer;
begin
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#Name}', Value)
    and (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Value)) > 0) then begin
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#Name}');
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run', '{#Name}');
  end;
  if RegGetSubkeyNames(HKCU, 'Control Panel\NotifyIconSettings', Keys) then
    for I := 0 to GetArrayLength(Keys) - 1 do
      if RegQueryStringValue(HKCU, 'Control Panel\NotifyIconSettings\' + Keys[I], 'ExecutablePath', Value)
        and (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Value)) = 1) then
        RegDeleteKeyIncludingSubkeys(HKCU, 'Control Panel\NotifyIconSettings\' + Keys[I]);
end;

{ Python keeps compiled files beside vm\supervise.py and vm\egress_proxy.py while a machine works. }
procedure RemoveCompiled;
var
  Found: TFindRec;
  Folder: String;
begin
  if FindFirst(ExpandConstant('{app}\app-*'), Found) then
    try
      repeat
        Folder := ExpandConstant('{app}\') + Found.Name;
        if IsVersion(Found.Name) and not IsLink(Folder) and not IsLink(Folder + '\vm') then begin
          DelTree(Folder + '\vm\__pycache__', True, True, True);
          RemoveDir(Folder + '\vm');
          RemoveDir(Folder);
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  RemoveDir(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Left: String;
  Folders: TStringList;
  I: Integer;
begin
  if CurUninstallStep = usAppMutexCheck then begin
    if not UninstallSilent then AskAboutData;
    if Hold then Left := StillThere('uninstall') else Left := 'it is being installed or removed by another window just now';
    if Left <> '' then begin
      SuppressibleMsgBox(Unchanged(Left), mbError, MB_OK, IDOK);
      Abort;
    end;
    { After the look, not before it: a machine at work keeps its walls. }
    RemoveFirewallRules;
  end;
  if CurUninstallStep = usUninstall then begin
    { The administrator question may have waited for minutes. The last moment to go back. }
    Left := LookAgain;
    if Left <> '' then begin
      Left := Unchanged(Left);
      if RulesGone then Left := Left + #13#10#13#10 + 'Only the firewall rules of the model''s machine are gone already. Setup in the program sets them again.';
      SuppressibleMsgBox(Left, mbError, MB_OK, IDOK);
      Abort;
    end;
    RemoveEntries;
  end;
  if CurUninstallStep = usPostUninstall then begin
    RemoveCompiled;
    { Never used: nothing to keep. (Only an empty folder can be removed like this.) }
    if not IsLink(Data) then RemoveDir(Data);
    if AlsoData then begin
      Left := LookAgain;
      if Left <> '' then begin
        AlsoData := False;
        Kept := Kept + #13#10 + 'Your data was NOT deleted, because something was started meanwhile (' + Left + '):';
      end;
    end;
    Folders := DataFolders;
    try
      for I := Folders.Count - 1 downto 0 do
        if AlsoData then DeleteData(Folders[I])
        else Kept := Kept + #13#10 + Folders[I] + '  (' + Large(Size(Folders[I])) + ')';
    finally
      Folders.Free;
    end;
    if Kept <> '' then begin
      Log('Kept:' + Kept);
      if not UninstallSilent then MsgBox('{#Name} was removed. This is still on the PC:' + #13#10 + Kept, mbInformation, MB_OK);
    end;
  end;
end;
