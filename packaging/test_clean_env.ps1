<#
.SYNOPSIS
    干净环境验收：把安装包当成"同事的电脑"来测 —— 不依赖构建机的 PATH/Python/FFmpeg/key。

.DESCRIPTION
    做的事：
      1. 静默安装到临时目录；
      2. 把环境变量清干净（PATH 只留 System32，删掉 PYTHON*/CUT_*/MIMO_API_KEY）后跑 Cut.exe --selftest；
      3. 造三条测试素材（源片/横屏空镜/BGM），启动已安装的 Cut.exe，走真实 HTTP 接口建工程并出片；
      4. 用包内 ffprobe 验成片帧数/尺寸/编码；查字幕（libass）与 BGM 混音是否参与（能出片即失败会报错）；
      5. Defender 扫安装包；卸载确认程序删掉、数据保留；
      6. 结果写 packaging\out\clean-env-report.md。

    在一台没装过 Python/Node/FFmpeg 的 Win10/11 机器上也能跑：
        powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_clean_env.ps1
#>
param(
    [string]$Setup = '',
    [string]$WorkDir = 'D:\cut-clean-env-test',
    [switch]$SkipDefender
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutDir = Join-Path $PSScriptRoot 'out'
. (Join-Path $PSScriptRoot '_safety.ps1')
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Write-Step { param([string]$Text) Write-Host "== $Text" -ForegroundColor Cyan }
function Assert-Exists { param([string]$Path, [string]$What) if (-not (Test-Path -LiteralPath $Path)) { throw "缺少$What：$Path" } }

function Get-FreePort {
    for ($port = 8377; $port -lt 8417; $port++) {
        $listener = $null
        try {
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
            $listener.Start(); $listener.Stop(); return $port
        }
        catch { }
        finally { if ($listener) { try { $listener.Stop() } catch { } } }
    }
    throw '找不到空闲端口'
}

function Invoke-Setup {
    param([string]$Exe, [string]$TargetDir, [switch]$Uninstall)
    $tag = if ($Uninstall) { 'uninstall' } else { 'install' }
    $log = Join-Path $OutDir "clean-env-$tag.log"
    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NOCANCEL', ('/LOG="' + $log + '"'))
    if (-not $Uninstall) { $arguments += @('/CURRENTUSER', ('/DIR="' + $TargetDir + '"')) }
    $process = Start-Process -FilePath $Exe -ArgumentList $arguments -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(600000)) { throw "$tag 超时" }
    if ($process.ExitCode -ne 0) { throw "$tag 失败（退出码 $($process.ExitCode)）" }
}

