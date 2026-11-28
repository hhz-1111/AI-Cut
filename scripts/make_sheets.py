"""把样片按 1 秒抽一帧拼成接触表，用来人工标注"哪几段是空镜"。

跑法：.venv\\Scripts\\python.exe scripts\\make_sheets.py

为什么按 1 秒抽：口播和空镜的切换最短也有 1 秒以上，1 秒一帧足够看出边界在哪。
一张表放得下整条片子，看的时候一眼能看到头，比一帧一帧翻快得多。

输出 workspace/sheets/<样片>.jpg，每张左边有秒数刻度。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.media import find_ffmpeg  # noqa: E402

SHEETS = ROOT / "workspace" / "sheets"
LIBRARY = ROOT / "workspace" / "library"

# 一张表放 6 列 x 5 行 = 30 秒。片子 46~68 秒，所以每条出 2~3 张。
COLUMNS = 6
ROWS = 5
THUMB_WIDTH = 200


def main() -> int:
    SHEETS.mkdir(parents=True, exist_ok=True)
    videos = sorted(LIBRARY.glob("sample_v*.mp4"))

    if not videos:
        print("素材库里没有 sample_v*.mp4，先跑 scripts/collect_samples.py")
        return 1

    for video in videos:
        for index, start in enumerate(range(0, _seconds(video), COLUMNS * ROWS)):
            target = SHEETS / f"{video.stem}_第{index + 1}张_从{start}秒.jpg"
            _sheet(video, start, target)
            print(f"  {target.name}")
    print(f"\n接触表在 {SHEETS.relative_to(ROOT)}")
    return 0


def _seconds(video: Path) -> int:
    """片子多长（秒）。取整向上，保证最后一段也抽得到。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-i", str(video),
               "-f", "null", "-"]
    text = subprocess.run(command, capture_output=True).stderr.decode("utf-8", "replace")
    for line in text.splitlines():
        if "Duration:" in line:
            clock = line.split("Duration:")[1].split(",")[0].strip()
            hours, minutes, secs = clock.split(":")
            return int(float(hours) * 3600 + float(minutes) * 60 + float(secs)) + 1
    return 0


def _sheet(video: Path, start: int, target: Path) -> None:
    """从 start 秒起，每秒抽一帧，拼成一张表。

    没在格子上烧秒数 —— 这台机器的 ffmpeg 缺 fontconfig 配置，drawtext 用不了
    （ass 字幕没事，那是 libass 自带的字体解析）。格子按从左到右、从上到下数：
    第 n 格（从 0 数）= 第 start+n 秒。
    """
    span = COLUMNS * ROWS
    filters = f"fps=1,scale={THUMB_WIDTH}:-2,tile={COLUMNS}x{ROWS}"
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-ss", str(start), "-t", str(span), "-i", str(video),
               "-vf", filters, "-frames:v", "1", "-q:v", "3", str(target)]
    subprocess.run(command, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
