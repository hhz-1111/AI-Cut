"""实测 ASS 的颜色字节序。

不靠文档，直接烧一个已知颜色上去，看渲染结果的 RGB 是什么。

ASS 的颜色写法是 &HAABBGGRR（A=透明度，R/G/B 反着写）。
这个实验就是为了证实/推翻这一点。
"""

import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps"))

from server.infra.media import find_ffmpeg  # noqa: E402

WORK = ROOT / ".scratch" / "ass"

ASS_TEMPLATE = """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 240
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: T,DejaVu Sans,200,{color},&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
Dialogue: 0,0:00:00.00,0:00:01.00,T,,0,0,0,,██████
"""

CASES = [
    ("红 &H000000FF", "&H000000FF", (255, 0, 0)),
    ("绿 &H0000FF00", "&H0000FF00", (0, 255, 0)),
    ("蓝 &H00FF0000", "&H00FF0000", (0, 0, 255)),
    ("黄 &H0000FFFF", "&H0000FFFF", (255, 255, 0)),
    ("白 &H00FFFFFF", "&H00FFFFFF", (255, 255, 255)),
]


def dominant_color(ass_file: Path) -> tuple[int, int, int]:
    """统计整帧出现最多的颜色。比取单个像素可靠。

    路径处理有个坑：滤镜参数里的 "D:" 冒号会被当参数分隔符，转义写法在这个 shell 下不稳。
    可靠做法是切到 ASS 所在目录，只传纯文件名。
    已实测：转义冒号失败、单引号保护失败、纯文件名成功。
    """
    command = [
        str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=0x303030:s=320x240:d=1:r=10",
        "-vf", f"ass={ass_file.name}",
        "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "out.raw",
    ]
    result = subprocess.run(command, capture_output=True, cwd=ass_file.parent)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-600:])

    raw = (ass_file.parent / "out.raw").read_bytes()
    pixels = Counter(zip(raw[0::3], raw[1::3], raw[2::3]))
    return pixels.most_common(1)[0][0]


# yuv420p 色度二次采样会让纯色偏 1~3，用容差判定
TOLERANCE = 4


def close_enough(actual: tuple[int, int, int], expected: tuple[int, int, int]) -> bool:
    return all(abs(a - e) <= TOLERANCE for a, e in zip(actual, expected))


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    print("=" * 72)
    print("验什么：ASS 里写 &HAABBGGRR，烧出来到底是不是那个颜色")
    print("背景是深灰 (48,48,48)，字幕占大半画面，所以主色就是字幕色")
    print(f"判定容差 ±{TOLERANCE}（yuv420p 色度二次采样的正常损失）")
    print("=" * 72)

    failures = 0
    for label, code, expected in CASES:
        ass_file = WORK / f"{code.strip('&H')}.ass"
        ass_file.write_text(ASS_TEMPLATE.format(color=code), encoding="utf-8")

        actual = dominant_color(ass_file)
        ok = close_enough(actual, expected)
        mark = "✓" if ok else "✗"
        print(f"  {mark} {label:16s} → 实际主色 RGB={actual}   期望={expected}")
        if not ok:
            failures += 1

    print()
    if failures:
        print(f"❌ 有 {failures} 个不符合。字节序假设错了")
        return 1
    print("✅ 全部符合：ASS 颜色确认是 &HAABBGGRR（先 B 后 G 再 R）")
    print("   证据：&H00FF0000 烧出来是蓝色。如果按 RGB 解释，它应该是绿色")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
