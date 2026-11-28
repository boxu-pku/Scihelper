; 科研通桌面版 — 每用户安装引导程序（只安装软件，不触碰文献数据）
#define MyAppName "科研通"
#define MyAppVersion "0.9.22"
#define MyAppPublisher "ReKang"
#define MyAppExeName "文献库.exe"

[Setup]
AppId={{8F315D37-2C2A-4E67-A596-2CBB3B80D6C5}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription=科研通安装引导程序
VersionInfoProductName=科研通
DefaultDirName={localappdata}\Programs\ReKang\LitLib
DefaultGroupName=科研通
AllowNoIcons=yes
OutputDir=..\dist
OutputBaseFilename=科研通_Setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinesesimp"; MessagesFile: "vendor\chinese-simplified\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "..\dist\文献库\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 2026-11-24：前端产物是内容哈希文件名（index-<hash>.js），每次构建都会换名。
; 只覆盖不删除的话，历次升级会在安装目录里堆下十几个 1.2MB 的死 chunk
; （0.9.6 升到 0.9.6 时实测已积 17 个、约 20MB）。安装前先清空 assets，再由 [Files] 重写。
Type: filesandordirs; Name: "{app}\_internal\frontend_dist\assets"

[Icons]
Name: "{autoprograms}\科研通"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autoprograms}\科研通待办"; Filename: "{app}\{#MyAppExeName}"; Parameters: "--float"; WorkingDir: "{app}"
Name: "{autodesktop}\科研通"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动科研通"; Flags: nowait postinstall skipifsilent

[Code]
function HasWebView2: Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(HKCU,
    'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
    'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
  if not Result then
    Result := RegQueryStringValue(HKLM32,
      'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
      'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
  if not Result then
    Result := RegQueryStringValue(HKLM64,
      'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}',
      'pv', Version) and (Version <> '') and (Version <> '0.0.0.0');
end;

function InitializeSetup: Boolean;
var
  Response: Integer;
  ErrorCode: Integer;
begin
  Result := True;
  if not HasWebView2 then
  begin
    Response := MsgBox(
      '未检测到 Microsoft WebView2 Runtime。主界面需要此 Windows 组件。' + #13#10#13#10 +
      '【是】打开微软官方下载页（下载后需自行运行安装）' + #13#10 +
      '【否】继续安装科研通，稍后再安装该组件' + #13#10 +
      '【取消】退出安装',
      mbConfirmation, MB_YESNOCANCEL);
    if Response = IDCANCEL then
      Result := False
    else if Response = IDYES then
      ShellExec('open', 'https://go.microsoft.com/fwlink/p/?LinkId=2124703',
        '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
  end;
end;

