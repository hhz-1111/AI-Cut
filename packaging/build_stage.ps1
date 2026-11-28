<#
.SYNOPSIS
    总装绿色版：前端构建 → 拷程序/资源 → 裁运行时不 → FFmpeg → 冒烟 → 报告。

.DESCRIPTION
    产物在 packaging\stage，拷到任何 Win10/11 x64 机器上双击「启动.bat」就能用，
    不要求对方装 Python / Node / FFmpeg。

    每一步都验证，不接受"应该能跑"：
      · 前端必须真构建出 dist；
      · 后端测试全绿才继续；
      · 运行时 import 自检；
      · ffmpeg 的滤镜/编码器逐项真跑；
      · 最后把服务真起起来，把界面和花字接口都打一遍；
      · 再从中文目录（目录联接）启动一次，防"只认英文路径"的坑回流。
#>
param(
    [string]$StageRoot = '',
    [switch]$SkipFrontend,
    [switch]$SkipTests,
    [switch]$SkipFfmpeg,
    [switch]$SkipSmoke,
    #: 不带空镜预设素材和数字人封面（0.1.5 已经给老同事装过；新同事需要时再生带素材的包）
    [switch]$NoPresets,
    #: 用本机已装好的 FFmpeg（传 bin 目录）；不传就下载官方构建
    [string]$LocalFfmpegDir = '',
    #: 基础 CPython 目录（含 python.exe）；不传就从项目 .venv 推导 sys.base_prefix
    [string]$BasePython = ''
)

$ErrorActionPreference = 'Stop'
#: 构建机是 Windows PowerShell 5.1：中文日志要把控制台编码掰成 UTF-8，不然输出是乱码
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$ProjectRoot = Split-Path $PSScriptRoot -Parent
if (-not $StageRoot) { $StageRoot = Join-Path $ProjectRoot 'packaging\stage' }
$OutDir = Join-Path $ProjectRoot 'packaging\out'
$Python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
$NodeModules = Join-Path $ProjectRoot 'apps\web\node_modules'
$WebDist = Join-Path $ProjectRoot 'apps\web\dist'
$Total = 10

# 内容组装（拷程序/资源/配置/种子/说明/启动脚本）在 stage_content.ps1
. (Join-Path $PSScriptRoot 'stage_content.ps1')
. (Join-Path $PSScriptRoot '_safety.ps1')

function Write-Step {
    param([int]$Number, [string]$Text)
    Write-Host "[$Number/$Total] $Text" -ForegroundColor Cyan
}

function Assert-Exists {
    param([string]$Path, [string]$What)
    if (-not (Test-Path -LiteralPath $Path)) { throw "缺少$What：$Path" }
}

function Get-AppVersion {
    $line = Select-String -LiteralPath (Join-Path $ProjectRoot 'pyproject.toml') -Pattern '^version\s*=' |
        Select-Object -First 1
    if (-not $line) { throw 'pyproject.toml 里没找到 version' }
    return ($line.Line -replace '^version\s*=\s*"', '' -replace '".*$', '').Trim()
}

