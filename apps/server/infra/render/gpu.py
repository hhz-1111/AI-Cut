"""GPU 特效能力探测：ffmpeg 有没有 libplacebo、能不能真的跑起 shader。

为什么单独探测：libplacebo 是**编译期特性**，不是所有 ffmpeg 都有；Vulkan 设备/驱动
又是运行期特性。只有两项都过，才允许出片/预览走 GPU，否则必须回退 CPU。
"""

import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..media import find_ffmpeg

_HOOK = """//!DESC probe
//!HOOK MAIN
//!BIND HOOKED
vec4 hook() { vec4 c = HOOKED_tex(HOOKED_pos); return vec4(1.0 - c.rgb, c.a); }
"""


@dataclass(frozen=True)
class GpuInfo:
    available: bool
    libplacebo: bool
    reason: str = ""

    def to_dict(self) -> dict:
        return {"available": self.available, "libplacebo": self.libplacebo,
                "reason": self.reason}


@lru_cache(maxsize=8)
def detect(ffmpeg: str) -> GpuInfo:
    """探测 ffmpeg 的 GPU 特效能力；结果按路径缓存，进程内只跑一次。"""
    if not ffmpeg or not Path(ffmpeg).is_file():
        return GpuInfo(False, False, "找不到 ffmpeg")
    filters = _output(ffmpeg, "-filters")
    if "libplacebo" not in filters:
        return GpuInfo(False, False, "ffmpeg 没编译 libplacebo")
    with tempfile.TemporaryDirectory(prefix="cut-gpu-") as folder:
        root = Path(folder)
        hook = root / "probe.hook"
        hook.write_text(_HOOK, encoding="ascii")
        target = root / "probe.png"
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0x202020:s=32x32:d=0.1:r=10",
            "-vf", "libplacebo=custom_shader_path=probe.hook",
            "-frames:v", "1", str(target),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    cwd=root, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return GpuInfo(False, True, f"libplacebo 跑不起来：{exc}")
        if result.returncode != 0 or not target.is_file() or target.stat().st_size < 50:
            tail = (result.stderr or "").strip().splitlines()[-2:]
            return GpuInfo(False, True,
                           f"libplacebo shader 失败：{' / '.join(tail)}")
    return GpuInfo(True, True)


def current() -> GpuInfo:
    """本机当前 ffmpeg 的能力。"""
    return detect(str(find_ffmpeg()))


def _output(ffmpeg: str, switch: str) -> str:
    try:
        result = subprocess.run([ffmpeg, "-hide_banner", switch],
                                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout or ""
