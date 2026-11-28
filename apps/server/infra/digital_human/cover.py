"""数字人形象封面：从生成好的原片里截一帧，存本地。

飞影列表接口不返回封面，所以封面只能等第一条成片出来后自己截。
"""

import subprocess
from pathlib import Path

from ..media import find_ffmpeg


class CoverError(RuntimeError):
    """截封帧失败；消息直接给人看。"""


def capture_cover(video: Path, target: Path, at_sec: float = 0.5) -> Path:
    """从视频截一张 jpg 封面；先写临时文件，成功再替换。"""
    source = Path(video)
    if not source.is_file():
        raise CoverError(f"要截封面的视频不存在：{source.name}")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.stem + ".tmp.jpg")
    command = [
        str(find_ffmpeg()), "-y", "-v", "error",
        "-ss", str(max(0.0, float(at_sec))), "-i", str(source),
        "-frames:v", "1", "-vf", "scale=512:-2", "-q:v", "3", str(temp),
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        temp.unlink(missing_ok=True)
        raise CoverError(f"截封面失败：{exc}") from exc
    if result.returncode != 0 or not temp.is_file() or temp.stat().st_size == 0:
        temp.unlink(missing_ok=True)
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise CoverError(f"截封面失败：{detail[:200] or 'ffmpeg 没有输出'}")
    temp.replace(target)
    return target
