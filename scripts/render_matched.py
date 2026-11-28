"""拿一条配好的片子，**完整真出一次片**（给人工验收/看效果）。

跑法：
    .venv\\Scripts\\python.exe scripts\\render_matched.py v01           # 整条

和 make_matching_sheets 的区别：那个出的是**接触表**（每段抽 6 帧拼图，不烧字幕）；
这个出的是**能直接播放的成片**，而且完整走产品自己的链路（时间轴 → 施工单 →
滤镜图 → ffmpeg），字幕样式也由产品的标定模板决定（见 domain/subtitle/style_template.py）。

## 字幕只写在"被空镜盖住的那几段"里

旧字幕是**烧在原片画面里**的，空镜整段盖住它，字幕就跟着没了 —— 所以那几段必须
补上新字幕。反过来，**没被盖住的地方原片字幕还在**，我们不能再烧一遍，不然就是重影。
这是 AGENTS 第六节定过的"空镜完全替换、新字幕直接往上放"。

输出：workspace/output/match_<片子>/
    · render_<片子>.mp4           整条成片
    · render_<片子>_无字幕.mp4     同一条不烧字幕（对照用：证明字幕真是我们烧的）
"""

import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from demo_checks import raw_frame  # noqa: E402
from server.domain.render.plan_from_timeline import plan_from_timeline  # noqa: E402
from server.domain.timeline import Timeline  # noqa: E402
from server.domain.video.subtitle_plan import subtitle_lines as build_subtitle_lines  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import (  # noqa: E402
    FFprobeMediaProbe,
    LocalLibrary,
    find_ffmpeg,
    find_ffprobe,
)
from server.infra.render import build_graph, render  # noqa: E402
from server.infra.video.script_reader import load_scripts  # noqa: E402

WORKSPACE = ROOT / "workspace"
FPS = Fraction(30, 1)
TOLERANCE = 30


def loaded(name: str) -> dict:
    return json.loads((WORKSPACE / name).read_text(encoding="utf-8"))


def timeline_for(info: dict, matches: list[dict], lines: list[dict] | None = None) -> Timeline:
    """把配镜结果搭成时间轴：每一片一个空镜，首尾相接。

    字幕只给替换段（见模块开头）。样式不在这里定 —— 转换器会套产品标定的那份。
    """
    pieces = [piece for item in matches for piece in item["pieces"]]
    brolls = [{"id": f"br_{index + 1}", "start_frame": piece["start_frame"],
               "end_frame": piece["end_frame"], "status": "suggested",
               "asset": {"asset_id": piece["asset_id"],
                         "src_in_frame": int(piece.get("src_in_frame", 0))},
               "fit": {"mode": "cover_crop"}}
              for index, piece in enumerate(pieces)]

    return Timeline.from_dict({
        "schema_version": "2.0", "project_id": f"match_{info['id']}", "fps": "30",
        "duration_frames": int(info["frames"]),
        "canvas": {"w": int(info["width"]), "h": int(info["height"]), "bg": "#000000"},
        "base": {"asset_id": info["asset_id"], "in_frame": 0,
                 "out_frame": int(info["frames"])},
        "brolls": brolls,
        "subtitles": {"enabled": bool(lines), "lines": lines or []},
        "audio_tracks": [], "image_overlays": [],
    })


def subtitle_lines(script, matches: list[dict]) -> list[dict]:
    """只在被空镜盖住的那几段里写字幕（实现在 domain/video/subtitle_plan.py）。"""
    ranges = [(piece["start_frame"], piece["end_frame"])
              for item in matches for piece in item["pieces"]]
    return build_subtitle_lines(script, ranges)


def render_one(config, info: dict, matches: list[dict], library: LocalLibrary,
               target: Path, lines: list[dict] | None = None) -> Path:
    """走产品自己的链路出片。lines 传 None 就是不烧字幕（对照版本）。"""
    timeline = timeline_for(info, matches, lines)
    result = plan_from_timeline(timeline, library, FFprobeMediaProbe(),
                                target.parent, announce=False)
    graph = build_graph(result.plan, library.path_of(info["asset_id"]), result.asset_paths)
    render(graph, target, total_frames=result.plan.base.frame_count,
           fps=float(timeline.fps))
    return target


