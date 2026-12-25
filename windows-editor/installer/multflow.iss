; Per-user installer. build.ps1 passes /DAppVersion= and /DStage=.
[Setup]
AppId={{7D3B0C52-4E9A-4B8F-A1C6-2F5E8D9B6A14}
AppName=multflow
AppVersion={#AppVersion}
AppVerName=multflow {#AppVersion}
AppPublisher=multflow
AppPublisherURL=https://github.com/chrisj1259/multflow
VersionInfoVersion={#AppVersion}
VersionInfoDescription=multflow setup
VersionInfoCopyright=MIT License
DefaultDirName={localappdata}\Programs\multflow
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputBaseFilename=multflow-setup
SetupIconFile={#Stage}\multflow.ico
UninstallDisplayIcon={app}\multflow.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern dark
WizardBackColor=#0b0b0c
; the mark on the same ground, one file per display scaling
WizardImageFile=wizard-large-*.png
WizardSmallImageFile=wizard-small-*.png
WizardImageBackColor=#0b0b0c
WizardSmallImageBackColor=#0b0b0c
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
SetupMutex=multflow-setup
; Restart Manager could end a finish or import run; the code below closes what may be closed
CloseApplications=no
RestartApplications=no

[Messages]
ConfirmUninstall=Remove %1? Your multflow settings and your ResolveLocal folder are kept.

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\multflow"; Filename: "{app}\multflow.exe"; IconFilename: "{app}\multflow.ico"
Name: "{userstartup}\multflow"; Filename: "{app}\multflow.exe"; Parameters: "--background"; IconFilename: "{app}\multflow.ico"

[Run]
Filename: "{app}\multflow.exe"; Description: "Open multflow"; Flags: postinstall nowait skipifsilent
; a silent update opens the app again
Filename: "{app}\multflow.exe"; Parameters: "--background"; Flags: nowait skipifnotsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\__pycache__"
Type: dirifempty; Name: "{app}"

[Code]
const
  TaskName = 'multflow sync';
  Busy = 'multflow is finishing, resuming or importing a project. Nothing was changed. Try again when it is done.';

var
  TaskStopped, AppClosed, Done, TaskFailed: Boolean;

function TaskFolder: Variant;
var
  Service: Variant;
begin
  Service := CreateOleObject('Schedule.Service');
  Service.Connect;
  Result := Service.GetFolder('\');
end;

// Looks at every process running from the program folder, except the uninstaller itself.
procedure Scan(var Any, App, Working: Boolean);
var
  Locator, Found, P: Variant;
  I: Integer;
  Dir, Path, Name, Line: String;
begin
  Any := False;
  App := False;
  Working := False;
  Dir := Lowercase(AddBackslash(ExpandConstant('{app}')));
  Locator := CreateOleObject('WbemScripting.SWbemLocator');
  Found := Locator.ConnectServer('.', 'root\cimv2').ExecQuery('SELECT ExecutablePath, CommandLine FROM Win32_Process WHERE Name="multflow.exe" OR Name="python.exe" OR Name="pythonw.exe"');
  for I := 0 to Found.Count - 1 do
  begin
    P := Found.ItemIndex(I);
    if VarIsNull(P.ExecutablePath) then Continue;
    Path := P.ExecutablePath;
    Path := Lowercase(Path);
    Name := ExtractFileName(Path);
    if (Pos(Dir, Path) <> 1) or (Pos('unins', Name) = 1) then Continue;
    Any := True;
    if Name = 'multflow.exe' then App := True;
    if (Name = 'python.exe') or (Name = 'pythonw.exe') then
    begin
      // a command line that cannot be read counts as busy
      if VarIsNull(P.CommandLine) then Working := True
      else begin
        Line := P.CommandLine;
        Line := Line + ' ';
        if (Pos(' --finish ', Line) > 0) or (Pos(' --resume ', Line) > 0) or (Pos(' --import ', Line) > 0) then
          Working := True;
      end;
    end;
  end;
end;

// Puts back what Release stopped, after a refusal or a failed install.
procedure Restore;
var
  Task: Variant;
  Code: Integer;
begin
  if TaskStopped then
  try
    Task := TaskFolder.GetTask(TaskName);
    Task.Enabled := True;
    Task.Run('');
  except
    Log('Could not restart the task: ' + GetExceptionMessage);
  end;
  if AppClosed then
    Exec(ExpandConstant('{app}\multflow.exe'), '--background', '', SW_SHOWNORMAL, ewNoWait, Code);
  TaskStopped := False;
  AppClosed := False;
end;

// Closes the app and stops the task so the files can change. Returns why it could not, or ''.
function Release: String;
var
  Any, App, Working: Boolean;
  Code, I: Integer;
  Task: Variant;
begin
  Result := '';
  try
    Scan(Any, App, Working);
    if Working then
    begin
      Result := Busy;
      Exit;
    end;
    if App then
    begin
      if not Exec(ExpandConstant('{app}\multflow.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
      begin
        Result := 'multflow is busy and could not close. Nothing was changed. Try again when it is done.';
        Exit;
      end;
      AppClosed := True;
    end;
    try
      Task := TaskFolder.GetTask(TaskName);
    except
      Task := Unassigned;
    end;
    if not VarIsEmpty(Task) then
    begin
      TaskStopped := True;
      Task.Enabled := False;
      Task.Stop(0);
    end;
    for I := 1 to 120 do
    begin
      Scan(Any, App, Working);
      if Working or not Any then Break;
      Sleep(500);
    end;
    if Working then Result := Busy
    else if Any then Result := 'multflow is still running. Nothing was changed. Close it, then try again.';
  except
    Result := 'Could not check for running copies of multflow: ' + GetExceptionMessage;
  end;
  if Result <> '' then Restore;
end;

function Xml(S: String): String;
begin
  StringChangeEx(S, '&', '&amp;', True);
  StringChangeEx(S, '<', '&lt;', True);
  StringChangeEx(S, '>', '&gt;', True);
  Result := S;
end;

// Interactive, not S4U: only a signed-in session has the share login.
procedure RegisterSync;
var
  Network, Task: Variant;
  User, Dir, Text: String;
begin
  Network := CreateOleObject('WScript.Network');
  User := Network.UserDomain + '\' + Network.UserName;
  User := Xml(User);
  Dir := ExpandConstant('{app}');
  Text :=
    '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Triggers>' +
    '<LogonTrigger><UserId>' + User + '</UserId></LogonTrigger>' +
    '<TimeTrigger><Repetition><Interval>PT2M</Interval></Repetition><StartBoundary>2020-01-01T00:00:00</StartBoundary></TimeTrigger>' +
    '</Triggers><Principals><Principal id="Author"><UserId>' + User + '</UserId>' +
    '<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>' +
    '<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>' +
    '<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>' +
    '<ExecutionTimeLimit>PT0S</ExecutionTimeLimit></Settings><Actions Context="Author"><Exec>' +
    '<Command>' + Xml(Dir + '\python\pythonw.exe') + '</Command>' +
    '<Arguments>-I -X utf8 "' + Xml(Dir + '\resolve-proxy-sync.py') + '"</Arguments>' +
    '<WorkingDirectory>' + Xml(Dir) + '</WorkingDirectory></Exec></Actions></Task>';
  // 6 = create or update, 3 = interactive token
  TaskFolder.RegisterTask(TaskName, Text, 6, Unassigned, Unassigned, 3);
  Task := TaskFolder.GetTask(TaskName);
  Task.Run('');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := Release;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep <> ssPostInstall then Exit;
  Done := True;
  try
    RegisterSync;
  except
    TaskFailed := True;
    Log('Task: ' + GetExceptionMessage);
    SuppressibleMsgBox('The background sync could not be set up: ' + GetExceptionMessage, mbError, MB_OK, IDOK);
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if TaskFailed then Result := 20 else Result := 0;
end;

procedure DeinitializeSetup;
begin
  if not Done then Restore;
end;

function InitializeUninstall: Boolean;
var
  Why: String;
begin
  Why := Release;
  Result := Why = '';
  if not Result then SuppressibleMsgBox(Why, mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usUninstall then Exit;
  Done := True;
  try
    TaskFolder.DeleteTask(TaskName, 0);
  except
    Log('Task: ' + GetExceptionMessage);
  end;
end;

procedure DeinitializeUninstall;
begin
  // the person answered No
  if not Done then Restore;
end;
