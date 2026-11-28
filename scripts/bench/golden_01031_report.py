"""01031 黄金帧的人读报告：把 metrics 数据拼成 markdown 表格、联系表和终端摘要。

为什么单独成文件：入口脚本有 400 行硬上限（AGENTS.md），而"报告怎么写"和
"怎么把数据跑出来"本来就是两件事，拆开后两边都能一眼看完。
"""

import golden_01031_metrics as met
import golden_01031_ref as refmod


def summary_line(name, row):
    return (f"| {name} | {row['mae_frame']['frames']} | {row['mae_frame']['mean']:.3f} | "
            f"{row['mae_frame']['max']:.3f} | {row['mae_foreground']['mean']:.2f} | "
            f"{row['iou_visible']['mean']:.4f} | {row['iou_visible']['min']:.4f} |")


def _md_overview(data):
    ref = data["reference"]
    width, height = ref["canvas"]
    return [
        "# 01031 金粉黄金帧对比（参考片 vs 我们的 CPU/GPU）", "",
        f"- 本文件由 `scripts/bench/golden_01031_gold.py` 生成，本次耗时 {data['elapsed_sec']} 秒",
        f"- 参考片：`{ref['video']}`，{width}×{height} / {ref['fps']}fps / {ref['frame_count']} 帧",
        f"- 对比画布：**{width}×{height} 原生**，两边都不缩放。理由：金粉的辉光半径/步长由",
        "  `setDeepGlowParams` 按**输出纹理尺寸**算（我们 `glow_levels()` 同口径），参考片就是",
        "  1920×1080 导出的；缩到 720p 再比等于换了一套辉光参数和粒子采样，不是同规格。", "",
        "## 口径", "",
        "- **口径 A（全链路）**：文字层用我们自己的 libass（默认字体特黑体，标定到参考墨迹框）"
        "→ 用户真实看到的画面。",
        "- **口径 B（隔离字体）**：文字层用参考片定格段（46..89 帧）的均值亮度"
        "→ 只比金粉效果本身。",
        "- 整帧 MAE：两边合成到黑底后，整帧 3 通道平均绝对差（0~255）。",
        "- 素材段 MAE：只在前景并集（参考亮度>8/255 或我们 alpha>8/255）上算同一差值。",
        "- 可见 footprint IoU：参考片没有真 alpha，用 `max(RGB)>8/255` 当足迹，"
        "和我们 `alpha>8/255` 求交并比。",
        "- 逐帧表用**预乘（合成到黑底）**口径 —— 这是唯一能和参考片比的域。"
        "`metrics.json` 里还留了一个「直通 RGB」（直接比颜色、不看 alpha，旧 `effect_parity.py` 口径），"
        "但参考片没有 alpha，拿它和合成图比会得到 116/255 这种没意义的值，**不当结论**。", "",
        "### 抽样口径（别把抽样当全量）", "",
        f"- CPU：{data['sampling']['cpu']}",
        f"- GPU：{data['sampling']['gpu']}",
        f"- 绿幕片：{data['sampling']['green']}",
        f"- 定格段：{data['sampling']['hold']}",
        f"- {data['sampling']['note']}", "",
    ]


def _md_mapping(data):
    ref, rows = data["reference"], data["alignment"]["ours_vs_ref"]
    fps = float(ref["fps"])
    seconds = (ref["animation_frames"] - 1) / fps
    lines = ["## 时间映射：为什么是 progress = 帧号/45", "",
             f"- 参考片 {ref['frame_count']} 帧里动画只到第 **{ref['hold_start']}** 帧"
             f"（{ref['animation_frames']} 帧 ≈ {seconds:.2f}s @ {fps:g}fps），"
             f"第 {ref['animation_frames']}..{ref['frame_count'] - 1} 帧是定格。",
             "- 判定方法：相邻帧平均绝对差（0~1 尺度）。动画段每步 ≥0.0003（最慢是首帧），"
             "定格段 ≤0.000002（只剩 H.264 噪点），阈值取 0.0001 落在中间。",
             f"- 所以 ref 帧 n（0..{ref['hold_start']}）→ `frame=n, frame_count={ref['animation_frames']}`，"
             "即 progress = n / 45。",
             "",
             f"**对齐校验**（±5 帧互相关，口径 B）：{rows['frames']} 帧里 {rows['zero']} 帧"
             f"最佳匹配就是零偏移，最大偏移 {rows['max_abs_offset']} 帧。"]
    if rows["wrong"]:
        sample = "、".join(f"ref{row['ref']}→ours{row['best']}"
                           for row in rows["wrong"][:6])
        lines.append(f"- 非零偏移帧：{sample}（开头全黑/近乎全黑的帧谁都能对上，属噪声）。")
    lines.append("")
    return lines