def probe_frames(path: Path) -> int:
    result = subprocess.run([str(find_ffprobe()), "-v", "error", "-select_streams", "v:0",
                             "-count_frames", "-show_entries", "stream=nb_read_frames",
                             "-of", "csv=p=0", str(path)],
                            capture_output=True, check=True)
    return int(result.stdout.decode().strip())


def has_audio(path: Path) -> bool:
    result = subprocess.run([str(find_ffprobe()), "-v", "error", "-select_streams", "a",
                             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
                            capture_output=True, check=True)
    return bool(result.stdout.decode().strip())


def mean_rgb(raw: bytes) -> tuple[int, int, int]:
    count = len(raw) // 3
    return tuple(round(sum(raw[channel::3]) / count) for channel in range(3))


def verify(output: Path, matches: list[dict], library: LocalLibrary,
           total_frames: int) -> list[str]:
    """自动能查的：帧数没变、有音轨、每片第一帧就是素材那一段。"""
    problems: list[str] = []

    frames = probe_frames(output)
    if frames != total_frames:
        problems.append(f"成片 {frames} 帧，应该是 {total_frames} 帧（覆盖式不该改时长）")
    if not has_audio(output):
        problems.append("成片没有音轨")

    for item in matches:
        for piece in item["pieces"]:
            start = int(piece.get("src_in_frame", 0))
            got = mean_rgb(raw_frame(output, piece["start_frame"]))
            material = Path(library.path_of(piece["asset_id"]))
            want = mean_rgb(raw_frame(material, start))
            if not all(abs(got[i] - want[i]) <= TOLERANCE for i in range(3)):
                problems.append(f"第 {piece['start_frame']} 帧 画面{got} ≠ 素材第 {start} 帧"
                                f"{want}（{piece['asset_id'][:8]}）")
    return problems


def subtitle_evidence(output: Path, plain: Path, lines: list[dict]) -> str:
    """字幕确实是我们烧的：拿**字幕区间内**的一帧跟"不烧字幕"那份比，看有没有变。

    ⚠️ 帧别随便挑：两条字幕之间是空的（第一版挑到 862 帧，正好在字幕之外，
    于是报"0 个像素不同、字幕可能没上"，其实是挑错了帧）。
    """
    frame = lines[0]["start_frame"] + 5
    left, right = raw_frame(output, frame), raw_frame(plain, frame)
    changed = sum(1 for a, b in zip(left, right) if abs(a - b) > 8)
    return (f"第 {frame} 帧（字幕区间内）跟不烧字幕那份比，有 {changed} 个像素不同"
            + ("  字幕确实烧上去了" if changed > 500 else "  差别很小，字幕可能没上"))


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    names = [item for item in argv if not item.startswith("-")]
    name = names[0] if names else "v01"
    info = next(item for item in loaded("samples.json")["samples"] if item["id"] == name)
    matches = loaded("matching_report.json")[name]
    library = LocalLibrary.scan(config.library_dir)
    folder = WORKSPACE / "output" / f"match_{name}"
    folder.mkdir(parents=True, exist_ok=True)

    script = load_scripts(WORKSPACE / "video_scripts.json")[info["asset_id"]]
    lines = subtitle_lines(script, matches)
    print(f"{name}：{len(matches)} 段 → {sum(len(m['pieces']) for m in matches)} 片 ｜ "
          f"替换段里补 {len(lines)} 条字幕 ｜ 渲染中 …", flush=True)

    with_subs = render_one(config, info, matches, library,
                           folder / f"render_{name}.mp4", lines)
    plain = render_one(config, info, matches, library,
                       folder / f"render_{name}_无字幕.mp4")
    print("  " + subtitle_evidence(with_subs, plain, lines))

    problems = verify(with_subs, matches, library, int(info["frames"]))

    print(f"\n{'自动检查全过（帧数没变、有音轨、每片第一帧都对上素材）' if not problems
          else '有问题：' + '；'.join(problems)}")
    print(f"成片：{with_subs}\n对照：{plain}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
