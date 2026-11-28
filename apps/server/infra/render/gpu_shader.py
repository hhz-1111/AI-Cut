"""在单张 PNG 上跑 libplacebo 自定义 shader。

GPU 特效的入口很窄：只接受不透明 RGB/灰度 PNG，返回 PNG；alpha 分离由
`gpu_rgba` 处理。shader 文件放临时目录，规避 Windows 盘符冒号被滤镜参数解析。
"""

import subprocess
import tempfile
from pathlib import Path

from ..media import find_ffmpeg


def run_png_shader(source, target, hook: str, ffmpeg: str | None = None,
                   timeout: int = 30, downscaler: str = "bilinear",
                   upscaler: str = "bilinear") -> bool:
    """对 source 跑一次 hook，写到 target；失败返回 False，不抛给预览。

    downscaler/upscaler 只影响 shader 里 WIDTH/HEIGHT 改尺寸的 pass；
    默认 bilinear，调参时可以用 box/lanczos 等对比。
    """
    source, target = Path(source), Path(target)
    if not source.is_file():
        return False
    with tempfile.TemporaryDirectory(prefix="cut-gpu-shader-") as folder:
        root = Path(folder)
        hook_path = root / "effect.hook"
        hook_path.write_text(hook, encoding="ascii")
        input_path = root / "input.png"
        if input_path.resolve() != source.resolve():
            input_path.write_bytes(source.read_bytes())
        command = [
            str(ffmpeg or find_ffmpeg()), "-hide_banner", "-loglevel", "error",
            "-y", "-i", "input.png",
            "-vf", ("libplacebo=custom_shader_path=effect.hook"
                    f":dithering=none:downscaler={downscaler}:upscaler={upscaler}"),
            "-frames:v", "1", str(target.resolve()),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True,
                                    cwd=root, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return False
    return result.returncode == 0 and target.is_file() and target.stat().st_size > 0
