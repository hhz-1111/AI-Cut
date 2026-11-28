"""真正去跑 ffmpeg。

和 graph.py 分开是有意的：那里只负责"算出要跑什么"，这里负责"跑起来"。
这样滤镜图的逻辑能单独测，不用每次等 ffmpeg。
"""

import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..media.binaries import find_ffmpeg
from .graph import FilterGraph

#: filter_complex 超过这个长度就写文件、命令行用 `-/filter_complex`。
#: Windows CreateProcess 命令上限 32767 字符：10 分钟长片的图约 3.2 万字符，必须挪出 argv。
FILTER_SCRIPT_MIN_CHARS = 8000

# ffmpeg 进度行长这样：frame= 123 fps= 45 q=20.0 size= 512kB time=00:00:04.10 ...
_PATTERN_PROGRESS = re.compile(r"frame=\s*(\d+).*?time=(\d+):(\d+):(\d+\.\d+)")

# 常见错误翻译成人话。顺序有意义，先匹配先赢。
_ERROR_HINTS = (
    ("No such file or directory", "文件找不到了，可能是素材被移走或改名了"),
    ("Invalid data found when processing input", "这个文件损坏了，或者不是正常的视频文件"),
    ("Unknown filter", "滤镜名写错了，可能是 FFmpeg 版本不支持这个滤镜"),
    ("No such filter", "滤镜不存在，当前 FFmpeg 没有编译这个滤镜"),
    ("Error initializing", "滤镜参数不对，没法初始化"),
    ("does not contain any stream", "文件里没有可用的视频或音频流"),
    ("Conversion failed", "转码过程中失败了，具体原因见下方日志"),
)


class RenderFailed(RuntimeError):
    """渲染失败。消息要说人话，并带上能排查的信息。"""


@dataclass
class RenderProgress:
    frame: int = 0
    total_frames: int = 0
    seconds_done: float = 0.0
    fps: float = 0.0

    @property
    def ratio(self) -> float:
        if self.total_frames <= 0:
            return 0.0
        return min(1.0, self.frame / self.total_frames)

    def describe(self) -> str:
        return (f"已渲染 {self.frame}/{self.total_frames} 帧"
                f"（{self.ratio * 100:.0f}%，当前 {self.fps:.1f} fps）")


@dataclass
class RenderResult:
    output: Path
    elapsed_sec: float
    command: list[str] = field(default_factory=list)
    tail_log: str = ""


def render(
    graph: FilterGraph,
    output: str | Path,
    total_frames: int,
    fps: float,
    on_progress: Callable[[RenderProgress], None] | None = None,
    encoder: str = "h264_nvenc",
    timeout_sec: float = 3600.0,
    output_fps: str | None = None,
) -> RenderResult:
    """跑一次渲染。

    graph.workdir 有值时，ffmpeg 在那个目录下跑 —— 字幕这类只能走相对路径的
    输入才解析得到（见 docs/ENV_VERIFIED.md 3.8）。输出用绝对路径，不受影响。

    `output_fps` 是导出选的成片帧率（`"60"` / `"30000/1001"` 这种）。给了就在
    输出端加 `-r <fps> -fps_mode cfr`：只重采样输出、不动滤镜图里的时间轴，
    所以时间轴/字幕/音轨/逐帧特效一秒都不变。不给 = 按施工单的工程帧率出片。

    开快进（输入侧 `-ss`）时 graph 会带一张等价的旧式图 `fallback`：快进那枪失败
    （老 ffmpeg / 文件异常 / seek 不支持）就退回旧路径重跑，用户不用改环境变量。
    """
    target = Path(output).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        return _run_graph(graph, target, total_frames, fps, on_progress,
                          encoder, timeout_sec, output_fps)
    except RenderFailed:
        if graph.fallback is None:
            raise
        target.unlink(missing_ok=True)   # 失败那枪可能留下半截文件，别让它冒充成片
        result = _run_graph(graph.fallback, target, total_frames, fps,
                            on_progress, encoder, timeout_sec, output_fps)
        result.tail_log += "\n（快速定位失败，已自动回退到旧路径重跑）"
        return result


def _run_graph(graph: FilterGraph, target: Path, total_frames: int, fps: float,
               on_progress, encoder: str, timeout_sec: float,
               output_fps: str | None = None) -> RenderResult:
    script = _write_filter_script(graph, target)
    try:
        command = _build_command(graph, target, encoder, script, output_fps)
        started = time.monotonic()
        tail = _run_process(command, total_frames, fps, timeout_sec, on_progress,
                            cwd=graph.workdir)
        if not target.is_file() or target.stat().st_size == 0:
            raise RenderFailed(_explain(tail))
        return RenderResult(
            output=target,
            elapsed_sec=time.monotonic() - started,
            command=command,
            tail_log=tail,
        )
    finally:
        # 成功/失败都要删：临时脚本留在工作目录会被下一次渲染/清理逻辑当成垃圾
        if script is not None:
            script.unlink(missing_ok=True)


def _write_filter_script(graph: FilterGraph, target: Path) -> Path | None:
    """图太长就写临时文件；返回绝对路径（ffmpeg 在 workdir 下跑，相对路径也能用）。"""
    if len(graph.filter_complex) <= FILTER_SCRIPT_MIN_CHARS:
        return None
    folder = Path(graph.workdir) if graph.workdir else target.parent
    folder.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".txt", prefix=".filter_complex-",
        dir=folder, delete=False)
    try:
        handle.write(graph.filter_complex)
    finally:
        handle.close()
    return Path(handle.name).resolve()


