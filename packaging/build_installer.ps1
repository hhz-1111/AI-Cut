<#
.SYNOPSIS
    用 Inno Setup 把 packaging\stage 打成 Windows 安装包。

.DESCRIPTION
    前置条件：packaging\stage 已经由 build_stage.ps1 生成。
    编译器：优先用本机已装的 ISCC.exe；没有就自动下载安装到 packaging\cache\inno
    （按用户安装，不需要管理员）。

    产物：packaging\dist\Cut-Setup-<版本>.exe，并写 installer-report.md。
#>
param(
    [string]$InnoHome = '',
    [string]$Version = '',
    [switch]$SkipInnoDownload
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$ProjectRoot = Split-Path $PSScriptRoot -Parent
$Stage = Join-Path $PSScriptRoot 'stage'
$Dist = Join-Path $PSScriptRoot 'dist'
$Cache = Join-Path $PSScriptRoot 'cache'
$Iss = Join-Path $PSScriptRoot 'installer\cut.iss'
$InnoZipUrl = 'https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe'
$InnoDir = Join-Path $Cache 'inno'

function Assert-Exists {
    param([string]$Path, [string]$What)
    if (-not (Test-Path -LiteralPath $Path)) { throw "缺少$What：$Path" }
}

function Get-AppVersion {
    param([string]$Root)
    $line = Select-String -LiteralPath (Join-Path $Root 'pyproject.toml') -Pattern '^version\s*=' |
        Select-Object -First 1
    if (-not $line) { throw 'pyproject.toml 里没找到 version' }
    return ($line.Line -replace '^version\s*=\s*"', '' -replace '".*$', '').Trim()
}

function Install-InnoSetup {
    param([string]$Target)
    if ($SkipInnoDownload) { throw '本机没有 Inno Setup，且传了 -SkipInnoDownload' }
    $installer = Join-Path $Cache 'innosetup-7.1.1-x64.exe'
    if (-not (Test-Path -LiteralPath $installer)) {
        Write-Host '  [inno] 下载 Inno Setup 7 ...'
        & curl.exe -L --fail --silent --show-error --retry 5 --retry-delay 5 `
            --max-time 3600 -o $installer $InnoZipUrl
        if ($LASTEXITCODE -ne 0) { throw '下载 Inno Setup 失败' }
    }
    Write-Host '  [inno] 静默安装到 packaging\cache\inno ...'
    $log = Join-Path $Cache 'inno-install.log'
    $process = Start-Process -FilePath $installer `
        -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/CURRENTUSER', "/DIR=$Target", "/LOG=$log") `
        -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(300000)) { throw 'Inno Setup 安装超时' }
    if ($process.ExitCode -ne 0) { throw "Inno Setup 安装失败（退出码 $($process.ExitCode)），看 $log" }
}

function Resolve-Iscc {
    param([string]$InnoPath)
    if ($InnoPath) {
        $direct = Join-Path $InnoPath 'ISCC.exe'
        Assert-Exists $direct 'Inno Setup 编译器 ISCC.exe'
        return $direct
    }
    $candidates = @(
        (Join-Path $InnoDir 'ISCC.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 7\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 7\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 7\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe')
    )
    foreach ($path in $candidates) {
        if (Test-Path -LiteralPath $path) { return $path }
    }
    Install-InnoSetup -Target $InnoDir
    $installed = Join-Path $InnoDir 'ISCC.exe'
    Assert-Exists $installed 'Inno Setup 编译器 ISCC.exe'
    return $installed
}

function Invoke-Iscc {
    param([string]$Iscc, [string]$AppVersion)
    New-Item -ItemType Directory -Force -Path $Dist | Out-Null
    $arguments = @('/Qp', "/DMyAppVersion=$AppVersion", "/O$Dist", $Iss)
    Write-Host "  [inno] 编译安装包（压缩 400+MB，要几分钟）..."
    & $Iscc @arguments
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup 编译失败（退出码 $LASTEXITCODE）" }
    $output = Join-Path $Dist "Cut-Setup-$AppVersion.exe"
    Assert-Exists $output '安装包产物'
    return $output
}

function Get-InnoVersion {
    param([string]$Iscc)
    # 直接 `& $Iscc /? 2>$null` 在 PS 5.1 + Stop 模式下仍会抛 NativeCommandError；
    # 用 Start-Process 把 stdout/stderr 都重定向到文件，不经过原生 stderr 管道。
    $out = Join-Path $env:TEMP 'iscc-help.txt'
    $err = Join-Path $env:TEMP 'iscc-help.err.txt'
    try {
        Start-Process -FilePath $Iscc -ArgumentList '/?' -Wait -NoNewWindow `
            -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
        $line = Get-Content -LiteralPath $out -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($line) { return $line.Trim() }
    }
    catch { }
    return 'Inno Setup（版本号没取到）'
}

function Write-InstallerReport {
    param([string]$Output, [string]$AppVersion, [string]$Iscc)
    $innoVersion = Get-InnoVersion -Iscc $Iscc
    $stageSize = [math]::Round(((Get-ChildItem -LiteralPath $Stage -Recurse -File |
                    Measure-Object Length -Sum).Sum / 1MB), 1)
    $size = [math]::Round((Get-Item $Output).Length / 1MB, 1)
    $sha = (Get-FileHash -LiteralPath $Output -Algorithm SHA256).Hash
    $lines = @(
        '# 安装包构建报告',
        '',
        "- 构建时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
        "- 版本：$AppVersion",
        "- 安装包：$Output",
        "- 安装包大小：$size MB",
        "- 解压后体积：$stageSize MB",
        "- SHA256：$sha",
        "- 编译器：$innoVersion",
        '- 安装方式：按用户安装（免管理员），默认 %LOCALAPPDATA%\Programs\Cut',
        '',
        '## 安装包验收',
        '',
        '三份自动验收都要跑（结果在 `packaging\out\`）：',
        '',
        '```',
        '# 1) 全新安装 / 覆盖安装 / 卸载',
        'powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_installer.ps1',
        '',
        '# 2) 干净环境 + 中文/空格安装路径（会真出片）',
        'powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_clean_env.ps1 -WorkDir "D:\中文 安装测试\口播 工具"',
        '',
        '# 3) 旧版覆盖安装：素材库 / AI 画像 / 缓存 / key 必须原样保留',
        'powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_upgrade.ps1 -WorkDir "D:\中文 安装测试\口播 工具"',
        '```',
        '',
        '- 报告：`installer-test-report.md`、`clean-env-report.md`、`upgrade-report.md`；',
        '- 旧安装包放 `dist\archive\`，`test_upgrade.ps1` 默认拿它当"旧版本"；',
        '- 不传 -Setup 时自动用 dist 里最新的安装包。'
    ) -join "`r`n"
    $path = Join-Path $Dist 'installer-report.md'
    Set-Content -LiteralPath $path -Value $lines -Encoding UTF8
    return @{ Path = $path; Size = $size; Sha = $sha }
}

$appVersion = if ($Version) { $Version } else { Get-AppVersion -Root $ProjectRoot }
Assert-Exists (Join-Path $Stage 'Cut.exe') '绿色版目录（先跑 build_stage.ps1）'
Assert-Exists (Join-Path $Stage 'runtime\python\python.exe') '绿色版运行时'
Assert-Exists $Iss '安装脚本 cut.iss'

Write-Host "[1/3] 准备 Inno Setup 编译器"
$iscc = Resolve-Iscc -InnoPath $InnoHome
Write-Host "  编译器：$iscc"

Write-Host "[2/3] 编译安装包（版本 $appVersion）"
$output = Invoke-Iscc -Iscc $iscc -AppVersion $appVersion

Write-Host '[3/3] 写报告'
$info = Write-InstallerReport -Output $output -AppVersion $appVersion -Iscc $iscc
Write-Host ''
Write-Host "安装包好了：$output"
Write-Host "大小：$($info.Size) MB"
Write-Host "SHA256：$($info.Sha)"
Write-Host "报告：$($info.Path)"
