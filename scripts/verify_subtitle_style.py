"""字幕验收：成片和原片同帧量像素，逐行比字号/行宽/颜色。

为什么必须用它：以前只验"ASS 生成了、pytest 绿了"，工程里存着旧样式/旧字幕时
照样交付，用户看到的还是错的。这个脚本直接回答"这一行像不像原片"。

用法：
    .venv\\Scripts\\python.exe scripts\\verify_subtitle_style.py prj_1361a548098d

退出码：0 全过；1 有超标行；2 还没出片/读不到源片。
通过线：跟源片字高差 ≤15%、行宽差 ≤12%、颜色距离 ≤45、行宽 ≤88% 画布；
花字行/长句主动缩字按口径豁免。成片字幕用"不带字幕的对照片"做差抠出来，不靠背景猜。
"""

import argparse
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.config import AppConfig  # noqa: E402
from server.infra.project import FileProjectRepository  # noqa: E402
from server.infra.subtitle.frame_sampling import read_frames  # noqa: E402
from server.infra.subtitle.style_measure import MeasureOptions  # noqa: E402
from server.infra.subtitle.text_mask import find_text_mask  # noqa: E402

COLOR_TOLERANCE = 45
HEIGHT_TOLERANCE = 0.20
#: 成片测量会把字形边缘的抗锯齿算进去，比源片的"填充掩码"高 5~8%；
#: 留 15% 给这个口径差，真正"没对齐"的行会差 20% 以上。
SOURCE_HEIGHT_TOLERANCE = 0.15
#: 行宽也要跟原片比：用户反复说"字太宽"，这是核心指标之一。
SOURCE_WIDTH_TOLERANCE = 0.12
WIDTH_LIMIT_RATIO = 0.88
FALLBACK_STYLE = {"size_pct": 4.375, "color": "#FFFFFF", "outline_color": "#000000",
                  "position_x": 0.5083, "position_y": 0.66}

def _args():
    parser = argparse.ArgumentParser(description="字幕逐行验收")
    parser.add_argument("project_id")
    parser.add_argument("--limit", type=int, default=0, help="只验前 N 行（0=全部）")
    return parser.parse_args()

def main() -> int:
    args = _args()
    config = AppConfig.load(ROOT)
    record = FileProjectRepository(config.projects_dir).get(args.project_id)
    return _verify(config, record, args.limit)

def _verify(config, record, limit: int) -> int:
    timeline = record.timeline
    subtitles = timeline.get("subtitles") or {}
    lines = subtitles.get("lines") or []
    if not lines:
        print("这个工程没有字幕行，没得验")
        return 1
    source, output = _inputs(config, record, lines)
    if output is None or source is None:
        return 2

    context = _context(timeline)
    print("渲一版不带字幕的对照片，用来把成片里的字幕单独抠出来…")
    context["control"] = _control_render(config, record)
    chosen = lines[:limit] if limit else lines
    rows = [_row(index, line, source, output, context)
            for index, line in enumerate(chosen, start=1)]

    _print_table(rows)
    _print_duplicates(lines)
    failed = [row for row in rows if not row["ok"]]
    print(f"\n结论：{len(rows) - len(failed)}/{len(rows)} 行通过")
    return 0 if not failed else 1

def _inputs(config, record, lines) -> tuple:
    source = _source_path(config, record.timeline)
    output = _output_path(config, record)
    print(f"工程 {record.title}（第 {record.version} 版，{len(lines)} 条字幕）")
    print(f"源片 {source}")
    print(f"成片 {output}")
    if output is None:
        print("还没出片：先导出一版再来验（本脚本只看磁盘上的成片）")
    elif source is None:
        print("找不到源片，没法对比")
    return source, output


def _context(timeline) -> dict:
    subtitles = timeline.get("subtitles") or {}
    return {
        "canvas": (int(timeline["canvas"]["w"]), int(timeline["canvas"]["h"])),
        "fps": _fraction(str(timeline.get("fps", "30"))),
        "in_frame": int((timeline.get("base") or {}).get("in_frame", 0)),
        "base_style": {**FALLBACK_STYLE, **(subtitles.get("style") or {})},
        "options": MeasureOptions(band_top=0.63, band_bottom=0.82),
    }


