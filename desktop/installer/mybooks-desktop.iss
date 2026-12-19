; mybooks-desktop Inno Setup 安装器。
;
; 输入 = tools/stage_release.py 组装好的单一目录（默认 dist\stage）：
;   MyBooks.exe                  Tauri 壳
;   backend\mybooks-backend.exe  PyInstaller onedir（含 shim / webserver / app dist）
;   calibre\...                  calibre portable（未修改的独立程序，GPL-3.0）
;   ffmpeg\ffmpeg.exe
;   tool-python\...              外置工具 Python 3.13 embeddable + pip（PSF-2.0）
;   licenses\...                 GPL-3.0 全文 / 第三方来源说明
;   tools\migrate-from-wsl2.*    旧版 WSL2 数据迁移工具
;
; 编译（CI）：
;   ISCC.exe /DMyAppVersion=0.1.0 /DSourceDir=<abs dist\stage> desktop\installer\mybooks-desktop.iss
;
; 数据目录 = {app}\data，书库 = {app}\library（安装目录下，首启向导不再询问路径；
; 卸载只保留这两个运行时目录，[Files] 装进去的文件仍按 Inno 日志清理）。

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\stage"
#endif

#define MyAppName "MyBooks Desktop"
#define MyAppPublisher "PoxenStudio"
#define MyAppURL "https://mybooks.top"
#define MyAppExeName "MyBooks.exe"

