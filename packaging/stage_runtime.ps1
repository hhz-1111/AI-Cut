<#
.SYNOPSIS
    把本机的 CPython 3.14 裁剪成可搬运的运行时，塞进 stage\runtime\python。

.DESCRIPTION
    为什么不用现在的 .venv：venv 的 pyvenv.cfg 里写死了本机 base python 的绝对路径，
    拷到别人电脑上直接起不来。这里拷真正的解释器本体，再把它自己不需要的
    （文档/头文件/tcl/PyQt 那批全局包）删掉，最后把项目运行依赖拷进 site-packages。

    拷完会真 import 一遍做自检。不许在"能跑"上想当然。
#>
param(
    [Parameter(Mandatory = $true)][string]$StageRoot,
    #: 基础 CPython 目录（含 python.exe）；不传就从项目 .venv 推导 sys.base_prefix
    [string]$BasePython = '',
    [string]$VenvSitePackages = ''
)

$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path $PSScriptRoot -Parent
if (-not $VenvSitePackages) {
    $VenvSitePackages = Join-Path $ProjectRoot '.venv\Lib\site-packages'
}

#: 开发/测试/图形界面/产品没用到的大件——不该出现在给同事的运行时里
$SkipPackages = @(
    'pip', 'pytest', '_pytest', 'pluggy', 'iniconfig',
    'pygments', 'Pygments', 'httpx', 'httpcore', 'certifi',
    'moderngl', 'moderngl-stubs', 'glcontext', '_moderngl.py', 'py.py', '__pycache__'
)
$SkipLibDirs = @('ensurepip', 'idlelib', 'tkinter', 'turtledemo')
$SkipRootDirs = @('Doc', 'include', 'libs', 'Scripts', 'tcl', '__pycache__')

function Assert-Source {
    param([string]$Path, [string]$What)
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "缺少$What：$Path"
    }
}

if (-not $BasePython) {
    $venvPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    Assert-Source $venvPython '项目 venv python（或用 -BasePython 指定基础 Python）'
    $BasePython = (& $venvPython -c 'import sys; print(sys.base_prefix)').Trim()
}
Assert-Source (Join-Path $BasePython 'python.exe') '基础 Python'

function Copy-BasePython {
    param([string]$Source, [string]$Target)
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Copy-Item -Path (Join-Path $Source '*') -Destination $Target -Recurse -Force
}

function Remove-Unneeded {
    param([string]$Target)
    foreach ($name in $SkipRootDirs) {
        Remove-Item -LiteralPath (Join-Path $Target $name) -Recurse -Force -ErrorAction SilentlyContinue
    }
    foreach ($name in $SkipLibDirs) {
        Remove-Item -LiteralPath (Join-Path $Target "Lib\$name") -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath (Join-Path $Target 'Lib\site-packages') -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $Target '__install__.json') -Force -ErrorAction SilentlyContinue
}

function Copy-RuntimePackages {
    param([string]$Source, [string]$Target)
    $site = Join-Path $Target 'Lib\site-packages'
    New-Item -ItemType Directory -Force -Path $site | Out-Null
    Get-ChildItem -LiteralPath $Source | Where-Object { $SkipPackages -notcontains $_.Name } |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $site -Recurse -Force }
}

function Test-Runtime {
    param([string]$Target)
    $python = Join-Path $Target 'python.exe'
    $code = 'import sys, fastapi, uvicorn, pydantic, cv2, numpy, scenedetect, multipart; print(sys.version)'
    $version = & $python -c $code 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "运行时自检失败（import 起不来）：$version"
    }
    return "$version"
}

function Write-RuntimeInfo {
    param([string]$Target, [string]$Version)
    $size = [math]::Round(((Get-ChildItem -LiteralPath $Target -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
    $lines = @(
        "python=$Version",
        'base=pythoncore-3.14（构建机自带解释器，不记录安装路径）',
        "size_mb=$size",
        "built_at=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    )
    Set-Content -LiteralPath (Join-Path $Target 'RUNTIME_INFO.txt') -Value $lines -Encoding UTF8
    return $size
}

Assert-Source $BasePython '基础 Python'
Assert-Source $VenvSitePackages '项目 venv 的 site-packages'
$target = Join-Path $StageRoot 'runtime\python'
Remove-Item -LiteralPath $target -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $target | Out-Null

Write-Host "  [runtime] 复制解释器本体..."
Copy-BasePython -Source $BasePython -Target $target
Remove-Unneeded -Target $target
Write-Host "  [runtime] 复制运行依赖..."
Copy-RuntimePackages -Source $VenvSitePackages -Target $target
Write-Host "  [runtime] 自检 import..."
$version = Test-Runtime -Target $target
$size = Write-RuntimeInfo -Target $target -Version $version
Write-Host "  [runtime] 完成：$version，$size MB"
