"""把配镜结果真渲出来，并出接触表供人工复核。

跑法：
    .venv\\Scripts\\python.exe scripts\\make_matching_sheets.py          # 全部
    .venv\\Scripts\\python.exe scripts\\make_matching_sheets.py v01      # 单条

三件事：
  1. 按配镜结果搭时间轴，走产品自己的转换器和渲染器**真出片**
  2. 逐片验像素：成片里这一片的第一帧，必须就是那段素材的第一帧
     （不是定格、不是别的素材、也没被别片盖掉）
  3. 出接触表：每段一行 6 帧，从**成片**里抽 —— 看到的就是成片实际长什么样

输出：
    workspace/output/match_<片子>/output.mp4
    workspace/sheets_match/<片子>_段N.jpg   一段一行
    workspace/sheets_match/<片子>_表.jpg     整条片子的各段摞成一张

表里没烧字（这台机器的 ffmpeg 缺 fontconfig，drawtext 用不了，见 make_sheets.py）。
每行从左到右就是这一段的时间先后。
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from demo_checks import raw_frame  # noqa: E402
from render_matched import timeline_for  # noqa: E402  搭时间轴那段只有一份，别抄
from server.domain.render.plan_from_timeline import plan_from_timeline  # noqa: E402
from server.infra.config import AppConfig  # noqa: E402
from server.infra.media import FFprobeMediaProbe, LocalLibrary, find_ffmpeg  # noqa: E402
from server.infra.render import build_graph, render  # noqa: E402

WORKSPACE = ROOT / "workspace"
SHEETS = WORKSPACE / "sheets_match"
STRIP_FRAMES = 6
STRIP_WIDTH = 200
TOLERANCE = 30


def loaded(name: str) -> dict:
    return json.loads((WORKSPACE / name).read_text(encoding="utf-8"))


def render_one(config, info: dict, matches: list[dict], library: LocalLibrary,
               target: Path) -> Path:
    """走产品自己的链路出片：时间轴 → 施工单 → 滤镜图 → ffmpeg。"""
    timeline = timeline_for(info, matches)
    result = plan_from_timeline(timeline, library, FFprobeMediaProbe(),
                                target.parent, announce=False)
    graph = build_graph(result.plan, library.path_of(info["asset_id"]), result.asset_paths)
    render(graph, target, total_frames=result.plan.base.frame_count,
           fps=float(timeline.fps))
    return target


def strip_for(output: Path, start_frame: int, end_frame: int, target: Path) -> None:
    """这一段抽 6 帧拼成一行。按帧号裁，不按时间裁（时间会漂）。"""
    span_sec = (end_frame - start_frame) / 30
    filters = (f"trim=start_frame={start_frame}:end_frame={end_frame},"
               f"setpts=PTS-STARTPTS,fps={STRIP_FRAMES / span_sec},"
               f"scale={STRIP_WIDTH}:-2,tile={STRIP_FRAMES}x1")
    subprocess.run([str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(output), "-vf", filters, "-frames:v", "1",
                    "-q:v", "3", str(target)], check=True)


def stack(strips: list[Path], target: Path) -> None:
    """把几行摞成一张表。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y"]
    for strip in strips:
        command += ["-i", str(strip)]
    inputs = "".join(f"[{index}:v]" for index in range(len(strips)))
    command += ["-filter_complex", f"{inputs}vstack=inputs={len(strips)}",
                "-frames:v", "1", "-q:v", "3", str(target)]
    subprocess.run(command, check=True)


def mean_rgb(raw: bytes) -> tuple[int, int, int]:
    count = len(raw) // 3
    return tuple(round(sum(raw[channel::3]) / count) for channel in range(3))


def verify(output: Path, matches: list[dict], library: LocalLibrary) -> list[str]:
    """逐片验像素：空镜第一帧 == 素材那一段的第一帧。这是"画面真的换了"的硬证据。"""
    problems: list[str] = []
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


def run_one(config, name: str, info: dict, matches: list[dict],
            library: LocalLibrary) -> list[str]:
    target = WORKSPACE / "output" / f"match_{name}" / "output.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    output = render_one(config, info, matches, library, target)

    strips = []
    for index, item in enumerate(matches):
        strip = SHEETS / f"{name}_段{index + 1}.jpg"
        strip_for(output, item["start_frame"], item["end_frame"], strip)
        strips.append(strip)
    stack(strips, SHEETS / f"{name}_表.jpg")

    print(f"  {output.name} ｜ {len(matches)} 段 ｜ 接触表 {name}_表.jpg", flush=True)
    return verify(output, matches, library)


def main(argv: list[str]) -> int:
    config = AppConfig.load(ROOT)
    only = [item for item in argv if not item.startswith("-")]
    report = loaded("matching_report.json")
    samples = {item["id"]: item for item in loaded("samples.json")["samples"]}
    library = LocalLibrary.scan(config.library_dir)
    SHEETS.mkdir(parents=True, exist_ok=True)

    problems: list[str] = []
    for name, matches in report.items():
        if only and name not in only:
            continue
        print(f"{name}: 渲染 {len(matches)} 段 …", flush=True)
        problems += run_one(config, name, samples[name], matches, library)

    print("\n逐片验像素（空镜第一帧 vs 素材第一帧）："
          + ("全部对上" if not problems else "有问题"))
    for line in problems:
        print(f"  {line}")
    print(f"\n接触表在 {SHEETS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