function Invoke-FrontendBuild {
    if ($SkipFrontend -and (Test-Path -LiteralPath (Join-Path $WebDist 'index.html'))) {
        Write-Host '  跳过前端构建（用现有 dist）'
        return
    }
    if (-not (Test-Path -LiteralPath $NodeModules)) {
        Write-Host '  安装前端依赖（npm ci）...'
        cmd /c "cd /d `"$ProjectRoot\apps\web`" && npm ci" | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'npm ci 失败' }
    }
    Write-Host '  构建前端（npm run build）...'
    cmd /c "cd /d `"$ProjectRoot\apps\web`" && npm run build" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
    Assert-Exists (Join-Path $WebDist 'index.html') '前端产物 index.html'
}

function Invoke-Tests {
    Write-Host '  跑全量后端测试...'
    Push-Location $ProjectRoot
    try {
        & $Python -m pytest
        if ($LASTEXITCODE -ne 0) { throw '后端测试没全过，先别打包' }
    }
    finally { Pop-Location }
}

function Get-FreePort {
    param([int]$Start = 8199)
    for ($port = $Start; $port -lt ($Start + 40); $port++) {
        $listener = $null
        try {
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
            $listener.Start()
            $listener.Stop()
            return $port
        }
        catch { continue }
        finally { if ($listener) { try { $listener.Stop() } catch {} } }
    }
    throw '找不到空闲端口做冒烟测试'
}

function Test-Http {
    param([string]$Url, [int]$MinBytes = 1)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 60
        $bytes = if ($null -ne $response.RawContentLength) {
            $response.RawContentLength
        }
        elseif ($response.Content -is [byte[]]) { $response.Content.Length }
        else { "$($response.Content)".Length }
        $ok = ($response.StatusCode -eq 200) -and ($bytes -ge $MinBytes)
        return @{ Ok = $ok; Detail = "HTTP $($response.StatusCode)，$bytes 字节" }
    }
    catch {
        return @{ Ok = $false; Detail = $_.Exception.Message }
    }
}