def _build_command(graph: FilterGraph, target: Path, encoder: str,
                   filter_script: Path | None = None,
                   output_fps: str | None = None) -> list[str]:
    args = [str(find_ffmpeg()), "-hide_banner", "-y"]
    args.extend(graph.command_args(None if filter_script is None else str(filter_script)))
    if output_fps:
        # 输出端重采样：滤镜图仍按工程帧率算，这里只改成片容器里的帧速率。
        args.extend(["-r", output_fps, "-fps_mode", "cfr"])
    args.extend(_encode_args(encoder))
    args.append(str(target))
    return args


def _encode_args(encoder: str) -> list[str]:
    """硬件和软件编码器的参数不一样，这里分开写清楚。"""
    if encoder.endswith("_nvenc"):
        video = ["-c:v", encoder, "-preset", "p5", "-rc", "vbr", "-cq", "21",
                 "-b:v", "12M", "-maxrate", "16M", "-bufsize", "24M"]
    else:
        video = ["-c:v", encoder, "-preset", "medium", "-crf", "20"]

    return video + [
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
    ]


def _run_process(
    command: list[str],
    total_frames: int,
    fps: float,
    timeout_sec: float,
    on_progress: Callable[[RenderProgress], None] | None,
    cwd: str | None = None,
) -> str:
    """跑起来，边跑边报进度，返回日志尾部。"""
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            cwd=cwd,
        )
    except OSError as exc:
        raise RenderFailed(f"启动 FFmpeg 失败：{exc}") from exc

    lines = _collect_stderr(process, total_frames, fps, timeout_sec, on_progress)
    returncode = process.wait()
    tail = "\n".join(lines[-30:])

    if returncode != 0:
        raise RenderFailed(_explain(tail))
    return tail


def _collect_stderr(process, total_frames, fps, timeout_sec, on_progress) -> list[str]:
    """stderr 在子线程里读，主线程负责超时控制。

    必须用线程 —— 直接在主线程读管道会死锁，因为管道缓冲区会满。
    """
    lines: list[str] = []
    done = threading.Event()

    def reader() -> None:
        assert process.stderr is not None
        for raw in process.stderr:
            text = raw.decode("utf-8", errors="replace").rstrip()
            lines.append(text)
            if on_progress:
                progress = _parse_progress(text, total_frames, fps)
                if progress:
                    on_progress(progress)
        done.set()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()

    if not done.wait(timeout=timeout_sec):
        process.kill()
        raise RenderFailed(f"渲染超时（超过 {timeout_sec / 60:.0f} 分钟），已中止")

    thread.join(timeout=5)
    return lines


def _parse_progress(line: str, total_frames: int, fps: float) -> RenderProgress | None:
    match = _PATTERN_PROGRESS.search(line)
    if not match:
        return None

    hours, minutes, secs = int(match.group(2)), int(match.group(3)), float(match.group(4))
    return RenderProgress(
        frame=int(match.group(1)),
        total_frames=total_frames,
        seconds_done=hours * 3600 + minutes * 60 + secs,
        fps=fps,
    )


def _explain(tail_log: str) -> str:
    """把 ffmpeg 的英文报错翻译成剪辑师能看懂的话。"""
    for needle, message in _ERROR_HINTS:
        if needle.lower() in tail_log.lower():
            return f"渲染失败：{message}\n{_last_meaningful(tail_log)}"
    return f"渲染失败，FFmpeg 返回了错误。最后几行日志：\n{_last_meaningful(tail_log)}"


def _last_meaningful(tail_log: str) -> str:
    ignored = ("frame=", "Press [q]", "Stream mapping", "Output #", "Input #")
    lines = [line for line in tail_log.splitlines()
             if line.strip() and not any(line.strip().startswith(x) for x in ignored)]
    return "\n".join(lines[-6:])


class FFmpegRenderer:
    """把 domain 的施工单交给 ffmpeg 跑。

    这层适配是为了让 domain 的 service 不碰 ffmpeg：那边只认
    "给施工单和路径，还我一个结果"，具体怎么跑是这里的事。

    出片用的编码器可以由外面指定：本地有显卡就用 nvenc，
    云端机器没显卡就退 libx264 —— 同一份代码两边都能跑。

    `output_fps` 是导出选的成片帧率（"60" / "30000/1001"）；不给 = 按工程帧率。
    进度按**成片帧数**报，60fps 导出时才不会到一半就报 100%。
    """

    def __init__(self, encoder: str = "h264_nvenc", on_progress=None,
                 output_fps: str | None = None) -> None:
        self.encoder = encoder
        self.on_progress = on_progress
        self.output_fps = output_fps

    def __call__(self, plan, graph, output, output_fps: str | None = None):
        from ...domain.render.service import (
            RenderOutcome, fps_of_text, fps_text, output_frame_count)
        from fractions import Fraction

        selected = output_fps or self.output_fps
        rate = fps_of_text(selected)
        # 和工程帧率一样就按没选处理：命令里不插 -r，输出和以前逐字节一致。
        if rate is not None and Fraction(rate) == Fraction(plan.fps):
            rate = None
        frames = output_frame_count(plan.base.frame_count, plan.fps, rate)
        result = render(
            graph,
            output,
            total_frames=frames,
            fps=float(rate if rate is not None else plan.fps),
            on_progress=self.on_progress,
            encoder=self.encoder,
            output_fps=None if rate is None else fps_text(rate),
        )
        return RenderOutcome(
            elapsed_sec=result.elapsed_sec,
            size_bytes=Path(result.output).stat().st_size,
        )