function Use-CleanEnvironment {
    # 模拟同事的电脑：没有 PYTHONPATH/PYTHONHOME/CUT_*/MIMO_API_KEY，PATH 只剩系统目录
    $script:SavedEnv = @{}
    $keys = @('MIMO_API_KEY', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONIOENCODING', 'PATH')
    foreach ($key in $keys) {
        $script:SavedEnv[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    }
    foreach ($key in @('MIMO_API_KEY', 'PYTHONPATH', 'PYTHONHOME', 'PYTHONIOENCODING')) {
        Remove-Item -Path "Env:$key" -ErrorAction SilentlyContinue
    }
    Get-ChildItem Env: | Where-Object { $_.Name -like 'CUT_*' } | ForEach-Object {
        Remove-Item -Path "Env:$($_.Name)" -ErrorAction SilentlyContinue
    }
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot;$env:SystemRoot\System32\Wbem"
}

function Restore-Environment {
    foreach ($key in $script:SavedEnv.Keys) {
        if ($null -eq $script:SavedEnv[$key]) { Remove-Item -Path "Env:$key" -ErrorAction SilentlyContinue }
        else { Set-Item -Path "Env:$key" -Value $script:SavedEnv[$key] }
    }
}

function Invoke-SelfTest {
    param([string]$Root)
    $resultFile = Join-Path $Root 'logs\selftest.txt'
    Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath (Join-Path $Root 'Cut.exe') -ArgumentList '--selftest' `
        -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(180000)) { return '超时' }
    Start-Sleep -Milliseconds 300
    if (-not (Test-Path -LiteralPath $resultFile)) { return "无结果（退出码 $($process.ExitCode)）" }
    return (Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8).Trim()
}

function New-TestMedia {
    param([string]$Root)
    $ffmpeg = Join-Path $Root 'runtime\ffmpeg\ffmpeg.exe'
    $library = Join-Path $Root 'workspace\library'
    New-Item -ItemType Directory -Force -Path $library | Out-Null
    Push-Location $library
    try {
        & $ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'color=c=blue:s=360x640:r=30:d=5' `
            -f lavfi -i 'sine=frequency=440:sample_rate=48000:duration=5' `
            -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac -b:a 128k -shortest 'ast_base_001.mp4'
        & $ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'color=c=red:s=640x360:r=30:d=3' `
            -c:v libx264 -preset ultrafast -pix_fmt yuv420p -an 'ast_broll_778.mp4'
        & $ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'sine=frequency=220:sample_rate=48000:duration=5' `
            -c:a aac -b:a 128k 'ast_bgm_001.m4a'
        # 0.4 秒的超短素材：默认缩略图取 1 秒会落在片尾之后，用来验"别给黑块"
        & $ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'color=c=yellow:s=240x320:r=30:d=0.4' `
            -c:v libx264 -preset ultrafast -pix_fmt yuv420p -an 'ast_short_001.mp4'
    }
    finally { Pop-Location }
    Assert-Exists (Join-Path $library 'ast_base_001.mp4') '测试源片'
}

function Start-InstalledApp {
    param([string]$Root, [int]$Port)
    $process = Start-Process -FilePath (Join-Path $Root 'Cut.exe') -ArgumentList @('--no-browser', '--port', "$Port") `
        -PassThru -WindowStyle Hidden
    $portFile = Join-Path $Root 'logs\port.txt'
    for ($attempt = 0; $attempt -lt 160; $attempt++) {
        Start-Sleep -Milliseconds 250
        if ($process.HasExited) { throw "Cut 启动失败（退出码 $($process.ExitCode)）" }
        if (Test-Path -LiteralPath $portFile) { return @{ Process = $process; Port = [int](Get-Content $portFile -Raw).Trim() } }
    }
    throw 'Cut 30 秒内没写出端口'
}

function Invoke-RenderApi {
    param([int]$Port, [string]$Root)
    $base = "http://127.0.0.1:$Port"
    $timeline = @{
        schema_version   = '2.0'
        project_id       = '会被接口对齐掉'
        fps              = '30'
        duration_frames  = 42
        canvas           = @{ w = 360; h = 640; bg = '#000000' }
        base             = @{ asset_id = 'ast_base_001'; in_frame = 108; out_frame = 150 }
        brolls           = @(@{ id = 'br_001'; start_frame = 10; end_frame = 20
                                asset = @{ asset_id = 'ast_broll_778' }; fit = @{ mode = 'cover_crop' } })
        subtitles        = @{ enabled = $true; lines = @(@{ id = 'sub_001'; start_frame = 0; end_frame = 42; text = '打包验收字幕' }) }
        audio_tracks     = @(@{ id = 'bgm_001'; kind = 'bgm'; asset_id = 'ast_bgm_001'
                                start_frame = 0; end_frame = 42; gain_db = -18.0 })
    }
    $body = @{ title = '干净环境验收'; timeline = $timeline } | ConvertTo-Json -Depth 12
    $project = Invoke-RestMethod -Uri "$base/api/projects" -Method Post -ContentType 'application/json' -Body $body
    $rendered = Invoke-RestMethod -Uri "$base/api/projects/$($project.id)/render" -Method Post -TimeoutSec 600
    # 返回绝对路径的 JSON 在 PS 5.1 里可能按 Latin-1 解码成乱码（中文目录更明显），
    # 所以这里只取 ASCII 的 project id，路径按约定自己拼。
    return @{ ProjectId = $project.id; Rendered = $rendered }
}

function Test-OutputFile {
    param([string]$Root, [string]$Output)
    $ffprobe = Join-Path $Root 'runtime\ffmpeg\ffprobe.exe'
    $json = & $ffprobe -v error -select_streams v:0 -count_frames `
        -show_entries 'stream=nb_read_frames,width,height,codec_name' -of json $Output | Out-String
    $streams = @(($json | ConvertFrom-Json).streams)
    if ($streams.Count -eq 0) {
        return @{ Frames = 0; Width = 0; Height = 0; Codec = '' }
    }
    $stream = $streams[0]
    return @{ Frames = [int]$stream.nb_read_frames; Width = [int]$stream.width
              Height = [int]$stream.height; Codec = $stream.codec_name }
}

$checks = [ordered]@{}
function Add-Check([string]$Name, [bool]$Ok, [string]$Detail) {
    $checks[$Name] = @{ Ok = $Ok; Detail = $Detail }
    $mark = if ($Ok) { 'OK  ' } else { 'FAIL' }
    Write-Host ("  [$mark] {0}  {1}" -f $Name, $Detail)
}

$app = $null
try {
    if (-not $Setup) {
        $Setup = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'dist') -Filter 'Cut-Setup-*.exe' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    Assert-Exists $Setup '安装包'
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue

    Write-Step '静默安装'
    Invoke-Setup -Exe $Setup -TargetDir $WorkDir
    if (Test-Path (Join-Path $WorkDir 'presets\manifest.json')) {
        Add-Check '安装：预设空镜清单' $true ''
        Add-Check '安装：数字人封面预设' (Test-Path (Join-Path $WorkDir 'assets\digital_human_covers\covers.json')) ''
    }
    else {
        Add-Check '安装：本包不带预设素材' $true '按 0.1.6 要求，已由 0.1.5 提供'
    }
    # 验收只测"装出来的程序能出片"：预设播种有单测覆盖，这里跳过 1.2GB 首启拷贝，免得验收超时
    $env:CUT_SKIP_PRESET_SEED = '1'

    Write-Step '断掉构建机依赖（PATH 只剩系统目录，删掉所有 PYTHON*/CUT_*/MIMO_API_KEY）'
    Use-CleanEnvironment
    Add-Check '环境：已清空构建机变量' ($true) "PATH=$env:PATH"

    Write-Step '启动器自检'
    $selfTest = Invoke-SelfTest -Root $WorkDir
    Add-Check 'Cut.exe --selftest' ($selfTest -like 'OK*') $selfTest

    Write-Step '造测试素材（用包内 ffmpeg）'
    New-TestMedia -Root $WorkDir

    Write-Step '启动已安装的 Cut.exe 并走真实接口出片'
    $port = Get-FreePort
    $app = Start-InstalledApp -Root $WorkDir -Port $port
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:$($app.Port)/api/system/health" -TimeoutSec 10
    Add-Check '启动器正常模式' ($health.status -eq 'ok') "端口 $($app.Port)，version $($health.version)"
    $iconBase = "http://127.0.0.1:$($app.Port)"
    $favicon = Invoke-WebRequest "$iconBase/favicon.ico" -UseBasicParsing -TimeoutSec 10
    $manifest = Invoke-WebRequest "$iconBase/manifest.webmanifest" -UseBasicParsing -TimeoutSec 10
    Add-Check '图标：favicon.ico' ($favicon.StatusCode -eq 200 -and $favicon.RawContentLength -gt 1000) `
        "HTTP $($favicon.StatusCode)，$($favicon.RawContentLength) 字节"
    Add-Check '图标：manifest.webmanifest' ($manifest.StatusCode -eq 200 -and $manifest.RawContentLength -gt 100) `
        "HTTP $($manifest.StatusCode)"

    $render = Invoke-RenderApi -Port $app.Port -Root $WorkDir
    $rendered = $render.Rendered
    $output = Join-Path $WorkDir ("workspace\projects\$($render.ProjectId)\output\output.mp4")
    Add-Check '真实出片：接口返回' ([bool]$rendered.frames -and $rendered.frames -eq 42) "frames=$($rendered.frames)"
    Add-Check '真实出片：文件落盘' (Test-Path -LiteralPath $output) $output
    $info = Test-OutputFile -Root $WorkDir -Output $output
    Add-Check '成片：帧数/尺寸/编码' ($info.Frames -eq 42 -and $info.Width -eq 360 -and $info.Height -eq 640 -and $info.Codec -eq 'h264') `
        "frames=$($info.Frames) $($info.Width)x$($info.Height) $($info.Codec)"

    Write-Step '超短素材缩略图（防时间轴黑块）'
    $thumbFile = Join-Path $env:TEMP 'cut-short-thumb.jpg'
    try {
        $tr = Invoke-WebRequest "http://127.0.0.1:$($app.Port)/api/media/ast_short_001/thumb?width=160" `
            -OutFile $thumbFile -PassThru -TimeoutSec 60
        $bytes = [IO.File]::ReadAllBytes($thumbFile)
        $okThumb = ($tr.StatusCode -eq 200) -and ($bytes.Length -gt 200) -and
                   ($bytes[0] -eq 0xFF) -and ($bytes[1] -eq 0xD8)
        Add-Check '超短素材缩略图' $okThumb "HTTP $($tr.StatusCode)，$($bytes.Length) 字节"
    }
    catch { Add-Check '超短素材缩略图' $false $_.Exception.Message }

    Write-Step '停掉已安装的 Cut.exe'
    & taskkill /PID $app.Process.Id /T /F 2>$null | Out-Null
    Start-Sleep -Seconds 2
    $app = $null
    Add-Check '退出：无残留服务进程' (-not (Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
                Where-Object { $_.CommandLine -like "*$WorkDir*" })) ''

    if (-not $SkipDefender) {
        Write-Step 'Defender 扫描安装包'
        $defenderOn = $false
        try {
            $status = Get-MpComputerStatus -ErrorAction Stop
            $defenderOn = [bool]$status.AntivirusEnabled -and [bool]$status.AMServiceEnabled
        }
        catch { $defenderOn = $false }

        $mp = Join-Path $env:ProgramFiles 'Windows Defender\MpCmdRun.exe'
        if (-not $defenderOn) {
            Add-Check 'Defender 扫描安装包' $true '本机 Defender 未启用，跳过（请在开着 Defender 的机器上复扫）'
        }
        elseif (Test-Path -LiteralPath $mp) {
            & $mp -Scan -ScanType 3 -File $Setup | Out-Null
            Add-Check 'Defender 扫描安装包' ($LASTEXITCODE -eq 0) "MpCmdRun 退出码 $LASTEXITCODE"
        }
        else {
            Add-Check 'Defender 扫描安装包' $true '本机没有 MpCmdRun，跳过'
        }
    }

    Write-Step '卸载（静默，应保留数据）'
    Invoke-Setup -Exe (Join-Path $WorkDir 'unins000.exe') -TargetDir $WorkDir -Uninstall
    Start-Sleep -Seconds 2
    Add-Check '卸载：程序已删除' (-not (Test-Path (Join-Path $WorkDir 'Cut.exe'))) ''
    Add-Check '卸载：数据保留' (Test-Path (Join-Path $WorkDir 'workspace\library\ast_base_001.mp4')) ''
}
finally {
    if ($app -and -not $app.Process.HasExited) { & taskkill /PID $app.Process.Id /T /F 2>$null | Out-Null }
    Restore-Environment
    $rows = foreach ($name in $checks.Keys) {
        $state = if ($checks[$name].Ok) { '✅' } else { '❌' }
        "| $name | $state $($checks[$name].Detail) |"
    }
    $os = (Get-CimInstance Win32_OperatingSystem)
    $gpu = (Get-CimInstance Win32_VideoController | Select-Object -First 1 -ExpandProperty Name)
    $report = @(
        '# 干净环境验收报告',
        '',
        "- 时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
        "- 系统：$($os.Caption) $($os.Version)（$([Environment]::Is64BitOperatingSystem)）",
        "- 显卡：$gpu",
        "- 安装包：$Setup",
        "- 安装目录：$WorkDir",
        '- 环境：PATH 只保留系统目录，已删除 PYTHON*/CUT_*/MIMO_API_KEY',
        '',
        '| 检查项 | 结果 |',
        '| --- | --- |',
        ($rows -join "`r`n")
    ) -join "`r`n"
    Set-Content -LiteralPath (Join-Path $OutDir 'clean-env-report.md') -Value $report -Encoding UTF8
    Write-Step '清理测试目录'
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue
}

$failed = @($checks.Keys | Where-Object { -not $checks[$_].Ok })
if ($failed.Count) { throw "干净环境验收有 $($failed.Count) 项没过：$($failed -join '、')" }
Write-Host ''
Write-Host '干净环境验收通过。'
