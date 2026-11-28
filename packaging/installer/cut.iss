; Cut 口播视频翻新 · Inno Setup 安装脚本
;
; 设计取舍（都是给"公司内部同事、不一定有管理员权限"定的）：
;   · 按用户安装（PrivilegesRequired=lowest），默认 %LOCALAPPDATA%\Programs\Cut，免管理员；
;   · 程序和数据（workspace）在同一个安装目录 —— 后端配置是按"启动目录"解析的；
;   · 覆盖安装（升级）时：
;       - 默认沿用旧版本目录（UsePreviousAppDir=yes）；
;       - 若用户手选了别的目录、而旧目录里有数据 → 先警告，默认不继续（防"看起来数据没了"）；
;       - 覆盖前把配置/工程索引/AI 数据这类小文件备份到 workspace\upgrade-backup\<时间>\；
;   · 用户数据（workspace）卸载默认保留，会先问一句；静默卸载永不自动删；
;   · app.json / projects.json 只在不存在时才写入，覆盖安装不冲掉同事自己加的分类；
;   · 不打包 logs 里的测试日志，安装后由服务自己生成。

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0-dev"
#endif

#define MyAppName "Cut 口播视频翻新"
#define MyAppExeName "Cut.exe"
#define MyAppId "{{F70E30A5-0A16-4649-A524-63680CC80F4E}"
#define MyUninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{F70E30A5-0A16-4649-A524-63680CC80F4E}_is1"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher=Internal
DefaultDirName={localappdata}\Programs\Cut
DefaultGroupName=Cut
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; 覆盖安装默认装回旧版本目录，数据跟着程序走
UsePreviousAppDir=yes
OutputDir=..\dist
OutputBaseFilename=Cut-Setup-{#MyAppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
; 安装/卸载程序本身的图标（Cut.exe 的图标由 stage_launcher.ps1 用 /win32icon 内嵌）
SetupIconFile=..\icon\CUTLINE-Aurora.ico
SetupLogging=yes

[Languages]
Name: "cn"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
; 程序本体：运行时、后端、前端、资源、配置、文档
Source: "..\stage\*"; DestDir: "{app}"; \
    Excludes: "workspace\*,logs\*,config\*"; \
    Flags: ignoreversion recursesubdirs createallsubdirs
; 静态配置表：升级时覆盖（新的动画/花字/特效预设要跟着更新）
Source: "..\stage\config\*"; DestDir: "{app}\config"; \
    Excludes: "app.json,projects.json,style.json"; \
    Flags: ignoreversion recursesubdirs createallsubdirs uninsneveruninstall
; 用户可编辑的配置：已存在就不动，覆盖安装不冲掉同事加的素材分类和量测样式
Source: "..\stage\config\*"; DestDir: "{app}\config"; \
    Excludes: "huazi_styles.json,text_animations.json,text_effects.json"; \
    Flags: ignoreversion onlyifdoesntexist recursesubdirs createallsubdirs uninsneveruninstall
; workspace 种子（角标模板、花字贴图、空目录）：卸载默认保留，用户数据更不能删
Source: "..\stage\workspace\*"; DestDir: "{app}\workspace"; \
    Flags: ignoreversion onlyifdoesntexist recursesubdirs createallsubdirs uninsneveruninstall

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "打开 Cut"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即打开 Cut"; \
    Flags: nowait postinstall skipifsilent

[UninstallRun]
; 卸载前先把托盘启动器和它的 Python/ffmpeg 子进程一起关掉，不然文件删不掉
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#MyAppExeName} /T /F"; \
    Flags: runhidden; RunOnceId: "KillCutLauncher"

[Code]
var
  DeleteUserData: Boolean;
  BackupPath: String;
  BackupDone: Boolean;

function GetPreviousAppPath(): String;
var
  Value: String;
begin
  Value := '';
  RegQueryStringValue(HKCU, '{#MyUninstallKey}',
    'Inno Setup: App Path', Value);
  Result := Value;
end;

procedure CopyFileIfExists(FromFile, ToFile: String);
begin
  if FileExists(FromFile) then
  begin
    ForceDirectories(ExtractFileDir(ToFile));
    FileCopy(FromFile, ToFile, False);
  end;
end;

procedure CopyMatchingFiles(SourceDir, Mask, DestDir: String);
var
  FindRec: TFindRec;
  Ok: Boolean;
begin
  if not DirExists(SourceDir) then
    Exit;
  ForceDirectories(DestDir);
  Ok := FindFirst(AddBackslash(SourceDir) + Mask, FindRec);
  try
    while Ok do
    begin
      { 目录项 FileCopy 会失败，直接忽略；这里只关心普通文件 }
      FileCopy(AddBackslash(SourceDir) + FindRec.Name,
        AddBackslash(DestDir) + FindRec.Name, False);
      Ok := FindNext(FindRec);
    end;
  finally
    FindClose(FindRec);
  end;
end;

procedure BackupUserData(Stamp: String);
var
  Base: String;
begin
  Base := ExpandConstant('{app}');
  BackupPath := AddBackslash(Base) + 'workspace\upgrade-backup\' + Stamp;
  BackupDone := False;
  { 没有旧版本数据就不备份（全新安装） }
  if not DirExists(AddBackslash(Base) + 'workspace') then
    Exit;
  if not FileExists(AddBackslash(Base) + 'config\projects.json') then
    Exit;

  ForceDirectories(BackupPath);
  CopyMatchingFiles(AddBackslash(Base) + 'config', '*.json',
    AddBackslash(BackupPath) + 'config');
  CopyMatchingFiles(AddBackslash(Base) + 'workspace', '*.json',
    AddBackslash(BackupPath) + 'workspace');
  CopyMatchingFiles(AddBackslash(Base) + 'workspace\last_plans', '*.json',
    AddBackslash(BackupPath) + 'workspace\last_plans');
  SaveStringToFile(AddBackslash(BackupPath) + 'README.txt',
    'Cut upgrade backup' + #13#10 +
    'Setup copied the small metadata files here BEFORE installing ' +
    '{#MyAppVersion} over the previous version.' + #13#10 +
    'Project files, material library, renders and caches stay in place: ' +
    'they are never touched by an upgrade.' + #13#10 +
    'If something looks wrong, copy files back from config\ and workspace\ ' +
    'to the install directory.' + #13#10 +
    'Created: ' + Stamp + #13#10, False);
  BackupDone := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  PrevDir, Chosen: String;
begin
  Result := '';
  PrevDir := GetPreviousAppPath();
  Chosen := ExpandConstant('{app}');
  if (PrevDir = '') or (CompareText(PrevDir, Chosen) = 0) then
    Exit;
  if not DirExists(AddBackslash(PrevDir) + 'workspace') then
    Exit;
  { 静默安装（脚本/企业分发）没法问人，直接按用户选的目录装；旧数据不会删 }
  if WizardSilent then
    Exit;

  if MsgBox('检测到旧版本装在：' + #13#10 + PrevDir + #13#10 + #13#10 +
            '有工程、素材库和 AI 数据。' + #13#10 + #13#10 +
            '这次选的是：' + #13#10 + Chosen + #13#10 + #13#10 +
            '继续的话，程序会装到新目录，旧数据留在原目录（不会丢，' +
            '但新程序看不到它）。' + #13#10 + #13#10 +
            '确定要换目录吗？', mbConfirmation,
            MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Result := '已取消安装。请把「安装位置」改成旧版本的目录：' + PrevDir;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    { 必须在覆盖文件之前备份 }
    BackupUserData(GetDateTimeString('yyyymmdd-hhnnss', '-', ':'));
  end;

  if (CurStep = ssPostInstall) and BackupDone and (not WizardSilent) then
    MsgBox('旧版本的配置和 AI 数据已备份到：' + #13#10 + #13#10 +
           BackupPath + #13#10 + #13#10 +
           '工程、素材库、成片和缓存不会被覆盖安装动到。',
           mbInformation, MB_OK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    DeleteUserData := False;
    { 静默卸载（脚本/企业分发）绝不自动删数据，只认显式标记文件 }
    if UninstallSilent then
      DeleteUserData := FileExists(ExpandConstant('{app}\DELETE-USER-DATA.flag'))
    else if DirExists(ExpandConstant('{app}\workspace')) then
      DeleteUserData :=
        MsgBox('是否同时删除工程、素材库和成片？' + #13#10 + #13#10 +
               '选「否」：只删程序，数据保留，重装后还能接着用（推荐）。' + #13#10 +
               '选「是」：连 workspace 里的数据一起删掉，无法恢复。',
               mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end;

  if (CurUninstallStep = usPostUninstall) and DeleteUserData then
  begin
    DelTree(ExpandConstant('{app}\workspace'), True, True, True);
    DelTree(ExpandConstant('{app}\config'), True, True, True);
    DelTree(ExpandConstant('{app}\logs'), True, True, True);
  end;
end;
