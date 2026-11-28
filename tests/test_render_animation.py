"""真渲染验收：入场动画到底动没动。

单测只能证明"标签拼对了"，动没动必须真烧进视频再量像素 —— 之前
`\\t` 时间单位写成厘秒（应为毫秒）那类 bug，光看字符串是发现不了的。

跑法：
    .venv\\Scripts\\python.exe -m pytest tests\\test_render_animation.py
    （想跳过慢用例：-m "not render"）
"""

from fractions import Fraction
from pathlib import Path

import pytest

from golden import clip_factory as clips
from golden.pixel import read_frame
from server.domain.subtitle import (
    AnimationSpec,
    SubtitleLine,
    SubtitleStyle,
    build,
    load_catalog,
)
from server.infra.render import AssSpec, BaseSpec, Canvas, RenderPlan, build_graph, render

FPS = Fraction(30, 1)
CANVAS = (360, 640)
FRAMES = 60
CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"
#: 字幕所在的行段（画布 360×640，字幕中心 y≈448）
BAND = (400, 500)

pytestmark = pytest.mark.render


def bright_pixels(output: Path, frame: int) -> int:
    """这一帧字幕区里"接近纯白"的像素数（底片是黑的，只有字是白的）。"""
    raw = read_frame(output, frame, CANVAS)
    total = 0
    for y in range(BAND[0], BAND[1]):
        start = y * CANVAS[0] * 3
        row = raw[start:start + CANVAS[0] * 3]
        for x in range(CANVAS[0]):
            offset = x * 3
            if min(row[offset], row[offset + 1], row[offset + 2]) > 180:
                total += 1
    return total


def max_brightness(output: Path, frame: int) -> int:
    """字幕区里最亮的那个通道值（淡入用：字被整体压暗，像素数不变）。"""
    raw = read_frame(output, frame, CANVAS)
    best = 0
    for y in range(BAND[0], BAND[1]):
        start = y * CANVAS[0] * 3
        row = raw[start:start + CANVAS[0] * 3]
        for x in range(CANVAS[0]):
            offset = x * 3
            best = max(best, row[offset], row[offset + 1], row[offset + 2])
    return best


def ass_of(folder: Path, animation: AnimationSpec | None) -> Path:
    style = SubtitleStyle(font="Arial", size=40, primary_color="#FFFFFF",
                          outline_width=0, shadow_depth=0, bold=True, y=1344)
    line = SubtitleLine(start_frame=0, end_frame=FRAMES, text="████████",
                        animation=animation)
    target = folder / "animation.ass"
    build([line], style, CANVAS, FPS, catalog=load_catalog(CONFIG)).save(target)
    return target


def draw(folder: Path, base: Path, ass: Path, encoder, name: str) -> Path:
    plan = RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=FRAMES, has_audio=False),
        subtitles=AssSpec.of(ass),
    )
    graph = build_graph(plan, str(base), {"base": str(base)})
    return render(graph, folder / name, total_frames=FRAMES,
                  fps=float(FPS), encoder=encoder.name).output


@pytest.fixture(scope="module")
def dark_base(tmp_path_factory, encoder) -> Path:
    folder = tmp_path_factory.mktemp("anim")
    return clips.make_solid(folder / "base.mp4", "000000", FRAMES, encoder, size=CANVAS)


class TestAnimationRendered:
    def test_淡入真的从透明到不透明(self, tmp_path, dark_base, encoder):
        ass = ass_of(tmp_path, AnimationSpec(preset="fade_in", frames=15))
        output = draw(tmp_path, dark_base, ass, encoder, "fade.mp4")

        early = max_brightness(output, 1)
        middle = max_brightness(output, 8)
        late = max_brightness(output, 40)

        assert early < middle < late
        assert early < 60                 # 第 1 帧基本看不见
        assert late > 240                 # 稳定后是满亮

    def test_弹入真的从小长到大(self, tmp_path, dark_base, encoder):
        ass = ass_of(tmp_path, AnimationSpec(preset="pop_in", frames=15))
        output = draw(tmp_path, dark_base, ass, encoder, "pop.mp4")

        early = bright_pixels(output, 1)
        middle = bright_pixels(output, 8)
        late = bright_pixels(output, 40)

        assert early < late
        assert early < middle             # 中间会回弹到 1.1 倍，比最终还大
        assert late > 200

    def test_不给动画就是一开始满亮(self, tmp_path, dark_base, encoder):
        ass = ass_of(tmp_path, None)
        output = draw(tmp_path, dark_base, ass, encoder, "static.mp4")

        assert bright_pixels(output, 1) > 200
        assert abs(bright_pixels(output, 1) - bright_pixels(output, 40)) < 60

    def test_加动画以后总帧数不变(self, tmp_path, dark_base, encoder):
        """覆盖式剪辑的底线：动画不能改变时长。"""
        from server.infra.media import find_ffprobe
        import subprocess

        ass = ass_of(tmp_path, AnimationSpec(preset="fade_in", frames=15))
        output = draw(tmp_path, dark_base, ass, encoder, "duration.mp4")
        command = [str(find_ffprobe()), "-v", "error", "-select_streams", "v:0",
                   "-count_frames", "-show_entries", "stream=nb_read_frames",
                   "-of", "csv=p=0", str(output)]
        done = subprocess.run(command, capture_output=True, check=True)

        assert int(done.stdout.decode().strip()) == FRAMES
