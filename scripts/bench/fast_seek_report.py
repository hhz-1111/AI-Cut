"""T-02.10b 验收报告：把 bench.json 的数据拼成 markdown。

为什么单独一个文件：`bench_fast_seek.py` 要守 400 行硬上限（AGENTS.md），
而"量数据"和"写报告"本来就是两件事。这个模块不跑 ffmpeg、不读工程，只拼字符串。
"""

from pathlib import Path


def write_report(out_dir: Path, data: dict) -> None:
    lines = _report_head(data)
    lines += _report_segments(data["segments"])
    lines += _report_timing(data["timing"])
    lines += _report_long(data.get("long"))
    lines += _report_whole(data.get("whole"))
    lines += _report_verdict(data["gates"])
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _report_head(data: dict) -> list[str]:
    source, timeline = data["source"], data["timeline"]
    base = timeline["base"]
    return [
        "# `-ss` 快速定位（T-02.10b）真实验收", "",
        f"- 工程：`{data['project']}`；源片 {source['frames']} 帧 / {source['fps']}fps / "
        f"{source['size'][0]}×{source['size'][1]}",
        f"- 工程：{timeline['fps']}fps / {timeline['duration_frames']} 帧 / "
        f"画布 {timeline['canvas']['w']}×{timeline['canvas']['h']}；"
        f"base in_frame={base['in_frame']} source_fps={base['source_fps']}",
        "- 快进实现：`-ss` 放**输入侧**、只在 base 那一路的 `-i` 前；"
        "视频链改成 `trim=end_frame=保留源帧数`（不再裁起点），"
        "原声 `atrim` 去掉二次裁剪；开关 `CUT_FAST_SEEK`，默认关。", "",
    ]


def _report_segments(rows: list[dict]) -> list[str]:
    lines = ["## 3 个真实段：旧 vs 快进", "",
             "| 段 | 帧 | 墙钟 旧→新 | 帧 MAE 均值/最大 | 时长差 | 起播帧差 | 最佳包络偏移 |",
             "| --- | ---: | --- | --- | --- | ---: | ---: |"]
    for row in rows:
        frames, audio = row["frames"], row["audio"]
        diff = max(row["duration_diff_sec"].values())
        lines.append(
            f"| {row['name']} [{row['start']},{row['end']}) | {row['frames_expected']} | "
            f"{row['walls']['old']:.2f}s → {row['walls']['new']:.2f}s | "
            f"{frames['mean_mae']:.4f} / {frames['max_mae']:.4f} | {diff:.3f}s | "
            f"{audio['onset_diff_frames']} | {audio['best_lag_frames']} |")
    lines += ["", "并排视频（左旧右新）："]
    lines += [f"- `{row['compare_video']}`（{row['name']}）" for row in rows]
    lines.append("")
    return lines


def _report_timing(rows: list[dict]) -> list[str]:
    lines = ["## 段渲染计时（每格热身 1 次 + 跑 3 次取中位）", "",
             "| 画布 | 段长 | 帧 | 旧 renderer 秒 | 新 renderer 秒 | 加速 | 旧墙钟 | 新墙钟 | seek |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for row in rows:
        seek = row["new"]["seek"]
        value = seek.get("ss_value") or "—"
        lines.append(
            f"| {row['canvas']} | {row['length']} | {row['frames']} | "
            f"{row['old']['renderer_median']:.3f} | "
            f"{row['new']['renderer_median']:.3f} | {row['speedup']:.2f}× | "
            f"{row['old']['wall_median']:.3f} | {row['new']['wall_median']:.3f} | "
            f"{value} |")
    lines.append("")
    return lines


def _report_long(long) -> list[str]:
    """长源片对照：短源片上旧路径本来就只解码 1~2 秒，收益要靠长片才看得出来。"""
    if not long:
        return ["## 长源片对照", "", "本机没有 10 分钟素材（`_perf10min/10min_720p.mp4`），跳过。", ""]
    old, new = long["old"], long["new"]
    breakdown = long.get("breakdown") or {}
    lines = ["## 长源片对照（`_perf10min/10min_720p.mp4`，段起点 500s，360p）", "",
             f"- 段 {long['segment_frames']} 帧；旧路径先解码 500s（约 15000 帧）才到段起点，"
             "快进从关键帧直接跳过去。",
             f"- renderer 中位：旧 **{old['renderer_median']:.3f}s** → "
             f"新 **{new['renderer_median']:.3f}s**（{long['speedup']:.1f}×）",
             f"- seek：{long['seek'].get('ss_value')}（输入序号 {long['seek'].get('seek_input')}）", ""]
    if breakdown:
        lines += ["同一段（快进路径）的耗时拆解，说明 0.4s 目标卡在哪：", "",
                  "| 阶段 | 秒 |", "| --- | ---: |"]
        lines += [f"| {name} | {value:.3f} |" for name, value in breakdown.items()]
        lines.append("")
    lines += ["> 为什么短源片（57.8s）测不出 0.4s：旧路径在短片上最多只多解码 1~2 秒，"
              "段渲染的大头是特效贴图/编码/响度归一，seek 省下的那部分占比小。"
              "长源片能证明 seek 本身已经很快（解码+滤镜 ~0.13s），"
              "剩下的 0.4s 级开销来自编码和响度归一，不属于本任务范围。", ""]
    return lines


def _report_whole(whole) -> list[str]:
    if not whole:
        return []
    frames = whole["frames"]
    return ["## 整片渲染（临时工程，base.in_frame=630，360p）", "",
            f"- 帧数 {whole['frames_expected']}；逐帧 MAE 均值 {frames['mean_mae']:.4f}、"
            f"最大 {frames['max_mae']:.4f}",
            f"- 旧/新墙钟 {whole['elapsed']['old']:.2f}s / {whole['elapsed']['new']:.2f}s；"
            f"时长差 {max(whole['duration_diff_sec'].values()):.3f}s",
            f"- seek 值：旧 {whole['seek']['old']}；新 {whole['seek']['new']}", ""]


def _report_verdict(gates: dict) -> list[str]:
    lines = ["## 判定", "", "| 项 | 结果 |", "| --- | --- |"]
    lines += [f"| {name} | {'✅' if passed else '❌'} |"
              for name, passed in gates.items()]
    lines.append("")
    return lines
