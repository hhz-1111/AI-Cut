"""成片检查：空镜落点、字幕位置、流信息。

从 full_pipeline_demo.py 抽出来的。原来那些函数挤在一起，那个文件就超 300 行了。

为什么是"量像素"而不是"看一眼"：空镜落在第 100 帧还是第 101 帧，
在屏幕上根本看不出区别 —— 只有量像素才知道。

这里只暴露三个 check_* 函数，各返回一份问题清单（空列表 = 全对）。
怎么打印、失败要不要退出，由调用方决定。
"""

import subprocess
from pathlib import Path

from server.infra.media import find_ffmpeg, find_ffprobe

# 样片里空镜素材用的是纯红，字幕用的是纯品红 —— 源画面里都没有这两个颜色
MATERIAL_RED = (255, 0, 0)
SUBTITLE_MAGENTA = (255, 0, 255)

# 编码有损 + 有限/全范围换算，实测偏差 10 左右
_COLOR_TOLERANCE = 60


def check_broll(output: Path, canvas: tuple[int, int],
                start_frame: int, end_frame: int) -> list[str]:
    """空镜边界。区间是半开区间 [start, end)，所以 end 那一帧该是原画面。"""
    problems: list[str] = []
    checks = [
        (start_frame - 1, False, "空镜前一帧"),
        (start_frame, True, "空镜第一帧"),
        (end_frame - 1, True, "空镜最后一帧"),
        (end_frame, False, "空镜后一帧"),
    ]

    print("空镜落点：")
    for frame, should_be_broll, label in checks:
        pixel = _sample(output, frame)
        is_broll = _near(pixel, MATERIAL_RED)
        mark = "✓" if is_broll == should_be_broll else "✗"
        expect = "空镜" if should_be_broll else "原画面"
        actual = "空镜" if is_broll else "原画面"
        print(f"  {mark} 第 {frame:4d} 帧 {label:12s} 期望={expect} 实际={actual}")
        if is_broll != should_be_broll:
            problems.append(f"第 {frame} 帧空镜落点不对")

    return problems


def check_subtitle(output: Path, canvas: tuple[int, int],
                   position_frame: int, over_frame: int,
                   position_ratio: float) -> list[str]:
    """字幕位置，以及它是否盖在空镜之上。

    position_frame 要在非空镜区间里量（不然底色是空镜，不好判断）。
    over_frame 要在空镜区间里量 —— 这一条验的是滤镜顺序。
    """
    problems = _check_subtitle_position(output, canvas, position_frame, position_ratio)
    problems += _check_subtitle_over_broll(output, canvas, over_frame)
    return problems


def check_streams(output: Path, fps: float, expected_frames: int) -> list[str]:
    """帧数、时长、音轨。

    看视频流的时长，不看容器时长 —— 容器会被 AAC 尾部填充拖长 0.1 秒。
    """
    problems: list[str] = []
    rows = _stream_rows(output)
    video = [row for row in rows if "video" in row]
    audio = [row for row in rows if "audio" in row]

    print("\n流信息：")
    if len(video) != 1:
        problems.append(f"应该有 1 条视频流，实际 {len(video)} 条")
    if len(audio) != 1:
        problems.append(f"应该有 1 条音频流，实际 {len(audio)} 条")
    _print_stream_rows(rows)

    problems += _check_video_duration(video, fps, expected_frames)
    return problems


def _check_subtitle_position(output: Path, canvas: tuple[int, int],
                             frame: int, ratio: float) -> list[str]:
    _, height = canvas
    rows = _rows_with_color(output, canvas, frame, SUBTITLE_MAGENTA)

    print("\n字幕位置：")
    if not rows:
        print(f"  ✗ 第 {frame} 帧找不到字幕色")
        return ["字幕没烧上去"]

    center = (rows[0] + rows[-1]) / 2
    target = height * ratio
    error = abs(center - target)
    print(f"  字幕占的像素行 {rows[0]} ~ {rows[-1]}，中心第 {center:.0f} 行 "
          f"= 画面 {center / height * 100:.1f}%")
    print(f"  目标 {target:.0f} 行 = {ratio * 100:.0f}%，偏差 {error:.1f} px")

    if error > 36:
        return [f"字幕位置偏了 {error:.1f} px"]
    print("  ✓ 位置正确")
    return []


def _check_subtitle_over_broll(output: Path, canvas: tuple[int, int],
                               frame: int) -> list[str]:
    """空镜区间里字幕必须还看得见。

    滤镜顺序写反的话空镜会把字幕盖掉，而画面"看起来正常"，只有量像素才发现。
    """
    print("\n字幕是否盖在空镜之上：")
    print(f"  检查第 {frame} 帧（在空镜区间内）")

    rows = _rows_with_color(output, canvas, frame, SUBTITLE_MAGENTA)
    if not rows:
        print("  ✗ 空镜区间里找不到字幕 —— 字幕被空镜盖住了，滤镜顺序错了")
        return ["字幕被空镜覆盖"]

    print(f"  字幕仍在，占像素行 {rows[0]} ~ {rows[-1]}")
    print("  ✓ 字幕盖在空镜之上，顺序正确")
    return []


def _check_video_duration(video: list[str], fps: float,
                          expected_frames: int) -> list[str]:
    expected_sec = expected_frames / fps
    actual_sec = float(video[0].split(",")[1]) if video else 0.0

    if abs(actual_sec - expected_sec) > 0.001:
        return [f"视频时长 {actual_sec:.6f} 秒，应该是 {expected_sec:.6f} 秒"]

    print(f"  ✓ 视频帧数精确（{expected_frames} 帧）")
    return []


def _stream_rows(output: Path) -> list[str]:
    command = [str(find_ffprobe()), "-v", "error",
               "-show_entries", "stream=codec_type,duration,nb_frames",
               "-of", "csv=p=0", str(output)]
    text = subprocess.run(command, capture_output=True, check=True).stdout.decode()
    return text.strip().splitlines()


def _print_stream_rows(rows: list[str]) -> None:
    for row in rows:
        parts = row.split(",")
        duration = float(parts[1]) if len(parts) > 1 and parts[1] else 0.0
        frames = parts[2] if len(parts) > 2 else ""
        print(f"  {parts[0]}: {duration:.6f} 秒  帧数={frames}")


def _rows_with_color(output: Path, canvas: tuple[int, int], frame: int,
                     target: tuple[int, int, int]) -> list[int]:
    """这一帧里哪些行出现了目标颜色。字幕这种小字靠它找。"""
    width, height = canvas
    raw = raw_frame(output, frame)
    rows: list[int] = []

    for y in range(height):
        offset = y * width * 3
        row = raw[offset:offset + width * 3]
        hits = sum(1 for x in range(0, width, 4)
                   if _near(row[x * 3:x * 3 + 3], target))
        if hits > 8:
            rows.append(y)

    return rows


def _sample(output: Path, frame: int) -> tuple[int, int, int]:
    raw = raw_frame(output, frame)
    return (raw[0], raw[1], raw[2])


def raw_frame(output: Path, frame: int) -> bytes:
    """整帧原始像素。按帧号选，不按时间选（时间会漂）。配镜验收脚本也用它。"""
    command = [
        str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
        "-i", str(output),
        "-vf", f"select='eq(n\\,{frame})'",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-400:])
    return result.stdout


def _near(pixel, target: tuple[int, int, int],
          tolerance: int = _COLOR_TOLERANCE) -> bool:
    return all(abs(pixel[i] - target[i]) <= tolerance for i in range(3))
