"""测试的公共夹具。

最重要的一条：**渲染用例的编码器要自动选，不能写死 h264_nvenc。**
本地有 GPU 就用它（快），云端没 GPU 就退到 libx264（慢但能跑）。
写死的话，云端机器上这些用例会直接失败 —— 而云端恰恰是最需要看门人的地方。
"""

import os
import subprocess
from pathlib import Path

import pytest

from server.infra.media import find_ffmpeg

NVENC = "h264_nvenc"
SOFTWARE = "libx264"


class Encoder:
    """一个能用的编码器。参数和名字一起给 —— nvenc 的 preset 和 x264 完全不是一回事。"""

    def __init__(self, name: str) -> None:
        self.name = name

    @property
    def args(self) -> list[str]:
        if self.name == NVENC:
            return ["-c:v", self.name, "-preset", "p4", "-rc", "cbr", "-b:v", "8M",
                    "-pix_fmt", "yuv420p"]
        return ["-c:v", self.name, "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p"]


def _forced_encoder() -> str:
    """测试机器 GPU 被别的进程占住时，可以用 CUT_TEST_ENCODER=libx264 强制软编。"""
    forced = str(os.environ.get("CUT_TEST_ENCODER") or "").strip()
    return forced if forced in (NVENC, SOFTWARE) else ""


def _encoder_works(name: str) -> bool:
    """造一帧出来试试。ffmpeg 列得出编码器不等于这台机器跑得起来。

    **256x256 不是随便写的**：nvenc 对帧尺寸有下限，实测 128x128 会直接
    拒绝初始化（Frame Dimension less than the minimum supported value），
    而 192x192 可以。探测尺寸太小的话，有显卡的机器也会被误判成"没有 nvenc"，
    然后一直退到软件编码 —— 慢，而且产品要用的那条路根本没被测到。
    """
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2:r=30",
               "-frames:v", "1", "-c:v", name, "-f", "null", "-"]
    try:
        return subprocess.run(command, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.fixture(scope="session")
def encoder() -> Encoder:
    forced = _forced_encoder()
    if forced:
        return Encoder(forced)
    return Encoder(NVENC if _encoder_works(NVENC) else SOFTWARE)


@pytest.fixture(scope="session")
def clip_factory(tmp_path_factory, encoder):
    """造 1~2 秒的纯色测试片段。造不出来（没 ffmpeg）就让用例跳过。

    素材库接口的用例需要真视频文件（要 ffprobe 出宽高帧数），
    所以跟渲染用例共用同一套造片工具，别在测试里塞假字节。
    """
    from golden.clip_factory import make_solid

    root = tmp_path_factory.mktemp("clips")

    def factory(name: str, color: str = "FFCC00", frames: int = 30,
                size: tuple[int, int] = (240, 320)) -> Path:
        try:
            return make_solid(root / name, color, frames, encoder, size=size)
        except (OSError, subprocess.CalledProcessError) as exc:
            pytest.skip(f"造不出测试视频，跳过：{exc}")

    return factory


def pytest_runtest_setup(item) -> None:
    """要用渲染的用例，先确认 ffmpeg 在。不在就跳过并说清楚原因。"""
    if item.get_closest_marker("render") is None:
        return
    try:
        find_ffmpeg()
    except Exception as exc:  # noqa: BLE001 —— 找不到工具链只是跳过，不该让整个测试失败
        pytest.skip(f"没找到 FFmpeg 工具链，渲染用例跳过：{exc}")

