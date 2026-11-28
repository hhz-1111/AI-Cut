<#
.SYNOPSIS
    准备 FFmpeg：默认 gyan.dev 的 full build（带 libplacebo/Vulkan），逐项真跑。

.DESCRIPTION
    产品要的滤镜/编码器一个都不能缺（libass 字幕、overlay 换镜、sidechain 闪避、
    nvenc 硬件编码、libplacebo 特效 shader…），所以这里不是"解压完就算"，而是逐项真跑一遍。
    默认下 full build；essentials 没有 libplacebo，GPU 特效出片会直接失败。

    下载物放 packaging\cache，重复构建不再下载。
#>
param(
    [Parameter(Mandatory = $true)][string]$StageRoot,
    [ValidateSet('auto', 'essentials', 'full')][string]$Build = 'full',
    [string]$CacheDir = '',
    #: 走本机已装好的 FFmpeg（网络拉不动时的兜底），传它的 bin 目录
    [string]$LocalDir = '',
    #: 只体检某一个 ffmpeg（排障用，不写 stage）
    [string]$CheckFfmpeg = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path $PSScriptRoot -Parent
if (-not $CacheDir) { $CacheDir = Join-Path $ProjectRoot 'packaging\cache' }
New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null

$SevenZipUrl = 'https://www.7-zip.org/a/7zr.exe'
$Builds = @{
    essentials = @{
        Url  = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.7z'
        Name = 'ffmpeg-release-essentials.7z'
    }
    full        = @{
        Url  = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-full.7z'
        Name = 'ffmpeg-release-full.7z'
    }
}
#: 一个都不能少：缺哪个功能就废了
$RequiredFilters = @(
    'ass', 'overlay', 'sidechaincompress', 'amix', 'loudnorm',
    'gblur', 'drawtext', 'fps', 'scale', 'crop', 'pad', 'setsar', 'afade',
    'libplacebo'
)
$RequiredEncoders = @('h264_nvenc', 'hevc_nvenc', 'libx264', 'aac')

function Get-File {
    param([string]$Url, [string]$Target)
    if (Test-Path -LiteralPath $Target) {
        Write-Host "  [ffmpeg] 已缓存：$(Split-Path $Target -Leaf)"
        return
    }
    Write-Host "  [ffmpeg] 下载 $(Split-Path $Target -Leaf) ..."
    $curl = Get-Command curl.exe -ErrorAction SilentlyContinue
    if ($curl) {
        & curl.exe -L --fail --silent --show-error --max-time 1800 -o $Target $Url
        if ($LASTEXITCODE -ne 0) { throw "下载失败：$Url" }
    }
    else {
        Invoke-WebRequest -Uri $Url -OutFile $Target -UseBasicParsing
    }
}

function Expand-SevenZip {
    param([string]$Archive, [string]$Target)
    $sevenZip = Join-Path $CacheDir '7zr.exe'
    Get-File -Url $SevenZipUrl -Target $sevenZip
    Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    & $sevenZip x $Archive "-o$Target" -y | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "解压失败：$Archive" }
}

function Invoke-Quiet {
    # Windows PowerShell 5.1 在 ErrorActionPreference=Stop 时，原生命令只要往 stderr
    # 写一句就会被当成异常（NativeCommandError）。这里把输出一起收下来，
    # 失败时好把 ffmpeg 的原话带出来，而不是只留一个退出码。
    param([string]$Exe, [string[]]$Arguments, [string]$WorkDir = '')
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($WorkDir) { Push-Location -LiteralPath $WorkDir }
        $output = & $Exe @Arguments 2>&1
        $code = $LASTEXITCODE
        if ($code -ne 0) {
            $script:LastNativeError = (@($output) | Select-Object -Last 4) -join "`n"
        }
        return $code
    }
    finally {
        if ($WorkDir) { Pop-Location }
        $ErrorActionPreference = $old
    }
}

function Test-Libass {
    param([string]$Ffmpeg)
    $temp = Join-Path $CacheDir 'ass-check'
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $temp | Out-Null
    $ass = @(
        '[Script Info]', 'ScriptType: v4.00+', 'PlayResX: 320', 'PlayResY: 240', '',
        '[V4+ Styles]',
        'Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
        'Style: Default,Arial,32,&H00FFFFFF,&H000000FF,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,0,0,0,1',
        '', '[Events]',
        'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text',
        'Dialogue: 0,0:00:00.00,0:00:00.20,Default,,0,0,0,,libass check'
    ) -join "`r`n"
    Set-Content -LiteralPath (Join-Path $temp 'probe.ass') -Value $ass -Encoding Ascii
    # ass= 只认相对文件名（盘符冒号会被当分隔符，见 docs/ENV_VERIFIED.md 3.8），
    # 所以必须切到 ass 所在目录再跑。
    $arguments = @('-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
        '-i', 'color=c=0x202020:s=320x240:d=0.2:r=10', '-vf', 'ass=probe.ass',
        '-frames:v', '1', '-y', 'out.png')
    $code = Invoke-Quiet -Exe $Ffmpeg -Arguments $arguments -WorkDir $temp
    $png = Join-Path $temp 'out.png'
    return ($code -eq 0 -and (Test-Path -LiteralPath $png) -and (Get-Item $png).Length -gt 1000)
}

