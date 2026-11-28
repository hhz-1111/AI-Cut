"""切镜头：把每条样片按画面变化切成若干段。

跑法：.venv\\Scripts\\python.exe scripts\\detect_shots.py

为什么先切镜头：口播和空镜是两个镜头，**镜头之间的硬切是最干净的边界信号**。
先把边界找出来，"哪段是口播、哪段是空镜"就变成了对每一段做判断，
而不是在整条时间轴上找点 —— 后者难得多。

这一步只找边界，**不判断内容**。判断留给下一步（信号 + AI 复核）。

输出 workspace/shots.json：每条片子一串 {start_frame, end_frame, start_sec, end_sec}。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from scenedetect import ContentDetector, SceneManager, open_video  # noqa: E402

LIBRARY = ROOT / "workspace" / "library"
MANIFEST = ROOT / "workspace" / "samples.json"
OUT = ROOT / "workspace" / "shots.json"

# 阈值越低切得越碎。内容检测器按帧间差异打分，默认 27 对短视频偏敏感，
# 32 是我们这批素材试出来的：能切到真正的硬切，不会把主播晃一下也当切镜。
THRESHOLD = 32.0

# 比这个短的段并进前一段。半秒（15 帧）：一闪而过的画面多半是检测噪声，
# 而且 8 帧的门槛实测会切出 0-0、34-35 这种碎片。
MIN_SHOT_FRAMES = 15


def main() -> int:
    samples = json.loads(MANIFEST.read_text(encoding="utf-8"))["samples"]
    result = {item["id"]: _shots(Path(item["work_copy"]), item["fps"]) for item in samples}

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_summary(result)
    print(f"\n结果写到 {OUT.relative_to(ROOT)}")
    return 0


def _shots(video: Path, fps_text: str) -> list[dict]:
    fps = float(fps_text)
    manager = SceneManager()
    manager.add_detector(ContentDetector(threshold=THRESHOLD))
    manager.detect_scenes(open_video(str(video)))

    scenes = manager.get_scene_list()
    frames = [(start.frame_num, end.frame_num) for start, end in scenes]
    return [_shot(start, end, fps) for start, end in _merge_tiny(frames)]


def _merge_tiny(frames: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """把过短的段丢给前一段（延长前一段的结尾，保持接力关系不断）。

    注意别用"并进前一段再判断长度"的写法 —— 并过之后前一段变长了，
    后面的短段就再也触发不了合并，等于没合并（踩过一次）。
    """
    if not frames:
        return []

    merged = [list(frames[0])]
    for start, end in frames[1:]:
        if end - start < MIN_SHOT_FRAMES:
            merged[-1][1] = end          # 太短，算进上一段
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _shot(start: int, end: int, fps: float) -> dict:
    return {
        "start_frame": start,
        "end_frame": end,
        "start_sec": round(start / fps, 2),
        "end_sec": round(end / fps, 2),
        "frames": end - start,
    }


def _print_summary(result: dict) -> None:
    print(f"{'样片':5s} {'镜头数':>5s}  分段（秒）")
    for name, shots in result.items():
        spans = " ".join(f"{s['start_sec']:.0f}-{s['end_sec']:.0f}" for s in shots)
        print(f"{name:5s} {len(shots):5d}  {spans}")


if __name__ == "__main__":
    raise SystemExit(main())