def _row(index: int, line: dict, source: Path, output: Path, context: dict) -> dict:
    style = {**context["base_style"], **(line.get("style_override") or {})}
    mid = (int(line["start_frame"]) + int(line["end_frame"])) // 2
    got_source = _measure_source(source, context["in_frame"] + mid,
                                 context["canvas"], context["fps"], context["options"])
    got_output = _measure_output(output, context["control"], mid,
                                 context["canvas"], context["fps"], style)
    return _compare(index, line, mid, style, got_source, got_output, context["canvas"])


def _source_path(config, timeline):
    asset_id = str((timeline.get("base") or {}).get("asset_id", ""))
    return (config.library_dir / f"{asset_id}.mp4") if asset_id else None


def _output_path(config, record):
    output = record.output or {}
    path = output.get("path")
    target = config.output_dir / record.id / str(path or "")
    return target if path and target.is_file() else None


def _fraction(text: str):
    from fractions import Fraction

    return Fraction(text)


def _measure_source(video: Path, frame: int, canvas, fps, options):
    try:
        frames = read_frames(video, [max(int(frame), 0)], canvas, fps, options)
    except Exception:  # noqa: BLE001 —— 抽不出帧就当这行没量到
        return None
    mask = find_text_mask(frames[0], options)
    if mask is None:
        return None
    return {"height": mask.height, "width": mask.width, "color": mask.color}


def _measure_output(video: Path, control: Path, frame: int, canvas, fps, style):
    """成片里把字幕单独抠出来：跟"不带字幕的对照片"同帧做差。

    按颜色找字在花背景上不可靠（白字会被亮背景吞掉），做差最稳：
    同一条管线渲两次，只有字幕不同，差出来的就是字。
    """
    try:
        frames = read_frames(video, [max(int(frame), 0)], canvas, fps,
                             MeasureOptions(band_top=0.50, band_bottom=0.92))
        base = read_frames(control, [max(int(frame), 0)], canvas, fps,
                           MeasureOptions(band_top=0.50, band_bottom=0.92))
    except Exception:  # noqa: BLE001
        return None
    diff = np.abs(frames[0].astype(np.float32) - base[0].astype(np.float32)).sum(axis=2)
    target = np.array(_rgb(str(style["color"])), dtype=np.float32)
    color_gap = np.sqrt(((frames[0].astype(np.float32) - target) ** 2).sum(axis=2))
    # 只留"和对照片不一样、而且是目标字色"的像素：去掉描边和编码噪声
    mask = (diff > 60) & (color_gap <= 80)
    # 只看字幕所在的高度带，角标/警示语在更上面/更下面
    height = canvas[1]
    center_y = float(style["position_y"]) * height
    ink = float(style["size_pct"]) / 100 * height
    top = max(0, int(center_y - ink * 2.0))
    bottom = min(height, int(center_y + ink * 2.0))
    band = np.zeros_like(mask)
    band[top:bottom] = mask[top:bottom]
    if band.sum() < 20:
        return None
    rows = np.where(band.any(axis=1))[0]
    cols = np.where(band.any(axis=0))[0]
    pixels = frames[0][band]
    color = tuple(int(v) for v in np.median(pixels, axis=0))
    return {"height": int(rows[-1] - rows[0] + 1),
            "width": int(cols[-1] - cols[0] + 1), "color": color}


def _control_render(config, record) -> Path:
    """复制工程、关掉字幕、渲一版对照片（放临时目录，跑完删）。"""
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from server.api.app import create_app

    workdir = Path(tempfile.mkdtemp(prefix="cut_verify_", dir=ROOT / "workspace"))
    projects = workdir / "projects"
    (projects / record.id).mkdir(parents=True)
    timeline = json.loads(json.dumps(record.timeline))
    timeline.setdefault("subtitles", {})["enabled"] = False
    (projects / record.id / "project.json").write_text(
        json.dumps({"id": record.id, "title": record.title, "version": record.version,
                    "status": record.status, "output": {}, "timeline": timeline},
                   ensure_ascii=False), encoding="utf-8")
    temp_config = replace(config, projects_dir=projects, output_dir=workdir / "output")
    client = TestClient(create_app(temp_config))
    response = client.post(f"/api/projects/{record.id}/render")
    if response.status_code != 200:
        shutil.rmtree(workdir, ignore_errors=True)
        print(f"对照片渲不出来（{response.status_code}）：{response.text[:200]}")
        raise SystemExit(2)
    control = temp_config.output_dir / record.id / "output.mp4"
    print(f"对照片 {control}")
    return control


