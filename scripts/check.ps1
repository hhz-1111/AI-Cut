# 提交前检查：快速测试 + 前端构建
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "找不到 .venv\Scripts\python.exe，请先按 README 建虚拟环境并安装 requirements-dev.txt"
}
if (-not (Test-Path 'apps\web\node_modules')) {
    throw "找不到 apps\web\node_modules，请先执行 npm --prefix apps/web ci"
}

$env:PYTHONPATH = 'apps;tests'
Write-Host '[1/3] Python 快速测试（not render）...'
& $python -m pytest -m 'not render' -q
if ($LASTEXITCODE -ne 0) { throw "pytest 失败，退出码 $LASTEXITCODE" }

Write-Host '[2/3] TypeScript 检查...'
Push-Location 'apps\web'
try {
    & npx tsc -b
    if ($LASTEXITCODE -ne 0) { throw "tsc 失败，退出码 $LASTEXITCODE" }
    Write-Host '[3/3] 前端构建...'
    & npm run build
    if ($LASTEXITCODE -ne 0) { throw "vite build 失败，退出码 $LASTEXITCODE" }
} finally {
    Pop-Location
}

Write-Host '[OK] check passed'