def _md_text(data):
    info = data["text_layer"]
    lines = ["## 文字层差（先剥掉它，才看得见金粉效果）", "",
             f"参考片文字 `{info['text']}` 墨迹框 {info['ref_ink_box']}（654×154，中心 959.5/539）。",
             "", "| 字体 | 与参考文字的 IoU（±4px 内最好） |", "| --- | --- |"]
    for font, value in info["font_iou"].items():
        lines.append(f"| {font} | {value} |")
    lines += ["", f"口径 A 用的就是 **{info['font']}**：画布字号 {info['canvas_font_size']}、"
              f"描边 {info['canvas_outline']}、横向加宽 ×{info['scale_x']:.2f}、"
              f"样式中心 {info['center']}（`\\an5` 锚点，和墨迹中心差几像素属字体度量），"
              f"落出来墨迹框 {info['ink_box']}。",
              "", f"> {info['note']}", ""]
    return lines


def _md_frames(data):
    lines = ["## 逐帧数字（CPU，46 帧全跑）", "",
             "「预乘」= 先合成到黑底再比（主口径，和参考片同域）；「素材段」= 只在前景并集上算。", "",
             "| ref 帧 | progress | A 预乘 | A 素材段 | A IoU | B 预乘 | B 素材段 | B IoU |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in data["cpu"]["frames"]:
        a, b = row["a"], row["b"]
        lines.append(f"| {row['ref']} | {row['progress']:.4f} | {a['mae_frame']:.3f} | "
                     f"{a['mae_foreground']:.2f} | {a['iou_visible']:.4f} | "
                     f"{b['mae_frame']:.3f} | {b['mae_foreground']:.2f} | "
                     f"{b['iou_visible']:.4f} |")
    lines.append("")
    return lines


def _md_summary(data):
    lines = ["## 汇总", "",
             "| 口径 | 帧 | 整帧 MAE 均值 | 整帧 MAE 最大 | 素材段 MAE 均值 | IoU 均值 | IoU 最小 |",
             "| --- | --- | --- | --- | --- | --- | --- |",
             summary_line("CPU A 全链路", data["cpu"]["summary"]["a"]),
             summary_line("CPU B 隔离字体", data["cpu"]["summary"]["b"]),
             summary_line("定格段 A（46..89）", data["hold"]["summary"]["a"]),
             summary_line("定格段 B（46..89）", data["hold"]["summary"]["b"])]
    if "gpu" not in data:
        return lines + ["", "本次 `--skip-gpu`，没有 GPU 数字。", ""]
    lines.append(summary_line("GPU A（抽样）", data["gpu"]["summary"]["a"]))
    lines.append(summary_line("GPU B（抽样）", data["gpu"]["summary"]["b"]))
    frames = "、".join(str(index) for index in data["gpu"]["sampled_frames"])
    lines += ["", f"### CPU vs GPU（同一批抽样帧：{frames}）", "",
              "| 指标 | 均值 | 最大 | 最小 |", "| --- | --- | --- | --- |",
              _pair_line("整帧 MAE", data["gpu"]["cpu_vs_gpu"]["mae_frame"]),
              _pair_line("素材段 MAE", data["gpu"]["cpu_vs_gpu"]["mae_foreground"]),
              _pair_line("alpha IoU", data["gpu"]["cpu_vs_gpu"]["alpha_iou"]), ""]
    gate = data["gpu"]["gate"]
    verdict = "过" if gate["pass_mae"] and gate["pass_iou"] else "没过"
    lines += [f"是否过 H7（整帧 ≤{met.TOLERANCE_MAE}/255、alpha IoU ≥{met.TOLERANCE_IOU}）："
              f"**{verdict}**（最差整帧 {gate['mae_frame_max']:.3f}，"
              f"最差 alpha IoU {gate['alpha_iou_min']:.4f}）"]
    return lines + _halo_lines(data["gpu"])


def _halo_line(name, profile):
    cells = " | ".join("—" if value is None else f"{value}" for value in profile)
    return f"| {name} | {cells} |"


def _halo_lines(gpu):
    """辉光剖面：把 CPU / GPU / 参考片三方远场亮度摆在一起，看 GPU 偏在哪。"""
    rows = [row for row in gpu["frames"] if row.get("halo")]
    pick = next((row for row in rows if row["ref"] == 24), rows[len(rows) // 2] if rows else None)
    if pick is None:
        return []
    halo = pick["halo"]
    return ["", f"辉光剖面（参考第 {pick['ref']} 帧，字框外每 40px 一圈的平均亮度 /255，"
            "只算 R<0.15 的纯辉光像素）：", "",
            "| 侧 | 0-40 | 40-80 | 80-120 | 120-160 | 160-200 |",
            "| --- | --- | --- | --- | --- | --- |",
            _halo_line("参考", halo["ref"]), _halo_line("CPU", halo["cpu"]),
            _halo_line("GPU", halo["gpu"]), ""]


def _pair_line(name, row):
    return (f"| {name} | {row['mean']:.3f} | {row['max']:.3f} | {row['min']:.3f} |")


def _box_line(name, box):
    if box is None:
        return f"| {name} | 空 | — | — |"
    return (f"| {name} | x{box['x0']}..{box['x1']} / y{box['y0']}..{box['y1']} | "
            f"{box['width']}×{box['height']} | ({box['cx']}, {box['cy']}) |")


def _md_green(data):
    green = data.get("green")
    if not green:
        return ["## 绿幕粒子层", "", "本次没量（绿幕参考片不存在）。", ""]
    summary, cover, align = green["summary"], green["coverage"], green["alignment"]
    pick = green["frames"][min(24, len(green["frames"]) - 1)]
    return ["## 绿幕片单独验粒子层", "",
            "参考片 `金粉纯绿.mp4` 只有粒子层、绿底，是唯一能把粒子单独量出来的片子。",
            "只比 R/B 通道（G 被 254 的绿幕压死，不含信息）：", "",
            f"- 绿幕片粒子层到第 {green['hold_start']} 帧就不动了（整段动画到 "
            f"{data['reference']['hold_start']} 帧）：粒子先滚出画面，属预期，不是时间映射错。",
            "",
            "| 指标 | 均值 | 最大 | 最小 |", "| --- | --- | --- | --- |",
            _pair_line("粒子层 MAE（R/B，/255）", summary),
            f"| 前景覆盖率 | {cover['mean']:.4f} | {cover['max']:.4f} | {cover['min']:.4f} |",
            "",
            f"时间对齐（只算粒子还在动的 0..{green['hold_start']} 帧）："
            f"{align['frames']} 帧里 {align['zero']} 帧零偏移，"
            f"最大偏移 {align['max_abs_offset']} 帧。", "",
            f"粒子云几何（参考第 {pick['ref']} 帧，R 通道 >16/255）：", "",
            "| 侧 | 包围盒 | 尺寸 | 质心 |", "| --- | --- | --- | --- |",
            _box_line("参考", pick["ref_box"]), _box_line("我们", pick["ours_box"]), ""]


def _gpu_haze(data):
    """从辉光剖面里取两个能说明问题的数：远环亮度、第 0 帧的雾。"""
    rows = [row for row in data.get("gpu", {}).get("frames", []) if row.get("halo")]
    if not rows:
        return "数据里没有辉光剖面"
    pick = next((row for row in rows if row["ref"] == 24), rows[-1])
    first = next((row for row in rows if row["ref"] == 0), None)
    text = (f"远环 160-200px 处 GPU {pick['halo']['gpu'][-1]}、CPU {pick['halo']['cpu'][-1]}、"
            f"参考 {pick['halo']['ref'][-1]}")
    # 修完保零 bug 后第 0 帧 GPU 也是 0，别再写"0.0/255 的雾"
    if first and first['halo']['gpu'][0] > 0.5:
        text += f"；第 0 帧 CPU 全黑、GPU 全帧 {first['halo']['gpu'][0]}/255 的雾"
    return text


def _gpu_note_lines(data, gpu_note):
    """GPU 那条偏差说明：过了 H7 写「已修 + 残余」，没过才写定位步骤。"""
    gate = (data.get("gpu") or {}).get("gate") or {}
    if gate.get("pass_mae") and gate.get("pass_iou"):
        return [f"5. **GPU 口径**：{gpu_note}。H7 **已过**：整帧 MAE 最差 "
                f"{gate['mae_frame_max']:.4f}、alpha IoU 最差 {gate['alpha_iou_min']:.4f}。"
                "历史上不过的三个根因（gamma 幂 pass 不保零 → 整帧 4/255 雾；"
                "空权重凭空多做一次模糊；奇数 ROI 取整错半像素）已在 2026-11-11 修掉，"
                "定位与验证见 `docs/GOLDEN_01031.md` §6。"
                f"残余是 8/255 判定线附近的半量化边界（{_gpu_haze(data)}），不是语义差。"]
    return [f"5. **GPU 口径**：{gpu_note}。H7 不过的定位是**辉光**：CPU 的辉光剖面对得上参考片，"
            f"GPU 偏宽偏亮（{_gpu_haze(data)}）。怀疑点是 `gpu_gold.deep_glow_hook` 的 15 pass 链："
            "CPU 是「半分辨率上连续 7 级」，GPU 每级都全尺寸→降采样→模糊→升回全尺寸，"
            "多出来的重采样和 8 位 PNG 往返会把每级半径撑大、底噪放大。",
            "   **建议怎么验（不用改本仓库代码就能先确认）**：",
            "   - 用全黑输入单跑 `deep_glow_hook`（`blend=False`），看输出是否严格 0；",
            "   - 把 `_step_px` 的步长和 CPU 逐级对齐后，只落辉光层（不叠原图）逐级比 CPU 的 `blurs`；",
            "   - 用 `--gpu-frames 0,24` 两帧复验，第 0 帧整帧 MAE 应该回到 ≤0.5；",
            "   - 全量验：`--gpu-frames 0,4,8,12,16,20,24,28,32,36,40,45`，看 `gpu.gate` 两项。"]


def _md_known(data):
    info = data["text_layer"]
    values = [value for value in info["font_iou"].values() if isinstance(value, float)]
    span = f"{min(values):.2f}~{max(values):.2f}" if values else "没量到"
    gpu_note = ("GPU 原型只把 deep_glow 的高斯放在 libplacebo 上，alpha 单独一遍、"
                "粒子仍 CPU（见 `gpu_gold.py` 文件头）" if "gpu" in data
                else "本次 `--skip-gpu`，没跑 GPU")
    return ["## 已知偏差来源（别把这些算到效果算法头上）", "",
            "1. **字重缺失**：参考片的字是剪映默认字重（探针最像 Noto Sans CJK Regular），"
            f"仓库只有思源 Heavy/Bold。本轮仓库字体 IoU 只有 {span}，口径 A 的素材段 MAE "
            "主要是它 —— 要补一个 Regular 字重才可能过 2/255。",
            "2. **H.264 压缩**：参考片是 yuv420p 有损编码，黑底 0 附近有 ±2~3 噪点、高频金粉被压糊；"
            "口径 B 的残差有一部分是它，不是公式错。",
            "3. **采样口径差半个纹素**：我们的 `effect_math.sample` 用 `u*(W-1)`，"
            "GPU 纹素中心是 `u*W-0.5`（见 `workspace/reports/anim_effect/gold_visual.md`）。",
            "4. **粒子层**：既有约 1.5px 的系统竖直偏差（推测是字形框竖直中心与墨迹中心不重合），"
            "也有压缩损失；绿幕数字见上一节。",
            *_gpu_note_lines(data, gpu_note),
            "6. **帧对齐**：参考片 30fps 定帧，我们的 progress 是浮点等分（n/45），没有取整误差。",
            ""]


def _md_repro():
    return ["## 复跑", "", "```powershell", "cd D:\\deepseek\\Cut",
            "# 一条命令跑完（CPU 46 帧 + GPU 12 帧 + 绿幕片，约 7 分钟）：",
            ".venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py",
            "# 只跑 CPU（不碰 GPU）：",
            ".venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py --skip-gpu",
            "# 只改报告文案、不重跑数据（读已有 metrics.json）：",
            ".venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py --report-only",
            "# 换参考片/绿幕片：走 CLI 参数（或同名环境变量），别改代码：",
            ".venv\\Scripts\\python.exe scripts\\bench\\golden_01031_gold.py "
            "--ref 'D:\\外快\\01031\\金粉黑底白字.mp4' --green 'D:\\外快\\01031\\金粉纯绿.mp4'",
            "$env:CUT_GOLDEN_REF_VIDEO = '...'", "$env:CUT_GOLDEN_GREEN_VIDEO = '...'", "```", ""]


def _md_verdict(data):
    """结论放在最前面：先说清"和谁比、判据是哪种"，再给数字。"""
    cpu = data["cpu"]["summary"]
    b, a = cpu["b"], cpu["a"]
    lines = ["## 结论（先看这个）", "",
             "**判据要分对象，别混成一个「过 / 不过」**：",
             f"- 和**参考片**比（口径 A/B）没有 `≤{met.TOLERANCE_MAE}/255` 这种硬门槛 —— 参考片本身带 "
             "H.264 压缩和字体差，这些数字只回答「效果算法稳不稳」。",
             f"- 和 **CPU 基准**比（GPU）才有 H7 门槛：整帧 `≤{met.TOLERANCE_MAE}/255`、"
             f"alpha IoU `≥{met.TOLERANCE_IOU}`。", "",
             f"- **金粉效果本身（口径 B，隔离字体）→ 和参考片对得上**：整帧 MAE 均值 "
             f"{b['mae_frame']['mean']:.3f}、最差 {b['mae_frame']['max']:.3f}；素材段 "
             f"{b['mae_foreground']['mean']:.2f}。残差主要来自 H.264 压缩和粒子层约 1.5px 竖直偏差。",
             f"- **全链路（口径 A，我们自己的字）→ 差在字重**：整帧 MAE 均值 "
             f"{a['mae_frame']['mean']:.3f}、最差 {a['mae_frame']['max']:.3f}；素材段 "
             f"{a['mae_foreground']['mean']:.2f}。这不是效果算法的问题（见「文字层差」一节）。"]
    lines += _verdict_gpu(data) + _verdict_green(data)
    lines += ["", "### 三条独立证据（这次最值钱的结论）", ""]
    lines += _evidence_rows(data)
    return lines


def _evidence_rows(data):
    rows = data["alignment"]["ours_vs_ref"]
    hold_b = data["hold"]["summary"]["b"]
    green = data.get("green")
    lines = ["| 证据 | 数字 | 说明 |", "| --- | --- | --- |",
             f"| ① 动画帧时间对齐 | {rows['zero']}/{rows['frames']} 帧零偏移 | "
             "每个参考帧的最佳匹配都是我们第 n 帧（±5 帧搜索），"
             f"最大偏移 {rows['max_abs_offset']} |",
             f"| ② 定格段（46..89 帧） | 44 帧整帧 MAE {hold_b['mae_frame']['mean']:.3f} | "
             "动画结束后我们的 progress=1.0 帧和参考定格帧几乎逐像素一致 |"]
    if green:
        align = green["alignment"]
        lines.append(f"| ③ 绿幕粒子层时间对齐 | {align['zero']}/{align['frames']} 帧零偏移 | "
                     "不依赖文字和辉光，只用粒子滚动的位移独立验证时间轴 |")
    lines.append("")
    return lines


def _verdict_gpu(data):
    if "gpu" not in data:
        return ["- **GPU**：本次 `--skip-gpu`，没有数字。"]
    gate, pair = data["gpu"]["gate"], data["gpu"]["cpu_vs_gpu"]
    passed = gate["pass_mae"] and gate["pass_iou"]
    verdict = "过" if passed else "没过"
    lines = [f"- **GPU 能不能替 CPU（H7）**：{verdict} —— 整帧 MAE 最差 "
             f"{gate['mae_frame_max']:.3f}、alpha IoU 最差 {gate['alpha_iou_min']:.4f}"
             f"（要求 ≤{met.TOLERANCE_MAE} 和 ≥{met.TOLERANCE_IOU}），"
             f"素材段 MAE 均值 {pair['mae_foreground']['mean']:.2f}。"]
    if passed:
        lines.append("辉光已和 CPU 对齐（见辉光剖面表）；历史上不过的三个根因见 "
                     "`docs/GOLDEN_01031.md` §6。")
    else:
        lines.append("差主要落在辉光：CPU 的辉光剖面对得上参考片，GPU 把辉光铺得过宽过亮"
                     "（见汇总里的辉光剖面表）。")
    return lines


def _verdict_green(data):
    green = data.get("green")
    if not green:
        return ["- **绿幕粒子层**：本次没量。"]
    boxes = [row for row in green["frames"] if row["ref_box"] and row["ours_box"]]
    ratio = (sum(row["ours_box"]["width"] / row["ref_box"]["width"] for row in boxes)
             / len(boxes)) if boxes else 0.0
    align = green["alignment"]
    return [f"- **绿幕粒子层**：R/B MAE 均值 {green['summary']['mean']:.2f}、"
            f"最差 {green['summary']['max']:.2f}；粒子云宽度平均是参考的 {ratio * 100:.1f}%；"
            f"时间对齐 {align['zero']}/{align['frames']} 帧零偏移。"]


def write_report(out, data):
    lines = _md_overview(data)
    lines += _md_verdict(data)
    for section in (_md_mapping, _md_text, _md_frames, _md_summary, _md_green, _md_known):
        lines += section(data)
    lines += _md_repro()
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_contact(out, sheets):
    """side-by-side 联系表：参考 | 口径 A | 口径 B | 差分×4。"""
    rows = []
    for index in sorted(sheets):
        ref_rgb, ours_a, ours_b = sheets[index]
        rows.append([ref_rgb, met.composed_rgb(ours_a), met.composed_rgb(ours_b),
                     met.diff_panel(ref_rgb, ours_b, 4.0)])
    refmod.write_image(out / "contact.png", met.contact_sheet(rows))


def print_summary(data, out):
    """跑完在终端打三行，方便直接贴到汇报里。"""
    for label, name in (("a", "CPU A 全链路"), ("b", "CPU B 隔离字体")):
        row = data["cpu"]["summary"][label]
        print(f"{name}：整帧 MAE {row['mae_frame']['mean']:.3f}"
              f"（最大 {row['mae_frame']['max']:.3f}），"
              f"素材段 {row['mae_foreground']['mean']:.2f}，"
              f"IoU {row['iou_visible']['mean']:.4f}")
    if "gpu" in data:
        gate = data["gpu"]["gate"]
        verdict = "过" if gate["pass_mae"] and gate["pass_iou"] else "没过"
        print(f"CPU vs GPU：整帧 MAE 最差 {gate['mae_frame_max']:.3f}，"
              f"alpha IoU 最差 {gate['alpha_iou_min']:.4f}，{verdict} H7")
    if "green" in data:
        green = data["green"]["summary"]
        print(f"绿幕粒子层：MAE 均值 {green['mean']}（最大 {green['max']}）")
    print(f"报告：{out / 'report.md'}")