function Test-Encode {
    param([string]$Ffmpeg, [string]$Encoder)
    $size = if ($Encoder -like '*_nvenc') { '256x256' } else { '128x128' }
    $arguments = @('-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
        '-i', "color=c=black:s=${size}:d=0.2:r=30", '-frames:v', '1',
        '-c:v', $Encoder, '-f', 'null', '-')
    $code = Invoke-Quiet -Exe $Ffmpeg -Arguments $arguments
    if ($code -ne 0) { Write-Host "      [encode] $Encoder 失败：$script:LastNativeError" }
    return ($code -eq 0)
}

function Test-Sidechain {
    param([string]$Ffmpeg)
    $arguments = @('-hide_banner', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.3',
        '-f', 'lavfi', '-i', 'sine=frequency=880:duration=0.3',
        '-filter_complex', '[0:a][1:a]sidechaincompress=threshold=0.05[out]',
        '-map', '[out]', '-f', 'null', '-')
    return ((Invoke-Quiet -Exe $Ffmpeg -Arguments $arguments) -eq 0)
}

function Test-Libplacebo {
    param([string]$Ffmpeg)
    $temp = Join-Path $CacheDir 'placebo-check'
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $temp | Out-Null
    $hook = @(
        '//!DESC invert',
        '//!HOOK MAIN',
        '//!BIND HOOKED',
        '//!SAVE MAIN',
        'vec4 hook() { vec4 c = HOOKED_tex(HOOKED_pos); return vec4(1.0 - c.rgb, c.a); }'
    ) -join "`r`n"
    Set-Content -LiteralPath (Join-Path $temp 'invert.hook') -Value $hook -Encoding Ascii
    $arguments = @('-hide_banner', '-loglevel', 'error', '-f', 'lavfi',
        '-i', 'color=c=0x202020:s=64x64:d=0.2:r=10',
        '-vf', 'libplacebo=custom_shader_path=invert.hook',
        '-frames:v', '1', '-y', 'out.png')
    $code = Invoke-Quiet -Exe $Ffmpeg -Arguments $arguments -WorkDir $temp
    $png = Join-Path $temp 'out.png'
    return ($code -eq 0 -and (Test-Path -LiteralPath $png) -and (Get-Item $png).Length -gt 100)
}

function Get-ListText {
    param([string]$Ffmpeg, [string]$Switch)
    return (& $Ffmpeg -hide_banner $Switch 2>$null) -join "`n"
}

function Test-Build {
    param([string]$Ffmpeg)
    $filters = Get-ListText -Ffmpeg $Ffmpeg -Switch '-filters'
    $encoders = Get-ListText -Ffmpeg $Ffmpeg -Switch '-encoders'
    $result = [ordered]@{}
    $missing = @($RequiredFilters | Where-Object { $filters -notmatch "\b$_\b" })
    $result['缺少滤镜'] = if ($missing.Count) { $missing -join ',' } else { '无' }
    $missingEnc = @($RequiredEncoders | Where-Object { $encoders -notmatch "\b$_\b" })
    $result['缺少编码器'] = if ($missingEnc.Count) { $missingEnc -join ',' } else { '无' }
    $result['libass 真渲染'] = Test-Libass -Ffmpeg $Ffmpeg
    $result['libplacebo 真跑'] = Test-Libplacebo -Ffmpeg $Ffmpeg
    $result['libx264 真编码'] = Test-Encode -Ffmpeg $Ffmpeg -Encoder 'libx264'
    $result['nvenc 真编码'] = Test-Encode -Ffmpeg $Ffmpeg -Encoder 'h264_nvenc'
    $result['sidechain 真跑'] = Test-Sidechain -Ffmpeg $Ffmpeg
    return $result
}

function Install-FfmpegBuild {
    param([string]$Kind)
    $spec = $Builds[$Kind]
    $archive = Join-Path $CacheDir $spec.Name
    $extract = Join-Path $CacheDir ($Kind + '-extract')
    Get-File -Url $spec.Url -Target $archive
    Expand-SevenZip -Archive $archive -Target $extract
    $ffmpeg = Get-ChildItem -LiteralPath $extract -Recurse -Filter 'ffmpeg.exe' |
        Select-Object -First 1
    if (-not $ffmpeg) { throw '解压后找不到 ffmpeg.exe' }
    $bin = $ffmpeg.Directory.FullName
    return @{
        Kind   = $Kind
        Url    = $spec.Url
        Archive = $archive
        Bin    = $bin
        Ffmpeg = $ffmpeg.FullName
        Ffprobe = Join-Path $bin 'ffprobe.exe'
        Checks = Test-Build -Ffmpeg $ffmpeg.FullName
    }
}

