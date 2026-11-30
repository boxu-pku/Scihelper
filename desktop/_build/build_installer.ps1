[CmdletBinding()]
param(
    [switch]$SkipFrontend,
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$Desktop = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Desktop ".venv-build\Scripts\python.exe"
$Dist = Join-Path $Desktop "dist"

if (-not (Test-Path $Python)) {
    Write-Host "[1/5] 创建 Python 3.12 构建环境"
    & uv venv --python 3.12 (Join-Path $Desktop ".venv-build")
    if ($LASTEXITCODE -ne 0) { throw "uv venv 失败" }
}

Write-Host "[1/5] 检查构建依赖"
& uv pip install --python $Python -r (Join-Path $Desktop "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Python 依赖安装失败" }

$env:PYTHONPATH = $Desktop
& $Python (Join-Path $Desktop "_build\test_install_config.py")
if ($LASTEXITCODE -ne 0) { throw "隔离配置测试失败" }
& $Python -X utf8 (Join-Path $Desktop "_build\test_ai_harness.py")
if ($LASTEXITCODE -ne 0) { throw "AI 助手回归测试失败（harness/库内文件工具/扫描版兜底）" }
& $Python -X utf8 (Join-Path $Desktop "_build\test_ai_resilience.py")
if ($LASTEXITCODE -ne 0) { throw "LLM 调用韧性测试失败（重试/档案回退/费用截断/余额预检）" }
& $Python -X utf8 (Join-Path $Desktop "_build\test_catalog.py")
if ($LASTEXITCODE -ne 0) { throw "目录库回归测试失败（扫描/多主题链接/交叉引用渲染）" }
& $Python -X utf8 (Join-Path $Desktop "_build\test_literature_scope.py")
if ($LASTEXITCODE -ne 0) { throw "每日检索回归测试失败（订阅编辑/范围学习/已入库去重）" }
& $Python -X utf8 (Join-Path $Desktop "_build\test_splash.py")
if ($LASTEXITCODE -ne 0) { throw "启动提示窗回归测试失败（建窗/撤窗/转圈光标）" }

$Index = Join-Path $Desktop "frontend_dist\index.html"
$SourceFiles = @()
$SourceFiles += Get-ChildItem (Join-Path $Desktop "frontend\src") -Recurse -File
$SourceFiles += Get-ChildItem (Join-Path $Desktop "..\static\csl") -File
$SourceFiles += Get-Item (Join-Path $Desktop "..\static\vendor\citeproc.js")
$SourceFiles += Get-ChildItem (Join-Path $Desktop "frontend\public") -Recurse -File -ErrorAction SilentlyContinue
$SourceFiles += Get-Item -Path @(
    (Join-Path $Desktop "frontend\package.json")
    (Join-Path $Desktop "frontend\package-lock.json")
    (Join-Path $Desktop "frontend\vite.config.js")
    (Join-Path $Desktop "frontend\index.html")
)
$NewestSource = ($SourceFiles | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
$FrontendStale = (-not (Test-Path $Index)) -or ((Get-Item $Index).LastWriteTime -lt $NewestSource)

if (-not $SkipFrontend -and $FrontendStale) {
    Write-Host "[2/5] 构建前端"
    Push-Location (Join-Path $Desktop "frontend")
    try {
        if (-not (Test-Path "node_modules")) {
            & npm ci
            if ($LASTEXITCODE -ne 0) { throw "npm ci 失败" }
        }
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
    }
    finally {
        Pop-Location
    }
}
else {
    Write-Host "[2/5] 前端产物已是最新（或已指定跳过）"
}

Write-Host "[3/5] 构建 PyInstaller onedir"
New-Item -ItemType Directory -Force -Path $Dist | Out-Null
Push-Location $Desktop
try {
    & $Python -m PyInstaller --noconfirm --clean `
        --distpath $Dist `
        --workpath (Join-Path $Desktop "_build\work-py312") `
        (Join-Path $Desktop "_build\litlib.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }
}
finally {
    Pop-Location
}

Write-Host "[3/5] 验证程序启动、无控制台重启和数据持久化"
& $Python (Join-Path $PSScriptRoot "smoke_packaged.py") (Join-Path $Dist "文献库\文献库.exe")
if ($LASTEXITCODE -ne 0) { throw "打包程序启动测试失败" }

if (-not $SkipInstaller) {
    Write-Host "[4/5] 编译中文安装向导"
    $Candidates = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    )
    $ISCC = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $ISCC) {
        $ISCC = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    }
    if (-not $ISCC) {
        throw "未找到 Inno Setup。请运行：winget install --id JRSoftware.InnoSetup -e"
    }
    & $ISCC "/Qp" (Join-Path $PSScriptRoot "litlib.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败" }

    $Setup = Join-Path $Dist "科研通_Setup.exe"
    $Hash = Get-FileHash $Setup -Algorithm SHA256
    $HashPath = "$Setup.sha256.txt"
    [IO.File]::WriteAllText($HashPath, ($Hash.Hash + "  科研通_Setup.exe`r`n"))
    Write-Host "[5/5] 完成：$Setup"
    Write-Host "SHA-256：$($Hash.Hash)"
}
else {
    Write-Host "[5/5] 已跳过安装器编译"
}
