"""把每条样片的每个镜头跑一遍信号，输出成表。

跑法：.venv\\Scripts\\python.exe scripts\\run_signals.py

输出 workspace/signals.json，并在屏幕上打一张表：
每一行是一个镜头，带三路信号的值。
**先看规律，别急着定阈值** —— 阈值要从数据里长出来，不能拍脑袋。

跑完全部 9 条约 2~3 分钟（OpenCV 的人脸检测是这儿最慢的一步）。
"""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from vision_signals import analyze_shot  # noqa: E402

SHOTS = ROOT / "workspace" / "shots.json"
MANIFEST = ROOT / "workspace" / "samples.json"
OUT = ROOT / "workspace" / "signals.json"


def main() -> int:
    samples = {item["id"]: item for item in _load(MANIFEST)["samples"]}
    shots = _load(SHOTS)
    only = sys.argv[1] if len(sys.argv) > 1 else None

    result = {}
    started = time.monotonic()

    for name, segments in shots.items():
        if only and name != only:
            continue
        sample = samples[name]
        result[name] = _analyze_all(Path(sample["work_copy"]), segments, float(sample["fps"]))
        print(f"  {name} 完成（{len(segments)} 段，累计 {time.monotonic() - started:.0f} 秒）")

    _save(result)
    if only:
        _print_detail(only, result[only])
    else:
        print(f"\n全部跑完，用时 {time.monotonic() - started:.0f} 秒 → {OUT.relative_to(ROOT)}")
    return 0


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _analyze_all(video: Path, segments: list[dict], fps: float) -> list[dict]:
    rows = []
    for index, shot in enumerate(segments):
        signals = analyze_shot(video, shot["start_frame"], shot["end_frame"], fps)
        rows.append({**shot, "index": index, **signals})
    return rows


def _save(result: dict) -> None:
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")


def _print_detail(name: str, rows: list[dict]) -> None:
    print(f"\n{name} 每个镜头的信号：")
    print(f"{'段':>3s} {'秒':>9s} {'帧数':>5s} {'有脸比例':>8s} {'脸占比':>7s} "
          f"{'嘴动':>7s} {'背景动':>7s}")
    for row in rows:
        span = f"{row['start_sec']:.1f}-{row['end_sec']:.1f}"
        print(f"{row['index']:3d} {span:>9s} {row['frames']:5d} "
              f"{row['face_ratio']:8.2f} {row['face_area']:7.3f} "
              f"{row['mouth_motion']:7.2f} {row['background_motion']:7.2f}")


if __name__ == "__main__":
    raise SystemExit(main())
