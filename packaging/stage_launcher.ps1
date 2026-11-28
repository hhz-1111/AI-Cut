<#
.SYNOPSIS
    用 Windows 自带的 C# 编译器把启动器编成 Cut.exe，放进 stage。

.DESCRIPTION
    为什么用 csc.exe 而不是装 .NET SDK / MSBuild：
      · 每台 Win10/11 都带 .NET Framework 4.8，csc 直接能用，构建机零额外依赖；
      · 启动器就四件事（单实例、挑端口、托盘、开浏览器），不需要现代 C# 特性；
      · 编出来 20KB 左右，不增加安装包体积。
    所以源码限定 C# 5 语法（csc.exe 支持的上限）。
#>
param(
    [Parameter(Mandatory = $true)][string]$StageRoot
)

$ErrorActionPreference = 'Stop'
$sourceDir = Join-Path $PSScriptRoot 'launcher'
$candidates = @(
    'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe',
    'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
)
$csc = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $csc) { throw '找不到 csc.exe（.NET Framework 4.x 自带的 C# 编译器）' }

$sources = @(Get-ChildItem -LiteralPath $sourceDir -Filter '*.cs' | Sort-Object Name |
        ForEach-Object { $_.FullName })
if ($sources.Count -lt 3) { throw "启动器源码不完整：$sourceDir 只有 $($sources.Count) 个 .cs" }

$target = Join-Path $StageRoot 'Cut.exe'
Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
$icon = Join-Path $PSScriptRoot 'icon\CUTLINE-Aurora.ico'
if (-not (Test-Path -LiteralPath $icon)) { throw "缺少启动器图标：$icon" }
$arguments = @(
    '/nologo', '/target:winexe', '/optimize+', '/langversion:5',
    "/out:$target",
    "/win32icon:$icon",
    '/r:System.dll', '/r:System.Core.dll', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll'
) + $sources
Write-Host "  [launcher] 编译 $($sources.Count) 个源文件..."
& $csc @arguments 2>$null | Out-Null
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $target)) {
    throw '启动器编译失败（csc 退出码 ' + $LASTEXITCODE + '）'
}

$sha = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
$lines = @(
    "compiler=$csc",
    "icon=$icon",
    "sources=$($sources.Count)",
    "size_kb=$([math]::Round((Get-Item $target).Length / 1KB, 1))",
    "sha256=$sha",
    "built_at=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
)
Set-Content -LiteralPath (Join-Path $StageRoot 'LAUNCHER_INFO.txt') -Value $lines -Encoding UTF8
Write-Host "  [launcher] 完成：Cut.exe，$([math]::Round((Get-Item $target).Length / 1KB, 1)) KB"
