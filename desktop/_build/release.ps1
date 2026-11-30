[CmdletBinding()]
param(
    # 不传则自动读代码里的版本号（main.py 与 litlib.iss 必须一致）
    [string]$Version,
    [switch]$SkipBuild,      # 跳过编译，直接用 desktop\dist\科研通_Setup.exe
    [switch]$Draft,          # 建草稿 release，不对外可见
    [switch]$PreRelease,     # 标记为预发布
    [string]$NotesFile,      # 用现成的 Markdown 当发行说明（默认按上个 tag 之后的提交生成）
    [switch]$DryRun          # 只做检查并打印计划，不建 tag / 不推送 / 不建 release
)

$ErrorActionPreference = "Stop"
$Desktop  = Split-Path -Parent $PSScriptRoot          # …\desktop
$RepoRoot = Split-Path -Parent $Desktop               # …\文献库浏览器
$SetupExe = Join-Path $Desktop "dist\科研通_Setup.exe"
$MainPy   = Join-Path $Desktop "backend\main.py"
$IssFile  = Join-Path $Desktop "_build\litlib.iss"

function Step([string]$m) { Write-Host "`n=== $m" -ForegroundColor Cyan }
function Fail([string]$m) { Write-Host "`n[X] $m" -ForegroundColor Red; exit 1 }
function Warn([string]$m) { Write-Host "  ! $m" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 0. 版本号
Step "0/6 版本号"
$vMain = ([regex]'version="([0-9]+\.[0-9]+\.[0-9]+)"').Match(
    (Get-Content -Raw -LiteralPath $MainPy)).Groups[1].Value
$vIss = ([regex]'#define MyAppVersion "([0-9]+\.[0-9]+\.[0-9]+)"').Match(
    (Get-Content -Raw -LiteralPath $IssFile)).Groups[1].Value
if (-not $vMain) { Fail "没在 $MainPy 里找到 version=`"x.y.z`"" }
if ($vMain -ne $vIss) { Fail "版本号不一致：main.py=$vMain  litlib.iss=$vIss" }
if ($Version -and $Version -ne $vMain) { Fail "参数 -Version $Version 与代码版本 $vMain 不一致" }
$Version = $vMain
$Tag = "v$Version"
Write-Host "  版本 $Version  (main.py = litlib.iss = $vMain)"

# ---------------------------------------------------------------- 1. 仓库状态
Step "1/6 仓库状态"
Push-Location $RepoRoot
try {
    $branch = (& git rev-parse --abbrev-ref HEAD).Trim()
    if ($branch -ne "main") { Fail "当前分支 $branch，先切到 main" }

    # 运行期数据文件会被软件改写，不算“未提交改动”
    $runtimeData = @("data/refs.json", "data/citedoi.json", "data/userdata.json")
    $dirty = @(& git status --porcelain --untracked-files=no | Where-Object {
        $_ -and (($_.Substring(3).Trim().Trim('"')) -notin $runtimeData)
    })
    if ($dirty.Count -gt 0) {
        $dirty | ForEach-Object { Write-Host "    $_" }
        Fail "工作区有未提交改动，先提交或还原"
    }

    $localHead = (& git rev-parse HEAD).Trim()
    $remoteHead = @(& git ls-remote origin refs/heads/main 2>$null | ForEach-Object { ($_ -split "`t")[0] })[0]
    if (-not $remoteHead) { $remoteHead = "" }
    if (-not $DryRun -and $remoteHead -ne $localHead) {
        $rShort = if ($remoteHead.Length -ge 7) { $remoteHead.Substring(0, 7) } else { $remoteHead }
        Fail "本地 main ($($localHead.Substring(0,7))) 与远端 origin/main ($rShort) 不一致，先 git push"
    }
    Write-Host "  分支 main @ $($localHead.Substring(0,7))"

    if (& git tag --list $Tag) {
        if ($DryRun) { Warn "tag $Tag 已存在（DryRun 继续）" }
        else { Fail "tag $Tag 已存在，不能重复发版" }
    }
    else { Write-Host "  tag $Tag 未占用" }
}
finally { Pop-Location }

# ---------------------------------------------------------------- 2. 构建
Step "2/6 安装包"
if ($SkipBuild) {
    Write-Host "  跳过构建（-SkipBuild）"
} else {
    if ($DryRun) { Write-Host "  将执行 _build\build_installer.ps1" }
    else {
        Push-Location $Desktop
        try {
            & (Join-Path $PSScriptRoot "build_installer.ps1")
            if ($LASTEXITCODE -ne 0) { Fail "构建失败" }
        }
        finally { Pop-Location }
    }
}
if (-not (Test-Path -LiteralPath $SetupExe)) { Fail "安装包不存在：$SetupExe" }
$exeFile  = Get-Item -LiteralPath $SetupExe
$hash     = (Get-FileHash -LiteralPath $SetupExe -Algorithm SHA256).Hash
$assetExe = "LitLib-Setup-$Version.exe"
Write-Host ("  {0}  {1:N1} MB  SHA-256 {2}" -f $exeFile.Name, ($exeFile.Length / 1MB), $hash)

# ---------------------------------------------------------------- 3. 发行说明
Step "3/6 发行说明"
if ($NotesFile) {
    if (-not (Test-Path -LiteralPath $NotesFile)) { Fail "找不到 $NotesFile" }
    $body = Get-Content -Raw -LiteralPath $NotesFile
    Write-Host "  来自 $NotesFile"
} else {
    Push-Location $RepoRoot
    try {
        $prev = (& git describe --tags --abbrev=0 2>$null)
        $range = if ($prev) { "$prev..HEAD" } else { "HEAD" }
        $commits = @(& git log $range --pretty=format:"- %s")
    }
    finally { Pop-Location }
    $bullets = ($commits | Where-Object { $_ }) -join "`n"
    $body = @"
## 本版变更

$bullets

## 安装

1. 下载 ``$assetExe``，双击安装（每用户安装，不需要管理员权限）。
2. 默认装到 ``%LOCALAPPDATA%\Programs\ReKang\LitLib``，只写程序目录，不动文献库数据。
3. 需要 Windows 10/11 x64；界面依赖系统 WebView2。

## 校验

``````
SHA-256  $hash
``````

附件里另有 ``SHA256SUMS.txt``。
"@
    Write-Host "  按 $(if ($range) { $range } else { '全部提交' }) 生成，$(@($commits).Count) 条"
}
$bodyFile = Join-Path $env:TEMP "litlib_release_$Version.md"
Set-Content -LiteralPath $bodyFile -Value $body -Encoding utf8
Write-Host "  正文 $($body.Length) 字 → $bodyFile"

# ---------------------------------------------------------------- 4. GitHub 凭据
Step "4/6 GitHub 凭据"
$owner = $null; $repo = $null
Push-Location $RepoRoot
try {
    $url = (& git remote get-url origin).Trim()
    if ($url -match 'github\.com[:/](?<o>[^/]+)/(?<r>[^/.]+?)(\.git)?$') {
        $owner = $Matches['o']; $repo = $Matches['r']
    }
}
finally { Pop-Location }
if (-not $owner) { Fail "无法从 origin 解析 owner/repo" }
Write-Host "  仓库 $owner/$repo"

$env:GIT_TERMINAL_PROMPT = "0"
$token = $env:GITHUB_TOKEN
if (-not $token) {
    $cred = "protocol=https`nhost=github.com`n`n" | & git credential fill 2>$null
    $token = (($cred | Where-Object { $_ -like "password=*" }) -replace "^password=", "")
}
if (-not $token) { Fail "拿不到 GitHub 凭据：先手动 git push 一次让 GCM 记住，或设置 `$env:GITHUB_TOKEN" }
$headers = @{ Authorization = "Bearer $token"; "User-Agent" = "litlib-release"; Accept = "application/vnd.github+json" }
try {
    $me = Invoke-RestMethod -Uri "https://api.github.com/user" -Headers $headers -TimeoutSec 30
    Write-Host "  凭据可用：$($me.login)"
}
catch { Fail "GitHub API 认证失败：$($_.Exception.Message)" }

# ---------------------------------------------------------------- 5. tag
Step "5/6 打 tag 并推送"
if ($DryRun) {
    Write-Host "  [DryRun] git tag -a $Tag -m `"科研通 $Tag`" ; git push origin $Tag"
} else {
    Push-Location $RepoRoot
    try {
        & git tag -a $Tag -m "科研通 $Tag"
        if ($LASTEXITCODE -ne 0) { Fail "打 tag 失败" }
        & git push origin $Tag
        if ($LASTEXITCODE -ne 0) { Fail "推送 tag 失败（release 未创建，重试前先删本地 tag：git tag -d $Tag）" }
        Write-Host "  已推送 $Tag"
    }
    finally { Pop-Location }
}

# ---------------------------------------------------------------- 6. release
Step "6/6 创建 release 并上传"
$sumFile = Join-Path $env:TEMP "SHA256SUMS-$Version.txt"
Set-Content -LiteralPath $sumFile -Value ("{0}  {1}" -f $hash.ToLower(), $assetExe) -Encoding ascii

if ($DryRun) {
    Write-Host "  [DryRun] POST /repos/$owner/$repo/releases  tag=$Tag  draft=$([bool]$Draft)"
    Write-Host ("  [DryRun] upload {0} ({1:N1} MB) + SHA256SUMS.txt" -f $assetExe, ($exeFile.Length / 1MB))
    Write-Host "`nDryRun 通过，去掉 -DryRun 即可发版。" -ForegroundColor Green
    exit 0
}

$payload = @{
    tag_name         = $Tag
    name             = "科研通 $Tag"
    body             = $body
    draft            = [bool]$Draft
    prerelease       = [bool]$PreRelease
    generate_release_notes = $false
} | ConvertTo-Json -Depth 4
try {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$owner/$repo/releases" -Method Post `
        -Headers $headers -Body ([Text.Encoding]::UTF8.GetBytes($payload)) `
        -ContentType "application/json; charset=utf-8" -TimeoutSec 60
}
catch { Fail "创建 release 失败：$($_.Exception.Message)" }
Write-Host "  release #$($rel.id)  $($rel.html_url)"

# 安装包改名成 ASCII 再上传（中文文件名在下载器和命令行里容易被转义弄坏）
$stage = Join-Path $env:TEMP $assetExe
Copy-Item -LiteralPath $SetupExe -Destination $stage -Force
Write-Host "  上传安装包…"
$sw = [Diagnostics.Stopwatch]::StartNew()
try {
    $a1 = Invoke-RestMethod -Uri "https://uploads.github.com/repos/$owner/$repo/releases/$($rel.id)/assets?name=$assetExe" `
        -Method Post -Headers $headers -InFile $stage -ContentType "application/octet-stream" -TimeoutSec 1800
    $a2 = Invoke-RestMethod -Uri "https://uploads.github.com/repos/$owner/$repo/releases/$($rel.id)/assets?name=SHA256SUMS.txt" `
        -Method Post -Headers $headers -InFile $sumFile -ContentType "text/plain" -TimeoutSec 120
}
catch { Fail "上传附件失败：$($_.Exception.Message)" }
$sw.Stop()
Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue

Write-Host ("  已上传 {0} ({1:N1} MB) + {2}，耗时 {3:N0} s" -f $a1.name, ($a1.size / 1MB), $a2.name, $sw.Elapsed.TotalSeconds)
Write-Host "`n完成：" -ForegroundColor Green
Write-Host "  版本   $Version"
Write-Host "  tag    $Tag"
Write-Host "  安装包 $($a1.name)  $([math]::Round($a1.size / 1MB, 1)) MB"
Write-Host "  SHA256 $hash"
Write-Host "  页面   $($rel.html_url)"
Write-Host "  直链   https://github.com/$owner/$repo/releases/download/$Tag/$assetExe"
