# Cut 前端

React 19 + Vite + TypeScript。页面、用法、限制见 [`../../docs/UI.md`](../../docs/UI.md)。

## 开发

```powershell
cd apps\web
npm install
npm run dev     # http://127.0.0.1:5173，/api 代理到 8000
```

先起后端（仓库根目录）：

```powershell
.venv\Scripts\python.exe -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps
```

## 构建

```powershell
npm run build   # tsc -b + vite build，产物在 dist，后端会直接伺服
```

## 结构

```
src/
├─ api/         后端接口客户端 + JSON 类型（字段名保持 snake_case）
├─ lib/         格式化、任务轮询、sessionStorage、时间轴工具
├─ router.tsx   手写 hash 路由（#/、#/library、#/p/:id/{analyze,auto,edit}）
├─ pages/       Home / Library / Analyze / Auto / Editor
├─ components/  ui + 按页面分组
├─ hooks/       数据与编辑器状态
└─ styles/      tokens / base / ui + 各页面 CSS
```

## 约定

- 不引 UI 库、不引路由库，样式用 CSS 变量（`styles/tokens.css`）。
- 后端 JSON 字段不做驼峰转换。
- 缩略图/视频地址统一用 `mediaThumbUrl` / `mediaFileUrl`，不要自己拼 URL。
- 改了页面样式，直接改对应 `styles/*.css`，不要往 `ui.css` 里堆。
