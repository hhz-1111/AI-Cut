"""现场造测试素材，不依赖任何外部视频文件。

原来的验证脚本硬编码了一条样例片的绝对路径（在 .dsh 缓存里，随时可能被清掉）。
黄金用例要能长期跑，素材就得自己造 —— 造一段 5 秒的片子只要 0.1 秒。

编码器由 conftest 的 encoder 夹具给，不在这里写死 —— 没 GPU 的机器要能退到软件编码。
"""

import subprocess
from pathlib import Path

from server.infra.media import find_ffmpeg

FPS = 30

# 测试用纯色。yuv420p 有损，所以判定要给容差，见 pixel.TOLERANCE
BASE_COLOR = "FFCC00"      # 源画面：黄
MATERIAL_COLOR = "00CCFF"  # 空镜素材：青（和源画面绝不像，量错了一眼看得出）
SUB_COLOR = "#FF00FF"      # 字幕：品红，源画面和素材里都没有
MATERIAL_COLOR_2 = "FF8800"  # 空镜素材的后半段：橙（跟前半段的青差得远）


def make_solid(target: Path, color: str, frames: int, encoder,
               size: tuple[int, int] = (360, 640), tone_hz: int = 0) -> Path:
    """造一段纯色视频。tone_hz=0 就是无声，给了频率就带一条正弦音轨。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = size
    length = frames / FPS

    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi",
               "-i", f"color=c=0x{color}:s={width}x{height}:d={length}:r={FPS}"]
    if tone_hz > 0:
        command += ["-f", "lavfi",
                    "-i", f"sine=frequency={tone_hz}:duration={length}:sample_rate=44100"]

    command += encoder.args
    # 关键帧每 15 帧一个，取单帧时解码不用从片头一路解到底
    command += ["-g", "15"]

    if tone_hz > 0:
        command += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-shortest"]

    subprocess.run(command + [str(target)], capture_output=True, check=True)
    return target


def make_base(target: Path, frames: int, encoder, tone_hz: int = 440) -> Path:
    """口播源片。默认带音轨；tone_hz=0 就是无声源片。"""
    return make_solid(target, BASE_COLOR, frames, encoder, tone_hz=tone_hz)


def make_material(target: Path, frames: int, encoder) -> Path:
    """空镜素材。没有音轨 —— 空镜本来就只换画面。"""
    return make_solid(target, MATERIAL_COLOR, frames, encoder)


def make_two_tone(target: Path, frames_each: int, encoder,
                  size: tuple[int, int] = (360, 640)) -> Path:
    """一段两个颜色的空镜素材：前半 MATERIAL_COLOR，后半 MATERIAL_COLOR_2。

    专门用来验"素材到底有没有在播放"。成片要是把素材定格在最后一帧，
    整段空镜都会是后半段的颜色，一量就露。
    纯色素材验不出这个 —— 它每帧长得一样，"定格"和"播放"在屏幕上是同一个画面，
    这个 bug 就是这么躲过黄金用例的。
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = size
    length = frames_each / FPS

    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error", "-y"]
    for color in (MATERIAL_COLOR, MATERIAL_COLOR_2):
        command += ["-f", "lavfi",
                    "-i", f"color=c=0x{color}:s={width}x{height}:d={length}:r={FPS}"]
    command += ["-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0"]
    command += encoder.args
    # 关键帧每 15 帧一个，取单帧时解码不用从片头一路解到底
    command += ["-g", "15", str(target)]

    subprocess.run(command, capture_output=True, check=True)
    return target


def make_bgm(target: Path, frames: int, encoder) -> Path:
    """BGM。音调故意跟人声差远一点，混进去才量得出来。"""
    return make_solid(target, "000000", frames, encoder, tone_hz=880)
