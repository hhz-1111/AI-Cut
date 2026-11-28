<#
.SYNOPSIS
    安装包自动验收：静默装 → 自检 → 模拟同事数据 → 覆盖安装 → 卸载保留数据。

.DESCRIPTION
    在干净机器上也能直接跑，用来替代手工点安装向导：
        powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_installer.ps1

    默认装到 D:\cut-installer-test，测完自动清理；有任何一项失败就抛错（退出码非 0）。
    结果写到 packaging\out\installer-test-report.md。
#>
param(
    [string]$Setup = '',
    [string]$WorkDir = 'D:\cut-installer-test'
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutDir = Join-Path $PSScriptRoot 'out'
. (Join-Path $PSScriptRoot '_safety.ps1')
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Write-Step {
    param([string]$Text)
    Write-Host "== $Text" -ForegroundColor Cyan
}

function Assert-File {
    param([string]$Path, [string]$What)
    if (-not (Test-Path -LiteralPath $Path)) { throw "缺少$What：$Path" }
}

function Invoke-Setup {
    param([string]$Exe, [string]$TargetDir, [switch]$Uninstall)
    $tag = if ($Uninstall) { 'uninstall' } else { 'install' }
    $log = Join-Path $OutDir "installer-test-$tag.log"
    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NOCANCEL', ('/LOG="' + $log + '"'))
    if (-not $Uninstall) { $arguments += @('/CURRENTUSER', ('/DIR="' + $TargetDir + '"')) }
    $process = Start-Process -FilePath $Exe -ArgumentList $arguments -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(600000)) { throw "$tag 超时（10 分钟）" }
    if ($process.ExitCode -ne 0) { throw "$tag 失败（退出码 $($process.ExitCode)）" }
}