function Invoke-Smoke {
    param([string]$Stage)
    $port = Get-FreePort
    $logDir = Join-Path $Stage 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $env:CUT_FFMPEG = Join-Path $Stage 'runtime\ffmpeg\ffmpeg.exe'
    $env:CUT_FFPROBE = Join-Path $Stage 'runtime\ffmpeg\ffprobe.exe'
    $python = Join-Path $Stage 'runtime\python\python.exe'
    Write-Host "  起服务（端口 $port，目录 $Stage）..."
    $process = Start-Process -FilePath $python `
        -ArgumentList @('-m', 'uvicorn', 'server.api.web:create_web_app', '--factory',
                        '--port', "$port", '--app-dir', 'apps') `
        -WorkingDirectory $Stage -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir 'smoke.out.log') `
        -RedirectStandardError (Join-Path $logDir 'smoke.err.log')
    try {
        $ready = $false
        for ($i = 0; $i -lt 120; $i++) {
            Start-Sleep -Milliseconds 250
            if ($process.HasExited) { throw "服务提前退出（码 $($process.ExitCode)），看 $logDir\smoke.err.log" }
            $health = Test-Http -Url "http://127.0.0.1:$port/api/system/health"
            if ($health.Ok) { $ready = $true; break }
        }
        if (-not $ready) { throw "服务 30 秒内没起来，看 $logDir\smoke.err.log" }

        $base = "http://127.0.0.1:$port"
        $checks = [ordered]@{}
        $checks['首页 index.html'] = Test-Http -Url "$base/" -MinBytes 200
        $checks['应用图标 /favicon.ico'] = Test-Http -Url "$base/favicon.ico" -MinBytes 1000
        $checks['Web 图标清单 /manifest.webmanifest'] = Test-Http -Url "$base/manifest.webmanifest" -MinBytes 100
        $checks['健康检查 /api/system/health'] = Test-Http -Url "$base/api/system/health" -MinBytes 10
        $checks['字体列表 /api/fonts'] = Test-Http -Url "$base/api/fonts" -MinBytes 50
        $checks['字幕动画 /api/subtitle-animations'] = Test-Http -Url "$base/api/subtitle-animations" -MinBytes 50
        $checks['花字列表 /api/huazi/styles'] = Test-Http -Url "$base/api/huazi/styles" -MinBytes 50
        $checks['素材库 /api/library'] = Test-Http -Url "$base/api/library" -MinBytes 10
        $checks['角标 PNG /api/export/overlay/logo'] = Test-Http -Url "$base/api/export/overlay/logo" -MinBytes 1000
        $checks['花字真渲染 /api/huazi/preview/blue_red.png'] = Test-Http -Url "$base/api/huazi/preview/blue_red.png" -MinBytes 1000
        # 金粉/冰雪是整行特效，预览条按预设 id 取；id 见 config/text_animations.json（gold_in/snow_in）
        $checks['金粉预览条 /api/subtitle-animations/gold_in/preview.png'] = Test-Http -Url "$base/api/subtitle-animations/gold_in/preview.png" -MinBytes 1000
        return $checks
    }
    finally {
        if ($process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
}

function Test-CutLauncher {
    param([string]$Stage)
    $exe = Join-Path $Stage 'Cut.exe'
    if (-not (Test-Path -LiteralPath $exe)) { return @{ Ok = $false; Detail = '没有 Cut.exe' } }
    $resultFile = Join-Path $Stage 'logs\selftest.txt'
    Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath $exe -ArgumentList @('--selftest') -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(120000)) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        return @{ Ok = $false; Detail = '启动器自检 120 秒没结束' }
    }
    Start-Sleep -Milliseconds 300
    if (-not (Test-Path -LiteralPath $resultFile)) {
        return @{ Ok = $false; Detail = "没有自检结果（退出码 $($process.ExitCode)）" }
    }
    $text = (Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8).Trim()
    return @{ Ok = ($process.ExitCode -eq 0 -and $text -like 'OK*'); Detail = $text }
}

function Test-CutLauncherUnicodePath {
    param([string]$Stage)
    # 用目录联接造一个中文路径，直接从那儿启动，防止"只认 ANSI 路径"的坑回流
    # （同事把软件装进中文目录时服务起不来）。
    $stageFull = (Resolve-Path -LiteralPath $Stage).Path
    $link = Join-Path (Split-Path -Parent $stageFull) '中文路径自检'
    Remove-Item -LiteralPath $link -Force -Recurse -ErrorAction SilentlyContinue
    try {
        New-Item -ItemType Junction -Path $link -Target $stageFull -ErrorAction Stop | Out-Null
        $exe = Join-Path $link 'Cut.exe'
        $resultFile = Join-Path $link 'logs\selftest.txt'
        Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
        $process = Start-Process -FilePath $exe -ArgumentList @('--selftest') -PassThru -WindowStyle Hidden
        if (-not $process.WaitForExit(120000)) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            return @{ Ok = $false; Detail = '中文路径自检 120 秒没结束' }
        }
        Start-Sleep -Milliseconds 300
        if (-not (Test-Path -LiteralPath $resultFile)) {
            return @{ Ok = $false; Detail = "中文路径下没有自检结果（退出码 $($process.ExitCode)）" }
        }
        $text = (Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8).Trim()
        return @{ Ok = ($process.ExitCode -eq 0 -and $text -like 'OK*'); Detail = $text }
    }
    catch {
        return @{ Ok = $false; Detail = "中文路径自检失败：$($_.Exception.Message)" }
    }
    finally {
        Remove-Item -LiteralPath $link -Force -Recurse -ErrorAction SilentlyContinue
    }
}

function Invoke-WithPresetSeedSkipped {
    param([scriptblock]$Action)
    # 冒烟/自检会真的起服务：不关掉预设播种，后端启动就会把 1.28GB 拷进 stage\workspace
    $previous = $env:CUT_SKIP_PRESET_SEED
    $env:CUT_SKIP_PRESET_SEED = '1'
    try { return (& $Action) }
    finally {
        if ($null -eq $previous) {
            Remove-Item Env:\CUT_SKIP_PRESET_SEED -ErrorAction SilentlyContinue
        }
        else { $env:CUT_SKIP_PRESET_SEED = $previous }
    }
}

function Get-VolumeRows {
    param([string]$Stage)
    $folders = @('runtime', 'apps', 'assets')
    if (Test-Path -LiteralPath (Join-Path $Stage 'presets')) { $folders += 'presets' }
    $folders += @('workspace', 'config')
    $rows = foreach ($folder in $folders) {
        "| $folder | $(Get-SizeMb (Join-Path $Stage $folder)) MB |"
    }
    $cut = Join-Path $Stage 'Cut.exe'
    if (Test-Path -LiteralPath $cut) {
        $rows = @($rows) + ("| Cut.exe（启动器） | {0} KB |" -f [math]::Round((Get-Item $cut).Length / 1KB, 1))
    }
    return $rows
}

function Get-CheckRows {
    param($Checks)
    foreach ($name in $Checks.Keys) {
        $state = if ($Checks[$name].Ok) { '✅' } else { '❌' }
        "| $name | $state $($Checks[$name].Detail) |"
    }
}

#: 报告正文单独一块：Write-Report 只负责取数，不然一个函数就超过 40 行（AGENTS.md 二、2.2）
function Get-ReportText {
    param([string]$Stage, [string]$AppVersion, [string]$PythonVersion,
          [string]$FfmpegLine, $Rows, $CheckRows)
    $presetNote = if (Test-Path -LiteralPath (Join-Path $Stage 'presets')) {
        '只带只读预设：数字人形象封面（`assets/digital_human_covers`，启动时合并）和空镜预设素材（`presets/library`，启动时按内容哈希播种，只补缺不覆盖）。'
    }
    else {
        '本包**不带**空镜预设素材和数字人封面（0.1.5 已经给老同事装过，避免重复占 1.5GB）；新同事需要素材时另出带预设的包。'
    }
    return @(
        '# 绿色版构建报告',
        '',
        "- 构建时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
        "- 版本：$AppVersion",
        "- 产物目录：$Stage",
        "- 安装后体积：$(Get-SizeMb $Stage) MB",
        "- Python：$PythonVersion",
        "- FFmpeg：$FfmpegLine",
        '- 前端：apps/web/dist（Vite 构建产物）',
        '',
        '## 体积分布',
        '',
        '| 目录 | 大小 |',
        '| --- | --- |',
        ($Rows -join "`r`n"),
        '',
        '## 冒烟结果（把服务真起起来打接口）',
        '',
        '| 检查项 | 结果 |',
        '| --- | --- |',
        ($CheckRows -join "`r`n"),
        '',
        '## 有意没带的东西',
        '',
        '- `assets/fonts/HelloFont/` 8 款字由商用字体（约 98MB，不可对外分发）；界面只开放特黑体/思源/OPPO H 三款。',
        '- OPPO Sans 的 B/M/R/L 四个字重（安装包只带 H；界面按实际文件过滤，不会列出缺文件的字重）。',
        '- `workspace/` 的用户数据（工程、素材库、成片、缓存）不带 —— 每个同事自己导入。' + $presetNote,
        '- 人脸模型（YuNet/SFace，约 39MB）：只有离线脚本用，界面没有入口。',
        '',
        '## 下一步',
        '',
        '- 打安装包：`powershell -File packaging\build_installer.ps1`',
        '- 验收：`test_installer.ps1`（安装/升级/卸载）、`test_clean_env.ps1`（干净环境/中文路径）、',
        '  `test_upgrade.ps1`（旧版 → 新版，数据保留 + 自动备份）'
    ) -join "`r`n"
}

function Write-Report {
    param([string]$Stage, $Checks, [string]$AppVersion)
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
    $pythonVersion = (& (Join-Path $Stage 'runtime\python\python.exe') -c 'import sys; print(sys.version.split()[0])')
    $ffmpegLine = (& (Join-Path $Stage 'runtime\ffmpeg\ffmpeg.exe') -hide_banner -version 2>&1 |
        Select-Object -First 1)
    $report = Get-ReportText -Stage $Stage -AppVersion $AppVersion -PythonVersion $pythonVersion `
        -FfmpegLine $ffmpegLine -Rows (Get-VolumeRows -Stage $Stage) `
        -CheckRows (Get-CheckRows -Checks $Checks)
    $path = Join-Path $OutDir 'build-report.md'
    Set-Content -LiteralPath $path -Value $report -Encoding UTF8
    return $path
}

# ---- 主流程 ----
$appVersion = Get-AppVersion
Assert-Exists $Python '项目 venv（先按 README 建好）'
if (-not $BasePython) {
    $BasePython = (& $Python -c 'import sys; print(sys.base_prefix)').Trim()
}
Assert-Exists (Join-Path $BasePython 'python.exe') "基础 Python（$BasePython；可用 -BasePython 指定）"

Write-Step 1 '检查构建前置'
if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { throw '没找到 node.exe（构建前端要用）' }

Write-Step 2 '构建前端'
Invoke-FrontendBuild

Write-Step 3 '跑后端测试'
if ($SkipTests) { Write-Host '  跳过（-SkipTests）' } else { Invoke-Tests }

Write-Step 4 "清理并创建 stage 目录（版本 $appVersion）"
$safeStageRoot = Assert-SafeRemovalTarget $StageRoot 'stage 目录'
Remove-Item -LiteralPath $safeStageRoot -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $StageRoot | Out-Null
Set-Content -LiteralPath (Join-Path $StageRoot 'VERSION.txt') -Value $appVersion -Encoding Ascii

Write-Step 5 '拷程序（后端源码 + 前端产物）'
Copy-App -Stage $StageRoot

Write-Step 6 '拷资源、配置、workspace 种子、预设素材、说明与许可'
Copy-Assets -Stage $StageRoot
Copy-Config -Stage $StageRoot
New-WorkspaceSeed -Stage $StageRoot
if ($NoPresets) {
    Write-Host '  跳过空镜预设和数字人封面（-NoPresets）'
}
else {
    New-PresetSeed -Stage $StageRoot
    New-DigitalHumanCoverAssets -Stage $StageRoot
}
Copy-Docs -Stage $StageRoot

Write-Step 7 '裁剪便携运行时'
& (Join-Path $PSScriptRoot 'stage_runtime.ps1') -StageRoot $StageRoot -BasePython $BasePython

Write-Step 8 '准备 FFmpeg 并校验'
if ($SkipFfmpeg -and (Test-Path -LiteralPath (Join-Path $StageRoot 'runtime\ffmpeg\ffmpeg.exe'))) {
    Write-Host '  跳过（-SkipFfmpeg，stage 里已有 ffmpeg）'
}
else {
    & (Join-Path $PSScriptRoot 'stage_ffmpeg.ps1') -StageRoot $StageRoot -LocalDir $LocalFfmpegDir
}

Write-Step 9 '编译 Cut.exe 启动器'
& (Join-Path $PSScriptRoot 'stage_launcher.ps1') -StageRoot $StageRoot

Write-Step 10 '写兜底启动脚本 + 冒烟测试 + 报告'
New-StartBat -Stage $StageRoot
$checks = @{}
if ($SkipSmoke) { Write-Host '  跳过冒烟（-SkipSmoke）' }
else {
    $checks = Invoke-WithPresetSeedSkipped {
        $result = Invoke-Smoke -Stage $StageRoot
        $result['启动器自检 Cut.exe --selftest'] = Test-CutLauncher -Stage $StageRoot
        $result['中文安装路径自检'] = Test-CutLauncherUnicodePath -Stage $StageRoot
        return $result
    }
    $failed = @($checks.Keys | Where-Object { -not $checks[$_].Ok })
    $checks.GetEnumerator() | ForEach-Object {
        $mark = if ($_.Value.Ok) { 'OK  ' } else { 'FAIL' }
        Write-Host "  [$mark] $($_.Key)  $($_.Value.Detail)"
    }
    if ($failed.Count) { throw "冒烟有 $($failed.Count) 项没过：$($failed -join '、')" }
}
$report = Write-Report -Stage $StageRoot -Checks $checks -AppVersion $appVersion
# 冒烟测试留下的日志/缓存/__pycache__ 不该带给同事
Clear-RuntimeArtifacts -Stage $StageRoot
Write-Host ''
Write-Host "绿色版好了：$StageRoot"
Write-Host "总大小：$(Get-SizeMb $StageRoot) MB"
Write-Host "构建报告：$report"