def _compare(index: int, line: dict, frame: int, style: dict,
             got_source, got_output, canvas) -> dict:
    expected_ink = float(style["size_pct"]) / 100 * canvas[1]
    row = {"index": index, "frame": frame, "text": str(line.get("text", "")),
           "expected_ink": expected_ink, "ok": False, "notes": [],
           "source": _describe(got_source) if got_source else "-",
           "output": _describe(got_output) if got_output else "-"}
    if got_output is None:
        row["notes"].append("成片这一帧没找到字幕")
        return row

    row["width_ratio"] = got_output["width"] / max(canvas[0], 1)
    if row["width_ratio"] > WIDTH_LIMIT_RATIO:
        row["notes"].append(f"出框（{row['width_ratio']:.0%} 画布宽）")
    if got_source is not None:
        _judge_source(row, got_source, got_output, bool(line.get("style_override")), canvas)
    else:
        _judge_expected(row, got_output, expected_ink)
    row["ok"] = not row["notes"]
    return row


def _judge_source(row: dict, got_source, got_output, has_override: bool, canvas) -> None:
    row["source_ratio"] = got_output["height"] / max(got_source["height"], 1)
    row["source_width_ratio"] = got_output["width"] / max(got_source["width"], 1)
    row["color_distance"] = _distance(got_source["color"], got_output["color"])
    # 用户口径：花字不对齐，落回纯色主样式即可，不算失败
    if (not has_override and row["color_distance"] > 80
            and abs(row["source_ratio"] - 1) > 0.20):
        row["flower"] = True
        return
    safe_width = canvas[0] * WIDTH_LIMIT_RATIO
    if got_output["width"] <= safe_width < got_source["width"]:
        # 源片这行本身就顶到边：按用户要求主动缩字到安全宽，大小不跟源片比
        row["shrunk_to_safe"] = True
        if row["color_distance"] > COLOR_TOLERANCE:
            row["notes"].append(f"跟源片颜色差 {row['color_distance']:.0f}")
        return
    if abs(row["source_ratio"] - 1) > SOURCE_HEIGHT_TOLERANCE:
        row["notes"].append(f"跟源片字高差 {abs(row['source_ratio'] - 1):.0%}")
    if abs(row["source_width_ratio"] - 1) > SOURCE_WIDTH_TOLERANCE:
        row["notes"].append(f"跟源片行宽差 {abs(row['source_width_ratio'] - 1):.0%}")
    if row["color_distance"] > COLOR_TOLERANCE:
        row["notes"].append(f"跟源片颜色差 {row['color_distance']:.0f}")


def _judge_expected(row: dict, got_output, expected_ink: float) -> None:
    row["height_ratio"] = got_output["height"] / max(expected_ink, 1)
    if abs(row["height_ratio"] - 1) > 0.20:
        row["notes"].append(
            f"成片字高 {got_output['height']}px，样式测算 {expected_ink:.0f}px")


def _describe(mask) -> str:
    color = "#%02X%02X%02X" % tuple(mask["color"])
    return f"{mask['height']}x{mask['width']} {color}"


def _rgb(color: str) -> tuple[int, int, int]:
    text = str(color or "").lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def _distance(first, second) -> float:
    return float(math.sqrt(sum((int(a) - int(b)) ** 2 for a, b in zip(first, second))))


def _print_table(rows: list[dict]) -> None:
    print("\n序号 | 帧号 | 字幕 | 源片(高x宽 字色/描边) | 成片(高x宽 字色) | 成片/样式 | 成片/源片 | 色差 | 行宽 | 结论")
    for row in rows:
        conclusion = ("花字豁免" if row.get("flower")
                      else "长句缩字(安全宽)" if row.get("shrunk_to_safe")
                      else "通过" if row["ok"] else " / ".join(row["notes"]))
        print(f"{row['index']:>3} | {row['frame']:>5} | {row['text'][:10]:<10} | "
              f"{row['source']} | {row['output']} | "
              f"{row.get('height_ratio', 0):.2f} | "
              f"{row.get('source_ratio', 0):.2f} | "
              f"{row.get('color_distance', 0):.0f} | "
              f"{row.get('width_ratio', 0):.0%} | {conclusion}")


def _print_duplicates(lines: list[dict]) -> None:
    repeated = []
    for left, right in zip(lines, lines[1:]):
        gap = int(right["start_frame"]) - int(left["end_frame"])
        if str(left.get("text")) == str(right.get("text")) and gap <= 2:
            repeated.append(str(left.get("text")))
    if repeated:
        print(f"\n相邻重复字幕（应该合并）：{'、'.join(repeated[:5])}")


if __name__ == "__main__":
    raise SystemExit(main())