function Copy-FfmpegIntoStage {
    param($Info, [string]$StageRoot)
    $target = Join-Path $StageRoot 'runtime\ffmpeg'
    Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Copy-Item -LiteralPath $Info.Ffmpeg -Destination $target -Force
    if (-not (Test-Path -LiteralPath $Info.Ffprobe)) { throw '这个构建没有 ffprobe.exe' }
    Copy-Item -LiteralPath $Info.Ffprobe -Destination $target -Force

    $licenseDir = Join-Path $target 'licenses'
    New-Item -ItemType Directory -Force -Path $licenseDir | Out-Null
    $buildRoot = Split-Path $Info.Bin -Parent
    Get-ChildItem -LiteralPath $buildRoot -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^(LICENSE|README)' } |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $licenseDir -Force }

    $version = (& $Info.Ffmpeg -hide_banner -version 2>$null | Select-Object -First 1)
    $sha = if ($Info.Archive -and (Test-Path -LiteralPath $Info.Archive)) {
        (Get-FileHash -LiteralPath $Info.Archive -Algorithm SHA256).Hash
    }
    else { '(本机已装构建，无下载包)' }
    $lines = @(
        "version=$version",
        "build=$($Info.Kind)",
        "source=$($Info.Url)",
        "archive_sha256=$sha",
        "filters=$($Info.Checks['缺少滤镜'])",
        "encoders=$($Info.Checks['缺少编码器'])",
        "libass=$($Info.Checks['libass 真渲染'])",
        "libplacebo=$($Info.Checks['libplacebo 真跑'])",
        "libx264=$($Info.Checks['libx264 真编码'])",
        "nvenc=$($Info.Checks['nvenc 真编码'])",
        "sidechain=$($Info.Checks['sidechain 真跑'])",
        "built_at=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    )
    Set-Content -LiteralPath (Join-Path $target 'FFMPEG_INFO.txt') -Value $lines -Encoding UTF8

    $size = [math]::Round(((Get-ChildItem -LiteralPath $target -File | Measure-Object Length -Sum).Sum / 1MB), 1)
    return @{ Version = $version; SizeMb = $size; Info = $Info }
}

function Test-AllGood {
    param($Checks)
    return ($Checks['缺少滤镜'] -eq '无') -and
           ($Checks['缺少编码器'] -eq '无') -and
           [bool]$Checks['libass 真渲染'] -and
           [bool]$Checks['libplacebo 真跑'] -and
           [bool]$Checks['libx264 真编码']
}

if ($CheckFfmpeg) {
    Write-Host "  [ffmpeg] 体检：$CheckFfmpeg"
    $checks = Test-Build -Ffmpeg $CheckFfmpeg
    $checks.GetEnumerator() | ForEach-Object { Write-Host "$($_.Key) => $($_.Value)" }
    return
}

if ($LocalDir) {
    $localFfmpeg = Join-Path $LocalDir 'ffmpeg.exe'
    $localFfprobe = Join-Path $LocalDir 'ffprobe.exe'
    if (-not (Test-Path -LiteralPath $localFfmpeg)) { throw "本机 FFmpeg 目录里没有 ffmpeg.exe：$LocalDir" }
    if (-not (Test-Path -LiteralPath $localFfprobe)) { throw "本机 FFmpeg 目录里没有 ffprobe.exe：$LocalDir" }
    Write-Host "  [ffmpeg] 用本机已装构建：$LocalDir"
    $info = @{ Kind = 'local'; Url = "local:$LocalDir"; Archive = ''; Bin = $LocalDir
        Ffmpeg = $localFfmpeg; Ffprobe = $localFfprobe
        Checks = (Test-Build -Ffmpeg $localFfmpeg)
    }
    $info.Checks.GetEnumerator() | ForEach-Object { Write-Host "    $($_.Key): $($_.Value)" }
    if (-not (Test-AllGood -Checks $info.Checks)) { throw '本机自带的 FFmpeg 也不达标（缺滤镜/编码器或跑不起来）' }
    $copied = Copy-FfmpegIntoStage -Info $info -StageRoot $StageRoot
    Write-Host "  [ffmpeg] 完成：$($copied.Version)，$($copied.SizeMb) MB"
    return
}

$order = if ($Build -eq 'auto') { @('full', 'essentials') } else { @($Build) }
$lastChecks = $null
foreach ($kind in $order) {
    Write-Host "  [ffmpeg] 准备 $kind ..."
    $info = Install-FfmpegBuild -Kind $kind
    $lastChecks = $info.Checks
    $lastChecks.GetEnumerator() | ForEach-Object { Write-Host "    $($_.Key): $($_.Value)" }
    if (Test-AllGood -Checks $info.Checks) {
        $copied = Copy-FfmpegIntoStage -Info $info -StageRoot $StageRoot
        Write-Host "  [ffmpeg] 完成：$($copied.Version)，$($copied.SizeMb) MB"
        return
    }
    Write-Host "  [ffmpeg] $kind 不达标，换下一个构建"
}

throw "没有可用的 FFmpeg 构建。最后一次检查结果：$($lastChecks | Out-String)"
