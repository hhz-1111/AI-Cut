# Cut 前端

React 19 + Vite + TypeScript。UI 规范见 [`../../docs/UI_STANDARD.md`](../../docs/UI_STANDARD.md)，
时间轴/区间见 [`../../docs/TIMELINE.md`](../../docs/TIMELINE.md)。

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
npm run build   # tsc -b + vite build，产物在 dist，后端直接伺服
```

## 结构

```
src/
├─ api/         后端接口客户端 + JSON 类型（字段名保持 snake_case）
├─ components/  ui + 按页面分组（home/library/analyze/auto/editor/digital）+ 根目录共享组件（AppShell/Settings/UploadDropzone）
├─ hooks/       数据与编辑器状态
├─ lib/         格式化、帧时间码、媒体 URL、toast、存储
├─ pages/       Home / Library / Analyze / Auto / Editor / DigitalHuman / DigitalHumanCreate
├─ preview/gl/  WebGL2 特效/花字预览
├─ router.tsx   Hash 路由（#/、#/library、#/p/:id/{analyze,auto,edit}、#/digital-human、#/digital-human/create）
└─ styles/      tokens / base / ui + 页面/组件 CSS
```

## 约定

- 不引 UI 库、不引路由库；样式用 CSS 变量（`styles/tokens.css`）。
- 后端 JSON 字段不做驼峰转换。
- 缩略图/视频地址统一用 `mediaThumbUrl` / `mediaFileUrl`，不要自己拼 URL。
- 页面样式改对应 `styles/*.css`，不要往 `ui.css` 堆页面布局。
- `ed-` 是深色编辑器作用域；`mp-` 是素材选择器的深色遮罩 + 浅色面板，不要混说。
- 小确认框可用浅色 `ui/Modal`；媒体预览/大弹层用编辑器深色作用域。
