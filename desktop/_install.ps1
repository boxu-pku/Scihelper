$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @('DesktopDirectory', 'Programs')) {
    $destination = [Environment]::GetFolderPath($folder)
    $shortcut = $shell.CreateShortcut((Join-Path $destination '科研通.lnk'))
    $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
    $shortcut.Arguments = '"' + (Join-Path $PSScriptRoot '启动软件.vbs') + '"'
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.IconLocation = Join-Path $PSScriptRoot '_build\app.ico'
    $shortcut.Save()
}
Write-Host '科研通快捷方式已创建。'
