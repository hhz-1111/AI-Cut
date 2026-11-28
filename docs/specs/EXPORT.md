# 成片导出：角标 / 警示语 / 文件名 / 文件夹

> 2026-10-25 上线。
> 三张透明底图放在 `assets/overlays/`，说明见那里的 README；界面和接口都从这个功能来。

---

## 一、规则（用户拍板）

| 项 | 规则 |
| --- | --- |
| 叠在哪 | **只叠在被空镜替换的区间**。没换的地方原片自己还有角标/警示语，再叠一遍就是重影 |
| 位置 | **固定不移动**。三张图都是 1080×1920 整画布，位置已经排在图里，整张缩放上去 |
| 层序 | 角标/警示语压在字幕**之上**（合规文字不能被字幕盖住）；默认位置本来就不重叠 |
| 不能和字幕重叠 | 导出前预检：算每条字幕的矩形和启用角标的内容包围盒，撞了就**拦住**，并说清「第几条、哪一秒、压到了哪张图」 |
| 警示语二选一 | 腾讯（右下角三行）和字节（下方单行）在画面底部**像素上互相重叠**，同时开会叠成两行字，所以界面是单选、必选 |
| LOGO | 独立开关，默认开 |
| 文件名 | 默认「工程标题_成片」，非法字符洗干净，重名自动加 `(2)`，**不覆盖** |
| 文件夹 | 默认工程成片目录；路径输入框**直接点就能改**；「浏览…」调本机 Windows 文件夹选择框（置顶在浏览器前面，后端 `POST /export/pick-folder`）；最近用过的目录优先。不存在就建；写不进去报人话。成片永远先在工程目录留一份 `output.mp4` 供播放/下载 |

导出开关**不写进时间轴**：写进去每次导出都会升工程版本，把"版本没变就复用成片"的逻辑撑坏。
设置记在成片记录的 `settings` 里，前端下次打开弹窗用它预填。

---

## 二、接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/projects/{id}/export/options` | 默认文件夹/文件名、两张警示语、上次用过的设置 |
| GET | `/api/export/overlay/{key}` | 角标 PNG 本身（只认 `logo` / `warning_tencent` / `warning_bytedance`） |
| POST | `/api/projects/{id}/export/check` | 预检 `{logo, warning}` → `{ok, problems, warnings}` |
| POST | `/api/export/pick-folder` | 弹本机文件夹选择框 → `{path}` / `{cancelled:true}`；弹不出来 503 人话 |
| POST | `/api/projects/{id}/render` | 可选 body：`{filename, folder, logo, warning, version}` |

`POST /render` 不带 body 时**保持老行为**（渲到工程目录、不加角标），老前端和测试不受影响。
只带 `logo/warning`、不带 `filename/folder` 时算"预览"：加角标但不多存文件。

响应比原来多两个字段：

```jsonc
{
  "filename": "普拉提_成片.mp4",   // 交付后是用户起的名字；不交付时是 output.mp4
  "render_key": "logo=1;warning=tencent",
  "export": {"path": "D:\\成片\\普拉提_成片.mp4", "folder": "D:\\成片",
             "filename": "普拉提_成片.mp4", "renamed": false}
}
```

工程记录 `output` 里也记 `render_key` / `settings` / `export`。
**复用判断要用 `render_key`**：版本一样但开关变了，旧成片不能直接复用。

---

## 三、代码在哪

| 文件 | 干什么 |
| --- | --- |
| `apps/server/infra/render/overlays.py` | 滤镜链：PNG 缩放 + 透明通道 + `enable` 只挂在空镜区间 |
| `apps/server/domain/render/overlay_check.py` | 预检纯函数：字幕矩形 vs 角标包围盒 |
| `apps/server/api/export_support.py` | 开关 → 角标 id、默认名、预检、交付（纯计算为主） |
| `apps/server/api/routes_export.py` | 导出弹窗的三个接口 |
| `apps/server/api/routes_render.py` | 出片 + 下载（带导出参数的分支） |
| `apps/server/infra/media/exports.py` | 复制到目标文件夹、重名加编号、路径校验 |
| `apps/server/infra/config.py` | `export_overlays` / `export_default_warning`：图路径、包围盒、默认值 |
| 前端 `components/editor/Export*.tsx` + `useExportRunner.ts` | 导出弹窗（手动精修页和自动出片页共用） |

---

## 四、怎么验证

```powershell
# 后端（真渲染、真叠图、量像素）
.venv\Scripts\python.exe -m pytest tests\test_api_export.py tests\test_overlay_graph.py `
    tests\test_overlay_check.py tests\test_export_files.py

# 拿真实工程渲两版对比（带角标 / 不带），逐帧比像素 + 拼接触表
.venv\Scripts\python.exe workspace\_tmp\verify_export.py
# 产物：workspace\导出叠加验证.jpg、workspace\output\_check_export\
```

实测结论（2026-10-25，sample_v01，720×1280 / 2039 帧）：

- 空镜外帧与无角标版**像素完全一致**（差 0）；
- 空镜内帧差 4.6 万像素（LOGO + 警示语），右下角红色警示语像素从 170 涨到 2480；
- 预检默认通过（字幕在 70% 高、腾讯警示语上沿 86%，余量 13%）。

---

## 五、已知限制

- 渲染还是同步请求，长片子要等；没有进度/取消（老问题，不在这次范围）。
- 角标按 9:16 画布设计。画布比例差太多会被拉伸，预检只提醒不拦。
- 换 PNG 图后要更新 `config/app.json` 里的 `box`（内容包围盒），否则预检可能漏报/误报；
  量法见 `assets/overlays/README.md`。
- 目前不支持在界面里调角标位置/大小（用户拍板：位置固定）。
- 自动出片默认沿用工程上次导出的角标设置；从没导出过就用「LOGO + 腾讯警示语」，
  之后可以在结果页「导出设置」里改。
- 字幕样式如果是自动量测出来的（`subtitles.style` 自动写入），导出弹窗的预检会按
  实际字号/位置算重叠，不必手动填数值。