[Setup]
AppId={{6F1B8C2E-4D3A-4C9B-9E27-0A5B4C8D1E63}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\MyBooks
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\installer
OutputBaseFilename=MyBooks-Desktop-Setup-{#MyAppVersion}
SetupIconFile=mybooks.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
MinVersion=10.0.19041

[Languages]
; Inno 官方安装包不带简体中文，ChineseSimplified.isl 从 jrsoftware/issrc 取来随仓
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Dirs]
; 数据与书库固定放安装目录下；uninsneveruninstall 只保护目录本身，
; 运行时生成的内容本来就不在 Inno 卸载日志里，不会被卸载器删除。
Name: "{app}\data"; Flags: uninsneveruninstall
Name: "{app}\library"; Flags: uninsneveruninstall

[InstallDelete]
; 升级/重装先清掉旧工具 Python（版本命名文件与运行期可能写入的 site-packages 会残留）
Type: filesandordirs; Name: "{app}\tool-python"

[Files]
Source: "{#SourceDir}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\backend\*"; DestDir: "{app}\backend"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\calibre\*"; DestDir: "{app}\calibre"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\ffmpeg\*"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion recursesubdirs createallsubdirs
; 外置工具箱工具的独立 Python 运行时（MYBOOKS_TOOL_PYTHON；不加入 PATH）
Source: "{#SourceDir}\tool-python\*"; DestDir: "{app}\tool-python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion recursesubdirs
; 旧版 WSL2 数据迁移工具（书库/账号/书单/阅读记录）
Source: "{#SourceDir}\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs createallsubdirs
; dontcopy：不会自动复制；[Code] 里用 ExtractTemporaryFile 解压到 {tmp}，
; 由 PrepareToInstall 在缺 WebView2 时静默安装
Source: "{#SourceDir}\webview2\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: dontcopy

[Icons]
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "启动 MyBooks"
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "启动 MyBooks"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
; 仅在检测到旧版 WSL2 数据时出现
Name: "{group}\{cm:MigrateShortcutLabel}"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\tools\migrate-from-wsl2.ps1"" -Pause"; WorkingDir: "{app}"; Comment: "{cm:MigrateShortcutComment}"; Check: OldMyBooksDetected

[Run]
; 迁移在 [Code] CurStepChanged(ssPostInstall) 里执行并检查退出码（[Run] 拿不到
; 退出码）；迁移失败时不再自动启动新版，避免用户落到「空库 + 已初始化」状态。
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent; Check: CanLaunchApp

[UninstallRun]
; 先结束托盘/后端/calibre-server，避免文件占用导致卸载残留
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#MyAppExeName} /F"; Flags: runhidden; RunOnceId: "KillShell"
Filename: "{sys}\taskkill.exe"; Parameters: "/IM mybooks-backend.exe /F"; Flags: runhidden; RunOnceId: "KillBackend"
Filename: "{sys}\taskkill.exe"; Parameters: "/IM calibre-server.exe /F"; Flags: runhidden; RunOnceId: "KillCalibre"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\backend"
Type: filesandordirs; Name: "{app}\calibre"
Type: filesandordirs; Name: "{app}\ffmpeg"
Type: filesandordirs; Name: "{app}\tool-python"

[CustomMessages]
chinesesimplified.WebView2InstallFailed=WebView2 Runtime 自动安装失败（可能没有网络或被代理拦截）。继续安装后需要手动安装 WebView2 才能启动，是否继续？
chinesesimplified.WebView2InstallFailedSilent=WebView2 Runtime 自动安装失败，请手动安装后重试。
chinesesimplified.WebView2InstallAborted=安装已取消：缺少 WebView2 Runtime。
chinesesimplified.WebView2ExecFailed=无法启动 WebView2 安装程序。
chinesesimplified.WebView2ManualHint=请从 https://developer.microsoft.com/microsoft-edge/webview2/ 下载并安装 WebView2 Runtime。
english.WebView2InstallFailed=Failed to install the WebView2 Runtime automatically (no network or blocked by a proxy). Continue installing MyBooks? The app will not start until WebView2 is installed.
english.WebView2InstallFailedSilent=Failed to install the WebView2 Runtime automatically. Install it manually and try again.
english.WebView2InstallAborted=Installation cancelled: the WebView2 Runtime is missing.
english.WebView2ExecFailed=Could not start the WebView2 installer.
english.WebView2ManualHint=Download and install the WebView2 Runtime from https://developer.microsoft.com/microsoft-edge/webview2/
chinesesimplified.MigrateShortcutLabel=迁移旧版 WSL2 数据
chinesesimplified.MigrateShortcutComment=从旧版 MyBooks Service（WSL2）复制书库和账号
chinesesimplified.MigrateStatus=正在迁移旧版 WSL2 数据...
chinesesimplified.MigrateScriptMissing=未找到迁移脚本：%1。安装包可能不完整，请重新安装。
chinesesimplified.MigrateExecFailed=无法启动迁移工具，旧版数据未迁移。可从开始菜单重新运行「迁移旧版 WSL2 数据」。
chinesesimplified.MigrateFailed=旧版数据迁移未完成（退出码 %1）。书库和账号没有被改动；安装器不会自动启动新版。排除问题后可从开始菜单重新运行「迁移旧版 WSL2 数据」。
english.MigrateShortcutLabel=Migrate legacy WSL2 data
english.MigrateShortcutComment=Copy the library and accounts from the legacy MyBooks Service (WSL2)
english.MigrateStatus=Migrating legacy WSL2 data...
english.MigrateScriptMissing=Migration script not found: %1. The installer may be incomplete; please reinstall.
english.MigrateExecFailed=Could not start the migration tool. Legacy data was not migrated. You can retry from the Start menu: Migrate legacy WSL2 data.
english.MigrateFailed=Legacy data migration did not finish (exit code %1). The library and accounts were not changed; the installer will not launch the app automatically. Fix the problem, then retry from the Start menu: Migrate legacy WSL2 data.

[Code]
// 迁移失败时不再自动启动新版，避免用户落到「空库 + 已初始化」状态。
var
  MigrationFailed: Boolean;

// WebView2 Runtime 检测：微软官方的 EdgeUpdate Clients 注册表项。
function ReadWebView2Version(RootKey: Integer; const SubKey: String): String;
var
  Version: String;
begin
  Result := '';
  if RegQueryStringValue(RootKey, SubKey, 'pv', Version) then
    Result := Version;
end;

function IsWebView2Version(const Version: String): Boolean;
begin
  Result := (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed(): Boolean;
var
  V64, V64x86, V32, VUser: String;
begin
  V64 := ReadWebView2Version(HKLM64,
    'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  V64x86 := ReadWebView2Version(HKLM64,
    'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  V32 := ReadWebView2Version(HKLM32,
    'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  VUser := ReadWebView2Version(HKCU,
    'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  Result := IsWebView2Version(V64);
  if not Result then Result := IsWebView2Version(V64x86);
  if not Result then Result := IsWebView2Version(V32);
  if not Result then Result := IsWebView2Version(VUser);
end;

// 迁移失败时不再自动启动新版（[Run] Check 调用）。Inno Pascal 是单遍编译，
// 必须放在 WebView2Installed 之后。
function CanLaunchApp(): Boolean;
begin
  Result := WebView2Installed() and not MigrationFailed;
end;

// 旧版 WSL2 安装器把 <安装目录>\data 绑定到容器 /data，书库在 data\books\library。
// 旧版未显式指定 AppId，Inno 默认用 AppName 作为 AppId，卸载键名即 "MyBooks Service_is1"。
function OldMyBooksDetected(): Boolean;
var
  Location: String;
begin
  Result := False;
  // 与迁移脚本一致：HKCU / HKLM / HKLM32（WOW6432Node）都查
  if RegQueryStringValue(HKCU,
      'Software\Microsoft\Windows\CurrentVersion\Uninstall\MyBooks Service_is1',
      'InstallLocation', Location) then
    Result := FileExists(Location + '\data\books\library\metadata.db');
  if not Result then
    if RegQueryStringValue(HKLM,
        'Software\Microsoft\Windows\CurrentVersion\Uninstall\MyBooks Service_is1',
        'InstallLocation', Location) then
      Result := FileExists(Location + '\data\books\library\metadata.db');
  if not Result then
    if RegQueryStringValue(HKLM32,
        'Software\Microsoft\Windows\CurrentVersion\Uninstall\MyBooks Service_is1',
        'InstallLocation', Location) then
      Result := FileExists(Location + '\data\books\library\metadata.db');
  if not Result then
    Result := FileExists(ExpandConstant('{localappdata}\MyBooks Service\data\books\library\metadata.db'));
  // 桌面版已经初始化过（有 auto.py）时不再默认提供迁移，避免误覆盖新数据；
  // 确需覆盖可手动运行 {app}\tools\migrate-from-wsl2.ps1 -Force。
  if Result then
    Result := not FileExists(ExpandConstant('{app}\data\settings\auto.py'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Installer: String;
  ResultCode: Integer;
begin
  Result := '';
  if WebView2Installed() then
    exit;

  // [Files] 的 dontcopy 文件不会自动解压，必须在这里显式解到 {tmp}。
  try
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
  except
    Result := ExpandConstant('{cm:WebView2InstallAborted}') + #13#10 + ExpandConstant('{cm:WebView2ManualHint}');
    exit;
  end;

  Installer := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  if not FileExists(Installer) then
  begin
    Result := ExpandConstant('{cm:WebView2InstallAborted}') + #13#10 + ExpandConstant('{cm:WebView2ManualHint}');
    exit;
  end;
  if not Exec(Installer, '/silent /install', '', SW_SHOW,
      ewWaitUntilTerminated, ResultCode) then
  begin
    Result := ExpandConstant('{cm:WebView2ExecFailed}') + #13#10 + ExpandConstant('{cm:WebView2ManualHint}');
    exit;
  end;

  // 3010 = 安装成功但需要重启；注册表可能尚未刷新，按成功处理。
  if WebView2Installed() then
    exit;
  if (ResultCode = 0) or (ResultCode = 3010) then
  begin
    if ResultCode = 3010 then
      NeedsRestart := True;
    exit;
  end;

  if WizardSilent then
    Result := ExpandConstant('{cm:WebView2InstallFailedSilent}')
  else if MsgBox(ExpandConstant('{cm:WebView2InstallFailed}'),
      mbError, MB_YESNO) = IDNO then
    Result := ExpandConstant('{cm:WebView2InstallAborted}') + #13#10 + ExpandConstant('{cm:WebView2ManualHint}');
end;

// calibre 7.6 的 portable 目录/资源文件很多，安装进度显示更友好一些。
// 旧版 WSL2 数据迁移也放在这里：[Run] 无法拿到退出码，失败会被静默忽略。
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Script: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  Log('MyBooks Desktop installed to ' + ExpandConstant('{app}'));

  // 静默安装不自动复制（可能几十 GB）；开始菜单入口仍然保留，可手动迁移。
  if WizardSilent then
    Exit;
  if not OldMyBooksDetected() then
    Exit;

  Script := ExpandConstant('{app}\tools\migrate-from-wsl2.ps1');
  if not FileExists(Script) then
  begin
    MigrationFailed := True;
    MsgBox(FmtMessage(CustomMessage('MigrateScriptMissing'), [Script]), mbError, MB_OK);
    Exit;
  end;

  WizardForm.StatusLabel.Caption := CustomMessage('MigrateStatus');
  WizardForm.Update;
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      '-NoProfile -ExecutionPolicy Bypass -File "' + Script + '"',
      ExpandConstant('{app}'), SW_SHOW, ewWaitUntilTerminated, ResultCode) then
  begin
    MigrationFailed := True;
    MsgBox(CustomMessage('MigrateExecFailed'), mbError, MB_OK);
    Exit;
  end;
  if ResultCode <> 0 then
  begin
    MigrationFailed := True;
    MsgBox(FmtMessage(CustomMessage('MigrateFailed'), [IntToStr(ResultCode)]),
      mbError, MB_OK);
  end;
end;
