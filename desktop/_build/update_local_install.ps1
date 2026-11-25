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

# 关闭现用实例（2026-11-25 修）：0.9.9→0.9.10 时 CloseMainWindow 后会留下无窗口僵尸进程，
# 旧写法 WaitForExit(20000) 假超时直接 throw，装不上。现在三级降级：
#   ① CloseMainWindow（仅有窗口的） → ② Stop-Process -Force → ③ OpenProcess+TerminateProcess，
# 每一步都以「Get-Process 里 PID 真正消失」为准，而不是信 WaitForExit 的返回值。
function Get-RunningApp([string]$ExePath) {
    @(Get-Process -Name "文献库" -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $ExePath })
}

$instances = Get-RunningApp $installedExe
if ($instances.Count) {
    Write-Host "关闭现用窗口（$($instances.Count) 个进程）…"
    foreach ($instance in $instances) {
        if ($instance.MainWindowHandle -ne 0) { try { [void]$instance.CloseMainWindow() } catch {} }
    }
    $graceDeadline = [DateTime]::UtcNow.AddSeconds(12)
    while ($instances.Count -and [DateTime]::UtcNow -lt $graceDeadline) {
        Start-Sleep -Milliseconds 400
        $instances = Get-RunningApp $installedExe
    }
    if ($instances.Count) {
        Write-Host "未在 12 秒内退出，强制结束 PID $($instances.Id -join ',')"
        foreach ($p in $instances) {
            try { Stop-Process -Id $p.Id -Force -ErrorAction Stop }
            catch { Write-Warning "Stop-Process $($p.Id) 失败：$($_.Exception.Message)" }
        }
        $forceDeadline = [DateTime]::UtcNow.AddSeconds(15)
        while ($instances.Count -and [DateTime]::UtcNow -lt $forceDeadline) {
            Start-Sleep -Milliseconds 300
            $instances = Get-RunningApp $installedExe
        }
        if ($instances.Count) {
            Write-Host "Stop-Process 拿不下（PID $($instances.Id -join ',')），改用 TerminateProcess"
            if (-not ("LitLibKill.Native" -as [type])) {
                Add-Type -Namespace LitLibKill -Name Native -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
public static extern System.IntPtr OpenProcess(uint access, bool inherit, int pid);
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
public static extern bool TerminateProcess(System.IntPtr handle, uint code);
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
public static extern bool CloseHandle(System.IntPtr handle);
'@
            }
            foreach ($p in $instances) {
                $handle = [LitLibKill.Native]::OpenProcess(0x0001, $false, $p.Id)
                if ($handle -ne [IntPtr]::Zero) {
                    [void][LitLibKill.Native]::TerminateProcess($handle, 1)
                    [void][LitLibKill.Native]::CloseHandle($handle)
                }
            }
            Start-Sleep -Seconds 2
            $instances = Get-RunningApp $installedExe
            if ($instances.Count) {
                throw "残留进程无法结束（PID $($instances.Id -join ',')），请手动结束「文献库.exe」后重试。"
            }
        }
    }
    Write-Host "现用实例已全部退出"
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
