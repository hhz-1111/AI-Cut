@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Cut 后端

echo ============================================
echo   Cut   口播视频翻新
echo ============================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 找不到 .venv\Scripts\python.exe
    echo        请先在这个目录建好虚拟环境。
    goto :end
)

if not exist "config\app.json" (
    if exist "config.example.json" (
        if not exist "config" mkdir config
        copy /y "config.example.json" "config\app.json" >nul
        echo [提示] 已按样板生成 config\app.json
    )
)

if not exist "apps\web\dist\index.html" (
    echo [提示] 前端还没构建过，正在构建（要装 npm 依赖，头一次慢一点）...
    pushd apps\web
    call npm install
    call npm run build
    popd
    echo.
)

echo 正在启动服务，马上就好...
echo 启动后浏览器打开： http://127.0.0.1:8000
echo 关掉这个黑窗口就是停止服务。
echo.

start "" http://127.0.0.1:8000
.venv\Scripts\python.exe -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps

:end
echo.
echo 服务已停止。按任意键关闭窗口。
pause >nul
