"""挑一个这台机器真能用的视频编码器。

为什么要有这个文件：出片默认走 `h264_nvenc`（有显卡快得多），但以前是写死的，
没显卡的机器要等到点了导出才失败，报的还是 FFmpeg 的英文。安装包发给别人用，
不能再赌"对方一定有 N 卡"——启动时试跑一帧，能用就用，不能用退 `libx264`。

探测尺寸用 256x256：nvenc 对帧尺寸有下限，128x128 会被拒绝初始化，
会把这台机器的显卡误判成"没有 nvenc"（tests/conftest.py 里也踩过同一条）。
"""

import os
import subprocess
from functools import lru_cache

from ..media import BinaryNotFound, find_ffmpeg

ENV_ENCODER = "CUT_ENCODER"
NVENC = "h264_nvenc"
SOFTWARE = "libx264"
PROBE_SIZE = "256x256"
PROBE_TIMEOUT_SEC = 30


@lru_cache(maxsize=4)
def _works(ffmpeg: str, encoder: str) -> bool:
    """真跑一帧才算数：FFmpeg 列得出编码器名字，不等于这台机器跑得起来。"""
    command = [ffmpeg, "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", f"color=c=black:s={PROBE_SIZE}:d=0.2:r=30",
               "-frames:v", "1", "-c:v", encoder, "-f", "null", "-"]
    try:
        done = subprocess.run(command, capture_output=True, timeout=PROBE_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def choose_encoder(ffmpeg=None) -> str:
    """环境变量优先（运维/测试可强制），否则探测 nvenc，最后退软件编码。

    找不到 FFmpeg 时不在这里抛错：启动还能进界面，等真出片时由渲染层给人话报错。
    """
    explicit = os.environ.get(ENV_ENCODER, "").strip()
    if explicit:
        return explicit

    try:
        path = str(ffmpeg or find_ffmpeg())
    except BinaryNotFound:
        return SOFTWARE

    return NVENC if _works(path, NVENC) else SOFTWARE
