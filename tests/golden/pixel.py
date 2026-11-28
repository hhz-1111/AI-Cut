"""量成片：读数靠量，不靠看。

渲染对不对，眼睛看不出来 —— "空镜好像出现了" 和 "空镜精确落在第 100 帧"
在屏幕上是同一个画面。所以这里只做两件事：取某一帧的实际像素、量平均响度。
"""

import re
import subprocess
from collections import Counter
from pathlib import Path

from server.infra.media import find_ffmpeg

TOLERANCE = 28  # 允许的编码损失。yuv420p 有损 + 有限/全范围换算，实测最大偏 10 左右


def read_frame(path: Path, frame_index: int, size: tuple[int, int]) -> bytes:
    """取成片的第 frame_index 帧，原始 rgb24 像素。

    越界时 ffmpeg 输出 0 字节，不报错 —— 帧数不够的 bug 正好靠这个抓。
    """
    width, height = size
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-i", str(path),
               "-vf", f"select=eq(n\\,{frame_index})",
               "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]

    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-300:])
    return result.stdout


def parse_color(color: str) -> tuple[int, int, int]:
    """把形如 00CCFF / #FF00FF 的颜色写成 (r, g, b)。"""
    text = color.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def color_near(pixel: tuple[int, int, int], target: tuple[int, int, int]) -> bool:
    return all(abs(pixel[i] - target[i]) <= TOLERANCE for i in range(3))


def row_has_color(raw: bytes, size: tuple[int, int], y: int,
                  target: tuple[int, int, int]) -> bool:
    """这一行里有没有出现目标颜色。字幕这种小字靠它找。"""
    width, _ = size
    start = y * width * 3
    row = raw[start:start + width * 3]
    hits = sum(1 for x in range(0, width, 2) if color_near(_pixel(row, x), target))
    return hits > 4


def frame_mode(raw: bytes, size: tuple[int, int]) -> tuple[int, int, int]:
    """整帧的中心众数颜色。画面是纯色时，众数就是"这段画面是什么"。"""
    return _window(raw, size)


def frame_shows(output: Path, frame_index: int, size: tuple[int, int], color: str) -> bool:
    """成片第 frame_index 帧的主色调，是不是给定的颜色。"""
    return color_near(frame_mode(read_frame(output, frame_index, size), size),
                      parse_color(color))


def subtitle_rows(output: Path, frame_index: int, size: tuple[int, int],
                  color: str) -> list[int]:
    """这一帧里哪些行有字幕色。空列表就说明字幕没烧上去。"""
    raw = read_frame(output, frame_index, size)
    target = parse_color(color)
    return [y for y in range(size[1]) if row_has_color(raw, size, y, target)]


def subtitle_pixel(output: Path, frame_index: int, size: tuple[int, int],
                   color: str) -> tuple[int, int, int]:
    """字幕笔画上最"瓷实"的那个像素。

    量颜色不能取众数 —— 字幕在画面里占的比例小，众数永远是底色。
    抗锯齿边缘的像素是底色和字色的混合，所以取通道和最大的那个。
    """
    target = parse_color(color)
    raw = read_frame(output, frame_index, size)
    best = (0, 0, 0)

    for offset in range(0, len(raw) - 2, 3):
        pixel = (raw[offset], raw[offset + 1], raw[offset + 2])
        if color_near(pixel, target) and sum(pixel) > sum(best):
            best = pixel

    assert best != (0, 0, 0), "整帧都找不到字幕，字幕根本没烧上去"
    return best


def mean_volume_db(path: Path) -> float:
    """整条音轨的平均响度。用来验"BGM 到底混进去没有"。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-i", str(path),
               "-vn", "-af", "volumedetect", "-f", "null", "-"]
    text = subprocess.run(command, capture_output=True).stderr.decode("utf-8", errors="replace")

    match = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", text)
    if not match:
        raise RuntimeError(f"量不到响度，ffmpeg 说：{text[-300:]}")
    return float(match.group(1))


def _pixel(raw_line: bytes, x: int) -> tuple[int, int, int]:
    start = x * 3
    return (raw_line[start], raw_line[start + 1], raw_line[start + 2])


def _window(raw: bytes, size: tuple[int, int]) -> tuple[int, int, int]:
    """画面正中间那 80% 区域里的众数颜色。

    避开边缘 —— 缩放/补边会在边上留下杂色，只取中心更像"这段画面到底是什么"。
    """
    width, height = size
    counts: Counter = Counter()
    for y in range(height // 10, height * 9 // 10, 4):
        start = y * width * 3
        row = raw[start:start + width * 3]
        for x in range(width // 10, width * 9 // 10, 4):
            counts[_pixel(row, x)] += 1
    if not counts:
        return (0, 0, 0)
    return counts.most_common(1)[0][0]