function Test-SelfTest {
    param([string]$Root)
    $resultFile = Join-Path $Root 'logs\selftest.txt'
    Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath (Join-Path $Root 'Cut.exe') -ArgumentList '--selftest' `
        -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(180000)) { return '超时' }
    Start-Sleep -Milliseconds 300
    if (-not (Test-Path -LiteralPath $resultFile)) { return "没有结果（退出码 $($process.ExitCode)）" }
    return (Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8).Trim()
}

$checks = [ordered]@{}
function Add-Check([string]$Name, [bool]$Ok, [string]$Detail) {
    $checks[$Name] = @{ Ok = $Ok; Detail = $Detail }
    $mark = if ($Ok) { 'OK  ' } else { 'FAIL' }
    Write-Host ("  [$mark] {0}  {1}" -f $Name, $Detail)
}

try {
    if (-not $Setup) {
        $Setup = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'dist') -Filter 'Cut-Setup-*.exe' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    Assert-File $Setup '安装包'

    Write-Step '清理测试目录'
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue

    Write-Step '静默安装'
    Invoke-Setup -Exe $Setup -TargetDir $WorkDir
    Add-Check '安装：Cut.exe' (Test-Path (Join-Path $WorkDir 'Cut.exe')) $WorkDir
    Add-Check '安装：运行时' (Test-Path (Join-Path $WorkDir 'runtime\python\python.exe')) ''
    Add-Check '安装：前端产物' (Test-Path (Join-Path $WorkDir 'apps\web\dist\index.html')) ''
    Add-Check '安装：许可证' (Test-Path (Join-Path $WorkDir 'licenses\GPL-3.0.txt')) ''
    Add-Check '安装：不含使用说明' (-not (Test-Path (Join-Path $WorkDir '使用说明.md'))) ''
    Add-Type -AssemblyName System.Drawing
    $cutIcon = [System.Drawing.Icon]::ExtractAssociatedIcon((Join-Path $WorkDir 'Cut.exe'))
    Add-Check '图标：Cut.exe 内嵌' ($null -ne $cutIcon) $(if ($cutIcon) { "尺寸 $($cutIcon.Width)x$($cutIcon.Height)" } else { '没取到' })
    if ($cutIcon) { $cutIcon.Dispose() }
    $setupIcon = [System.Drawing.Icon]::ExtractAssociatedIcon($Setup)
    Add-Check '图标：安装包内嵌' ($null -ne $setupIcon) $(if ($setupIcon) { "尺寸 $($setupIcon.Width)x$($setupIcon.Height)" } else { '没取到' })
    if ($setupIcon) { $setupIcon.Dispose() }
    Add-Check '图标：前端图标文件' ((Test-Path (Join-Path $WorkDir 'apps\web\dist\favicon.ico')) -and
        (Test-Path (Join-Path $WorkDir 'apps\web\dist\icon-256.png')) -and
        (Test-Path (Join-Path $WorkDir 'apps\web\dist\manifest.webmanifest'))) ''
    $hasPresets = Test-Path (Join-Path $WorkDir 'presets\manifest.json')
    if ($hasPresets) {
        Add-Check '安装：预设空镜清单' $true ''
        $presetFiles = @(Get-ChildItem -LiteralPath (Join-Path $WorkDir 'presets\library') -Recurse -File `
                -ErrorAction SilentlyContinue)
        Add-Check '安装：预设空镜文件' ($presetFiles.Count -gt 200) "$($presetFiles.Count) 个"
        Add-Check '安装：数字人封面预设' (Test-Path (Join-Path $WorkDir 'assets\digital_human_covers\covers.json')) ''
    }
    else {
        # 0.1.6 起特意不带预设素材/封面：0.1.5 已给老同事装过，避免安装包重复占 1.5GB
        Add-Check '安装：本包不带预设素材' $true '按 0.1.6 要求，已由 0.1.5 提供'
    }

    Write-Step '启动器自检'
    $selfTest = Test-SelfTest -Root $WorkDir
    Add-Check 'Cut.exe --selftest' ($selfTest -like 'OK*') $selfTest

    Write-Step '模拟同事自己的数据'
    $python = Join-Path $WorkDir 'runtime\python\python.exe'
    $projectsFile = Join-Path $WorkDir 'config\projects.json'
    & $python -c "import json,io; p=r'$projectsFile'; d=json.load(io.open(p,encoding='utf-8')); d['projects'][0]['categories']['验收测试分类']={'note':'keep me'}; json.dump(d,io.open(p,'w',encoding='utf-8'),ensure_ascii=False,indent=2)"
    $projectDir = Join-Path $WorkDir 'workspace\projects\prj_acceptance'
    New-Item -ItemType Directory -Force -Path $projectDir | Out-Null
    Set-Content -LiteralPath (Join-Path $projectDir 'timeline.json') -Value '{"test":1}' -Encoding UTF8
    Add-Content -LiteralPath (Join-Path $WorkDir 'config\text_animations.json') -Value '/*marker*/' -Encoding UTF8

    Write-Step '覆盖安装（升级）'
    Invoke-Setup -Exe $Setup -TargetDir $WorkDir
    $category = (Select-String -LiteralPath $projectsFile -Pattern '验收测试分类' | Measure-Object).Count
    $marker = (Select-String -LiteralPath (Join-Path $WorkDir 'config\text_animations.json') -Pattern 'marker' | Measure-Object).Count
    Add-Check '升级：保留自加分类' ($category -ge 1) "命中 $category 处"
    Add-Check '升级：保留工程数据' (Test-Path (Join-Path $projectDir 'timeline.json')) ''
    Add-Check '升级：覆盖静态配置表' ($marker -eq 0) "marker 命中 $marker 处"

    Write-Step '卸载（默认保留数据）'
    Invoke-Setup -Exe (Join-Path $WorkDir 'unins000.exe') -TargetDir $WorkDir -Uninstall
    Start-Sleep -Seconds 2
    Add-Check '卸载：程序已删除' (-not (Test-Path (Join-Path $WorkDir 'Cut.exe'))) ''
    Add-Check '卸载：workspace 保留' (Test-Path (Join-Path $projectDir 'timeline.json')) ''
    Add-Check '卸载：config 保留' (Test-Path $projectsFile) ''
    Add-Check '卸载：无残留服务进程' (-not (Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
                Where-Object { $_.CommandLine -like "*$WorkDir*" })) ''
}
finally {
    Write-Step '清理测试目录'
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue
    $rows = foreach ($name in $checks.Keys) {
        $state = if ($checks[$name].Ok) { '✅' } else { '❌' }
        "| $name | $state $($checks[$name].Detail) |"
    }
    $report = @(
        '# 安装包验收报告',
        '',
        "- 时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
        "- 安装包：$Setup",
        '- 安装方式：静默、按用户、装到临时目录',
        '',
        '| 检查项 | 结果 |',
        '| --- | --- |',
        ($rows -join "`r`n")
    ) -join "`r`n"
    Set-Content -LiteralPath (Join-Path $OutDir 'installer-test-report.md') -Value $report -Encoding UTF8
}

$failed = @($checks.Keys | Where-Object { -not $checks[$_].Ok })
if ($failed.Count) { throw "安装包验收有 $($failed.Count) 项没过：$($failed -join '、')" }
Write-Host ''
Write-Host "安装包验收通过：$Setup"
