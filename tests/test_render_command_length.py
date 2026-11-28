"""长片导出的命令行长度：短图内联（逐字节不变）、长图写文件走 `-/filter_complex`。

为什么不能直接 `-filter_complex_script`：本机 ffmpeg 9.0.2 已经删了这个选项（实测
`Unrecognized option`），新版等价写法是 `-/filter_complex <文件>`（option-from-file）。
Windows CreateProcess 命令行上限 32767 字符，10 分钟长片的图约 3.2 万，必须挪出 argv。
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from server.infra.media import find_ffmpeg
from server.infra.render import runner
from server.infra.render.graph import FilterGraph

ROOT = Path(__file__).resolve().parents[1]


def _graph(filter_complex: str, inputs=("in0.mp4",)) -> FilterGraph:
    return FilterGraph(filter_complex=filter_complex, video_label="out",
                       audio_label=None, inputs=list(inputs), workdir=None)


def _long_graph() -> FilterGraph:
    #: 用空 filter 串联把图撑过阈值；不需要真能渲染，这里只测命令拆分。
    chain = ";".join(f"[{index}:v]null[n{index}]" for index in range(520))
    return _graph(chain + ";[n519]null[out]")


def test_短图保持内联逐字节不变(tmp_path):
    graph = _graph("[0:v]null[out]")
    command = runner._build_command(graph, tmp_path / "out.mp4", "libx264")
    expected = ([str(find_ffmpeg()), "-hide_banner", "-y"] + graph.command_args()
                + runner._encode_args("libx264") + [str(tmp_path / "out.mp4")])
    assert command == expected
    assert "-filter_complex" in command
    assert "-/filter_complex" not in command


def test_阈值边界_7999内联_8001写文件(tmp_path):
    short = _graph("x" * (runner.FILTER_SCRIPT_MIN_CHARS - 1))
    assert runner._write_filter_script(short, tmp_path / "out.mp4") is None
    long = _graph("x" * (runner.FILTER_SCRIPT_MIN_CHARS + 1))
    script = runner._write_filter_script(long, tmp_path / "out.mp4")
    assert script is not None and script.is_file()
    assert script.read_text(encoding="utf-8") == long.filter_complex
    script.unlink()


def test_长图命令用文件且不再内联(tmp_path):
    graph = _long_graph()
    assert len(graph.filter_complex) > runner.FILTER_SCRIPT_MIN_CHARS
    script = runner._write_filter_script(graph, tmp_path / "out.mp4")
    command = runner._build_command(graph, tmp_path / "out.mp4", "libx264", script)
    index = command.index("-/filter_complex")
    assert Path(command[index + 1]) == script.resolve()
    assert graph.filter_complex not in command
    script.unlink()


def _fake_run_ok(command, *args, **kwargs):
    #: _run_graph 跑完会检查输出文件存在且非空；ffmpeg 的输出路径就是 argv 最后一个
    Path(command[-1]).write_bytes(b"x")
    return ""


def test_成功和失败都删脚本(tmp_path, monkeypatch):
    graph = _long_graph()
    target = tmp_path / "out.mp4"
    monkeypatch.setattr(runner, "_run_process", _fake_run_ok)
    runner._run_graph(graph, target, 1, 30.0, None, "libx264", 10.0)
    assert not list(tmp_path.glob(".filter_complex-*.txt"))
    assert target.is_file()

    def _fail(*args, **kwargs):
        raise runner.RenderFailed("炸了")

    monkeypatch.setattr(runner, "_run_process", _fail)
    with pytest.raises(runner.RenderFailed):
        runner._run_graph(graph, tmp_path / "out2.mp4", 1, 30.0, None, "libx264", 10.0)
    assert not list(tmp_path.glob(".filter_complex-*.txt"))


def test_脚本文件真能被ffmpeg按图解析_含中文和换行(tmp_path):
    """真 ffmpeg 压一小段：图文件里有换行和 UTF-8 中文（drawtext），不能被当参数拆开。"""
    ffmpeg = str(find_ffmpeg())
    fonts = sorted((ROOT / "assets" / "fonts").rglob("*.ttf")) + \
        sorted((ROOT / "assets" / "fonts").rglob("*.otf"))
    if not fonts:
        pytest.skip("assets/fonts 里没有字体，跳过真 ffmpeg 解析用例")
    shutil.copyfile(fonts[0], tmp_path / "font.ttf")
    graph = "[0:v]drawtext=fontfile=font.ttf:text='测试':fontsize=20:fontcolor=white[v]"
    script = tmp_path / "graph.txt"
    script.write_text(graph + "\n", encoding="utf-8")
    done = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "color=c=black:s=128x64:d=0.2", "-/filter_complex", str(script),
         "-map", "[v]", "-frames:v", "3", "out.mp4"],
        cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-500:]
    assert (tmp_path / "out.mp4").stat().st_size > 0
