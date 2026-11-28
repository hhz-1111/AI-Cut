"""手工验片：拿真片子出一段「换空镜 + 换字幕」的成片，给人看。

跟其它 demo 脚本一样，这个不是单元测试，是**给人眼验收**用的。
跑完会打印：空镜进出帧、字幕行、以及一条 ffmpeg 命令能自查的断言。

用的是复刻好的剪映字幕样式：思源黑体 Heavy（剪映"特黑体"）+ 金色
+ 黑描边 + 水平居中。样式数值全部实测标定过，见
`domain/subtitle/metrics.py`。

用法：
    .venv\\Scripts\\python.exe scripts\\demo_rework.py
"""

import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps"))

from server.domain.render.assets import MapAssetResolver  # noqa: E402
from server.domain.render.plan_from_timeline import plan_from_timeline  # noqa: E402
from server.domain.subtitle import load_template  # noqa: E402
from server.domain.timeline import Timeline  # noqa: E402
from server.infra.media import FFprobeMediaProbe  # noqa: E402
from server.infra.render import (  # noqa: E402
    LocalFontProvider,
    build_graph,
    render,
)

# ---------- 这个 demo 用的片子 ----------
BASE_NAME = "成片_真片子试跑.mp4"
BASE_ID = "ast_base_real"
FPS = Fraction(30, 1)

# 模式 A 的成片起点 = 第 630 帧（已定案）
START_FRAME = 630
# 源片只有 936 帧，所以成片 = 306 帧 / 10.2 秒
OUT_FRAMES = 306
CANVAS = {"w": 720, "h": 1280}

# 三段空镜，**各用一条不同素材**（半开区间）。
# 为什么不复用同一条：MATCHING.md 的约定是"同一条素材在一条片子里只用一次"，
# 而且复用会踩到 materials 按 asset_id 做键的覆盖问题（见对话里的 bug 记录）。
BROLLS = [
    # (空镜 id, 素材 id, 素材文件, 成片起点, 成片终点, 素材内起点帧)
    ("br_1", "ast_broll_lirudian", "利益点/c974e85285d8d4ac20e3364a913dd9e3.mp4",
     10, 40, 0),
    ("br_2", "ast_broll_practice", "对着手机练习/10月10日(3).mp4",
     70, 110, 20),
    ("br_3", "ast_broll_pain", "痛点/dca521c498b48a6c9aceb931b217d38b.mp4",
     160, 200, 30),
]

# 原片真实台词，从烧录字幕读出来的
SUBTITLES = [
    (15, 45, "练完之后啊"),
    (45, 75, "腹部变得"),
    (75, 90, "更加平坦紧致"),
    (90, 120, "赶快点击视频下方链接"),
    (120, 135, "把课程领取到手机上吧"),
]


def build_timeline() -> Timeline:
    return Timeline.from_dict({
        "project_id": "demo_rework",
        "fps": str(FPS),
        "duration_frames": OUT_FRAMES,
        "mode": "rework",
        "canvas": CANVAS,
        "base": {
            "asset_id": BASE_ID,
            "in_frame": START_FRAME,
            "out_frame": START_FRAME + OUT_FRAMES,
            "audio": {"loudnorm": {"i": -14.0, "tp": -1.5}},
        },
        "brolls": [
            {
                "id": broll_id,
                "start_frame": start,
                "end_frame": end,
                "status": "confirmed",
                "asset": {"asset_id": asset_id, "src_in_frame": src_in},
                "fit": {"mode": "cover_crop"},
            }
            for broll_id, asset_id, _path, start, end, src_in in BROLLS
        ],
        "subtitles": {
            "enabled": True,
            "lines": [
                {"id": f"sub_{index + 1}", "start_frame": start,
                 "end_frame": end, "text": text}
                for index, (start, end, text) in enumerate(SUBTITLES)
            ],
        },
        "audio_tracks": [],
    })


def make_paths() -> dict[str, str]:
    library = ROOT / "workspace" / "library"
    paths = {BASE_ID: str(ROOT / "workspace" / BASE_NAME)}
    for _broll_id, asset_id, rel_path, *_rest in BROLLS:
        paths[asset_id] = str(library / rel_path)
    return paths


def report_plan(plan_result) -> None:
    plan = plan_result.plan
    print("\n--- 施工单 ---")
    print(f"画布 {plan.canvas.width}x{plan.canvas.height}  帧率 {plan.fps}")
    print(f"源片 从第 {plan.base.start_frame} 帧起，共 {plan.base.frame_count} 帧")
    for broll in plan.sorted_brolls():
        material = plan.material_of(broll)
        print(f"空镜 {broll.id}: 成片 [{broll.start_frame}, {broll.end_frame})  "
              f"素材内起点第 {material.start_frame} 帧")
    if plan_result.warnings:
        print("提醒:", [w.message if hasattr(w, "message") else w
                       for w in plan_result.warnings])


def render_all() -> Path:
    output_dir = ROOT / "workspace" / "output" / "demo_rework"
    output_dir.mkdir(parents=True, exist_ok=True)
    workdir = output_dir / "work"

    resolver = MapAssetResolver(paths=make_paths(), verified=True)
    # 样式：config/style.json 有就用它（scripts/measure_style.py 量出来的），
    # 没有就用代码里那套实测默认值。
    style_file = ROOT / "config" / "style.json"
    template = load_template(style_file)
    print(f"字幕样式：{'读 config/style.json' if style_file.is_file() else '用默认值（没有 style.json）'}")
    print(f"  字号={template.font_size}  位置=({template.x:.0f},{template.y:.0f})  "
          f"颜色={template.primary_color}  描边={template.outline_width}")

    result = plan_from_timeline(
        build_timeline(), resolver, FFprobeMediaProbe(), workdir,
        announce=True,
        fonts=LocalFontProvider(ROOT / "assets" / "fonts"),
        style_template=template,
    )
    report_plan(result)

    base_id = BASE_ID
    graph = build_graph(result.plan, result.asset_paths[base_id], result.asset_paths)
    print("\n--- 滤镜图 ---")
    print(graph.readable())

    target = output_dir / "output.mp4"
    result = render(graph, target, total_frames=result.plan.base.frame_count,
                    fps=float(FPS), encoder="h264_nvenc")
    size_mb = target.stat().st_size / 1e6
    print(f"\n出片: {target}")
    print(f"耗时 {result.elapsed_sec:.2f} 秒，{size_mb:.1f} MB")
    return target


if __name__ == "__main__":
    render_all()
