[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$desktopProject = Split-Path -Parent $PSScriptRoot
$setup = Get-Item -LiteralPath (Join-Path $desktopProject "dist\科研通_Setup.exe")
$version = $setup.VersionInfo.ProductVersion.Trim()
$expectedHash = ((Get-Content -LiteralPath ($setup.FullName + ".sha256.txt") -Raw).Trim() -split "\s+")[0]
if ((Get-FileHash -LiteralPath $setup.FullName).Hash -ne $expectedHash) { throw "安装包校验值不匹配" }

$registration = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F315D37-2C2A-4E67-A596-2CBB3B80D6C5}_is1"
$previous = Get-ItemProperty -LiteralPath $registration
$installDir = [IO.Path]::GetFullPath($previous.InstallLocation).TrimEnd("\")
$installedExe = Join-Path $installDir "文献库.exe"
$builtApp = Join-Path $desktopProject "dist\文献库"
$buildPython = Join-Path $desktopProject ".venv-build\Scripts\python.exe"
Push-Location $desktopProject
try {
    $port = & $buildPython -c "from backend.config import server_cfg; print(server_cfg()['port'])"
    if ($LASTEXITCODE -ne 0) { throw "无法读取桌面服务端口" }
} finally { Pop-Location }

$instances = @(Get-Process -Name "文献库" -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $installedExe })
foreach ($instance in $instances) {
    if (-not $instance.HasExited) { [void]$instance.CloseMainWindow() }
}
foreach ($instance in $instances) {
    if (-not $instance.WaitForExit(20000)) { throw "现用窗口仍在运行，请先在窗口内保存并关闭。" }
}
Write-Host "正在将 $($previous.DisplayVersion) 升级为 $version"
$options = @("/SP-", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS",
    "/NORESTARTAPPLICATIONS", "/MERGETASKS=desktopicon", ('/DIR="' + $installDir + '"'))
$installer = Start-Process -FilePath $setup.FullName -ArgumentList $options -Wait -PassThru -WindowStyle Hidden
if ($installer.ExitCode -ne 0) { throw "安装向导退出码 $($installer.ExitCode)" }
if ((Get-ItemProperty -LiteralPath $registration).DisplayVersion -ne $version) { throw "已安装版本号不匹配" }
foreach ($rel in @("文献库.exe", "_internal\frontend_dist\index.html")) {
    $builtHash = (Get-FileHash -LiteralPath (Join-Path $builtApp $rel)).Hash
    if ((Get-FileHash -LiteralPath (Join-Path $installDir $rel)).Hash -ne $builtHash) { throw "已安装文件不匹配：$rel" }
}

$shell = New-Object -ComObject WScript.Shell
$shortcuts = foreach ($folder in @("DesktopDirectory", "CommonDesktopDirectory")) {
    $link = Join-Path ([Environment]::GetFolderPath($folder)) "科研通.lnk"
    if (Test-Path -LiteralPath $link) {
        $entry = $shell.CreateShortcut($link)
        if ($entry.TargetPath -eq $installedExe -and -not $entry.Arguments) { $link }
    }
}
$shortcut = @($shortcuts)[0]
if (-not $shortcut) { throw "桌面快捷方式未指向已安装的科研通主窗口" }
Start-Process -FilePath $shortcut
$deadline = [DateTime]::UtcNow.AddSeconds(60)
do {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 2
        $appProcess = Get-Process -Id $health.pid -ErrorAction Stop
        if ($health.version -eq $version -and $health.library_root_ok -and $appProcess.Path -eq $installedExe -and
            $appProcess.MainWindowHandle -ne 0 -and $appProcess.MainWindowTitle -like "*科研通*") {
            Write-Output "桌面快捷方式：$shortcut"
            Write-Output "运行版本：$version，进程 $($appProcess.Id)，程序 $installedExe"
            return
        }
    } catch { Write-Verbose $_ }
    Start-Sleep -Milliseconds 400
} while ([DateTime]::UtcNow -lt $deadline)
throw "已完成安装，桌面快捷方式的窗口或服务未能在 60 秒内通过验证。"
