"""把样片复制进素材库，并写一份探测清单。

跑法：.venv\\Scripts\\python.exe scripts\\collect_samples.py

为什么先做这一步：后面所有的分析（信号计算、AI 打标、召回率）都得先知道
"每条片子多长、多少帧、有没有内嵌字幕可以抠"。参数不知道就动手，等于瞎猜。

清单写到 workspace/samples.json，别的脚本读它，不要各自硬编码路径。
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.media import ProbeOptions, find_ffprobe, probe  # noqa: E402

ATTACH = Path.home() / ".dsh" / "attachments" / "v1" / "files"
LIBRARY = ROOT / "workspace" / "library"
MANIFEST = ROOT / "workspace" / "samples.json"

# 用户给的样片：sha256 前 8 位 → 我自己起的名字
HASHES = {
    "v01": "bed61fa9",
    "v02": "8cc1fa37",
    "v03": "4f6dd52a",
    "v04": "bad86780",
    "v05": "52c32d1b",
    "v06": "4867ee8e",
    "v07": "1731060c",
    "v08": "773a16e3",
    "v09": "c91ce99e",
}


def main() -> int:
    LIBRARY.mkdir(parents=True, exist_ok=True)
    found = _locate()
    if not found:
        print("一条样片都没找到，检查 attachments 目录")
        return 1

    samples = [_collect(name, path, _copy(name, path)) for name, path in sorted(found.items())]
    _write_manifest(samples)
    _print_table(samples)
    return 0


def _locate() -> dict[str, Path]:
    """按哈希前缀在实际目录里找，不硬编码完整路径（目录名带着长哈希）。"""
    found: dict[str, Path] = {}

    for name, prefix in HASHES.items():
        for folder in ATTACH.glob(f"*/{prefix}*"):
            video = next(iter(folder.glob("*.mp4")), None)
            if video:
                found[name] = video
                break
    return found


def _copy(name: str, source: Path) -> Path:
    """拷进素材库当工作副本 —— attachments 是只读的，别在那儿动手。"""
    target = LIBRARY / f"sample_{name}.mp4"
    if not target.is_file() or target.stat().st_size != source.stat().st_size:
        shutil.copy2(source, target)
    return target


def _collect(name: str, source: Path, work: Path) -> dict:
    # 实测帧率对 9 条片子太慢，这里先跳过；真要测在别处测
    info = probe(work, ProbeOptions(verify_frame_rate=False))
    return {
        "id": name,
        "asset_id": f"sample_{name}",
        "source": str(source),
        "work_copy": str(work),
        "width": info.video.width,
        "height": info.video.height,
        "fps": str(info.fps),
        "frames": info.frame_count,
        "duration_sec": round(info.duration_sec, 2),
        "video_codec": info.video.codec,
        "has_audio": info.has_audio,
        "frames_match_duration": info.frame_count_matches_duration,
        "subtitle_streams": _count_subtitle_streams(work),
        "warnings": list(info.warnings),
    }


def _count_subtitle_streams(path: Path) -> int:
    """内嵌字幕轨有几条。有的话就不用 ASR 了，直接抠出来当文案。"""
    command = [str(find_ffprobe()), "-v", "error", "-select_streams", "s",
               "-show_entries", "stream=index", "-of", "csv=p=0", str(path)]
    text = subprocess.run(command, capture_output=True, check=True).stdout.decode()
    return len([line for line in text.splitlines() if line.strip()])


def _write_manifest(samples: list[dict]) -> None:
    MANIFEST.write_text(
        json.dumps({"samples": samples}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"清单写到 {MANIFEST.relative_to(ROOT)}")


def _print_table(samples: list[dict]) -> None:
    print()
    print(f"{'样片':5s} {'分辨率':11s} {'帧率':6s} {'帧数':>6s} {'时长':>7s} {'音轨':4s} "
          f"{'字幕轨':6s} {'编码':6s} 提醒")
    for item in samples:
        print(f"{item['id']:5s} {item['width']}x{item['height']:<6d} {item['fps']:6s} "
              f"{item['frames']:6d} {item['duration_sec']:6.1f}s "
              f"{'有' if item['has_audio'] else '无':4s} "
              f"{item['subtitle_streams']:6d} {item['video_codec']:6s} "
              f"{'；'.join(item['warnings']) or '无'}")


if __name__ == "__main__":
    raise SystemExit(main())
