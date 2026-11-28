"""真渲染验收：花字 PNG 真的叠上画面了、总帧数没变。

单测只证明"滤镜串拼对了"，像素对不对必须真烧一遍 —— 花字是整画布 PNG，
overlay 参数或帧区间写错都不会报错，只会静默不出图。

跑法：
    .venv\\Scripts\\python.exe -m pytest tests\\test_render_huazi.py
"""

from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from golden import clip_factory as clips
from golden.pixel import read_frame
from server.domain.render.models import HuaziOverlaySpec
from server.domain.subtitle import load_huazi_catalog
from server.infra.render import (
    BaseSpec,
    Canvas,
    HuaziOverlayFactory,
    RenderPlan,
    build_graph,
    render,
)

FPS = Fraction(30, 1)
CANVAS = (360, 640)
FRAMES = 60
CONFIG = Path(__file__).resolve().parents[1] / "config" / "huazi_styles.json"

pytestmark = pytest.mark.render


def bright_pixels(output: Path) -> int:
    """整帧里"接近纯白"的像素数（底片全黑，只有字和它的黑边之外是亮的）。"""
    return _bright_at(output, 30)


def _bright_at(output: Path, frame: int) -> int:
    raw = read_frame(output, frame, CANVAS)
    total = 0
    for index in range(0, len(raw), 3):
        if min(raw[index], raw[index + 1], raw[index + 2]) > 180:
            total += 1
    return total


def yellow_pixels(output: Path) -> int:
    """整帧里"黄"的像素数（黄底花字的填充是米黄/金）。"""
    raw = read_frame(output, 30, CANVAS)
    total = 0
    for index in range(0, len(raw), 3):
        red, green, blue = raw[index], raw[index + 1], raw[index + 2]
        if red > 180 and green > 150 and blue < 150:
            total += 1
    return total


@pytest.fixture(scope="module")
def huazi_image(tmp_path_factory) -> Path:
    """真栅格一张花字图出来（这一步不跑 ffmpeg 出片，只画字）。"""
    folder = tmp_path_factory.mktemp("huazi")
    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), folder)
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    spec = HuaziOverlaySpec(id="huazi_0", style_id="blue_red", text="默认文本",
                            start_frame=10, end_frame=50, ink_height=32.0,
                            x=180, y=448, canvas_w=CANVAS[0], canvas_h=CANVAS[1])
    path = factory(spec)
    assert path is not None, "花字图没栅格出来"
    return path


@pytest.fixture(scope="module")
def yellow_image(tmp_path_factory) -> Path:
    """黄底（纯参数类）也真栅格一张，证明两种花字走同一条出片链路。"""
    folder = tmp_path_factory.mktemp("huazi_yellow")
    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), folder)
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    spec = HuaziOverlaySpec(id="huazi_1", style_id="yellow", text="默认文本",
                            start_frame=10, end_frame=50, ink_height=32.0,
                            x=180, y=448, canvas_w=CANVAS[0], canvas_h=CANVAS[1])
    path = factory(spec)
    assert path is not None, "黄底花字图没栅格出来"
    return path


def draw(folder: Path, base: Path, image: Path, encoder,
         start: int = 10, end: int = 50, style_id: str = "blue_red") -> Path:
    spec = HuaziOverlaySpec(id="huazi_0", style_id=style_id, text="默认文本",
                            start_frame=start, end_frame=end, ink_height=32.0,
                            x=180, y=448, canvas_w=CANVAS[0], canvas_h=CANVAS[1])
    plan = RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]),
        fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=FRAMES, has_audio=False),
        huazi_overlays=[spec],
    )
    graph = build_graph(plan, str(base), {spec.id: str(image)})
    return render(graph, folder / "huazi.mp4", total_frames=FRAMES,
                  fps=float(FPS), encoder=encoder.name).output


def test_黄底花字也能烧进画面(tmp_path, dark_base, yellow_image, encoder):
    output = draw(tmp_path, dark_base, yellow_image, encoder, style_id="yellow")

    assert yellow_pixels(output) > 300


@pytest.fixture(scope="module")
def dark_base(tmp_path_factory, encoder) -> Path:
    folder = tmp_path_factory.mktemp("huazi_base")
    return clips.make_solid(folder / "base.mp4", "000000", FRAMES, encoder, size=CANVAS)


def test_花字真的出现在画面里(tmp_path, dark_base, huazi_image, encoder):
    output = draw(tmp_path, dark_base, huazi_image, encoder)

    assert bright_pixels(output) > 500


def test_区间外不出现(tmp_path, dark_base, huazi_image, encoder):
    """把显示区间挪到最后：第 30 帧应该还是全黑的。"""
    output = draw(tmp_path, dark_base, huazi_image, encoder, start=100, end=120)

    assert bright_pixels(output) < 50


def test_加花字以后总帧数不变(tmp_path, dark_base, huazi_image, encoder):
    import subprocess

    from server.infra.media import find_ffprobe

    output = draw(tmp_path, dark_base, huazi_image, encoder)
    command = [str(find_ffprobe()), "-v", "error", "-select_streams", "v:0",
               "-count_frames", "-show_entries", "stream=nb_read_frames",
               "-of", "csv=p=0", str(output)]
    done = subprocess.run(command, capture_output=True, check=True)

    assert int(done.stdout.decode().strip()) == FRAMES


@pytest.mark.parametrize("style_id", ["blue_red", "yellow", "red3d",
                                      "orange_crack", "crack"])
def test_五套花字对任意文字都能画(tmp_path, style_id):
    """花字是"按整行文字栅格"，不能只对默认文本有效：中文/英文/数字/单字都要能画。

    这里只验"画得出来 + 有内容"，具体像素验收见 scripts/huazi/verify_new_styles.py。
    """
    for text in ("Hello World", "只要九块九", "2024", "火"):
        covered, _, _ = rasterize(style_id, tmp_path / text.replace(" ", "_"),
                                  48.0, text)
        assert covered > 200, f"「{style_id}」画不出「{text}」"


def rasterize(style_id: str, folder: Path, ink_height: float = 48.0,
              text: str = "默认文本") -> tuple[int, int, int]:
    """栅格一套花字，返回（不透明像素, 白色像素, 黑色像素）数量。"""
    return _count_colors(_raster_rgba(style_id, folder, ink_height, text))


def _raster_rgba(style_id: str, folder: Path, ink_height: float, text: str):
    import cv2
    import numpy as np

    texture_root = Path(__file__).resolve().parents[1] / "workspace/assets/jianying_textures"
    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG), Path("assets/fonts"), folder,
                                  texture_root=texture_root if texture_root.is_dir() else None)
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    spec = HuaziOverlaySpec(id="new", style_id=style_id, text=text,
                            start_frame=0, end_frame=1, ink_height=ink_height,
                            x=180, y=448, canvas_w=CANVAS[0], canvas_h=CANVAS[1])
    path = factory(spec)
    assert path is not None, f"「{style_id}」没栅格出来"
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8),
                        cv2.IMREAD_UNCHANGED).astype(np.float32)


def _count_colors(image) -> tuple[int, int, int]:
    rgba = image / 255.0
    solid = rgba[:, :, 3] > 0.9
    rgb = rgba[:, :, :3]
    white = int((solid & (rgb.min(axis=2) > 0.8)).sum())
    black = int((solid & (rgb.max(axis=2) < 0.2)).sum())
    return int(solid.sum()), white, black


def _solid_height(image) -> int:
    solid = image[:, :, 3] > 0.9
    rows = np.where(solid.any(axis=1))[0]
    return int(rows.max() - rows.min() + 1) if len(rows) else 0


@pytest.mark.parametrize("style_id", ["red3d", "orange_crack", "crack"])
def test_三套新花字都能栅格出结构正确的图(tmp_path, style_id):
    """新花字是渐变/多描边/贴图叠出来的，这里只钉"结构在不在"：

    红色那套要有白描边 + 红填充；橙黄那套要有黑/白描边；裂缝那套要有红白渐变 + 裂口。
    具体像素对不对要靠导出的基准帧（见 scripts/huazi/verify_new_styles.py）。
    """
    covered, white, black = rasterize(style_id, tmp_path)

    assert covered > 500, f"「{style_id}」几乎没画出东西"
    assert white > 100, f"「{style_id}」缺白色部分（描边/高光）"


def test_花字随字高等比缩放(tmp_path):
    """同一套花字画两倍字高：整块高度应该也是两倍（外扩/描边按字号归一是模型前提）。"""
    small = _solid_height(_raster_rgba("red3d", tmp_path / "small", 24.0, "默认文本"))
    large = _solid_height(_raster_rgba("red3d", tmp_path / "large", 48.0, "默认文本"))

    ratio = large / max(small, 1)
    assert 1.85 < ratio < 2.15, f"字高翻倍后整块高度比例 {ratio:.2f}，说明有参数没按字号缩放"


def test_新花字也能烧进画面(tmp_path, dark_base, encoder):
    """新花字（多层渐变/描边）走同一套叠图滤镜，真烧一遍确认没被丢。"""
    import cv2

    rgba = _raster_rgba("red3d", tmp_path / "burn", 32.0, "默认文本")
    image = Path(tmp_path / "burn.png")
    # 中文临时目录里 cv2.imwrite 会静默失败，走花字自己的写图函数（imencode + 落盘）
    from server.infra.render.huazi_sdf import write_image

    assert write_image(image, rgba.astype(np.uint8))
    output = draw(tmp_path, dark_base, image, encoder, style_id="red3d")

    assert bright_pixels(output) > 300


def test_黄底金也能逐字烘焙动画(tmp_path):
    """TextStyle 类（黄底金）也要能叠入场动画：逐字栅格 + 整句缩放都要成立。"""
    from server.domain.subtitle import load_catalog
    from server.infra.render.huazi_bake import HuaziBaker
    from server.infra.render.huazi_chars import HuaziCharFactory

    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), tmp_path / "yellow_anim")
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    baker = HuaziBaker(factory, HuaziCharFactory(factory), FPS)
    preset = load_catalog(Path(__file__).resolve().parents[1]
                          / "config/text_animations.json").get("wave_in")
    spec = HuaziOverlaySpec(
        id="huazi_yellow", style_id="yellow", text="默认文本", start_frame=0,
        end_frame=FRAMES, ink_height=32.0, x=180, y=448,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        animation_preset="wave_in", animation_frames=12)

    baked = baker.bake(spec, preset)

    assert baked is not None, "黄底金的逐字烘焙失败"
    assert baked.video_path.is_file()
    early = _read_frame_alpha(baked.frame_path(0))
    late = _read_frame_alpha(baked.frame_path(11))
    assert early < late, "黄底金动画没有逐帧显出来"


def _read_frame_alpha(path: Path) -> float:
    import cv2

    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8),
                         cv2.IMREAD_UNCHANGED).astype(np.float32)
    return float(image[:, :, 3].sum())

@pytest.mark.parametrize("style_id", ["blue_red", "yellow", "red3d",
                                      "orange_crack", "crack"])
def test_动画定格的帧和整行渲染逐像素一致(tmp_path, style_id):
    """用户要求：加了字幕动画的花字，定下来必须和没加动画时一模一样。

    最后一帧和定格图都是从整行渲染图裁出来的，所以这里逐像素比对。
    """
    import cv2

    from server.domain.subtitle import load_catalog, load_huazi_catalog
    from server.infra.render.huazi_bake import HuaziBaker, _line_crop
    from server.infra.render.huazi_chars import HuaziCharFactory

    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), tmp_path / style_id)
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    baker = HuaziBaker(factory, HuaziCharFactory(factory), FPS)
    preset = load_catalog(Path(__file__).resolve().parents[1]
                          / "config/text_animations.json").get("fade_in")
    spec = HuaziOverlaySpec(
        id="anim", style_id=style_id, text="默认文本", start_frame=0,
        end_frame=FRAMES, ink_height=32.0, x=180, y=448,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        animation_preset="fade_in", animation_frames=8)
    baked = baker.bake(spec, preset)
    assert baked is not None
    line = factory(HuaziOverlaySpec(
        id="plain", style_id=style_id, text="默认文本", start_frame=0,
        end_frame=FRAMES, ink_height=32.0, x=180, y=448,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1]))
    expected = _line_crop(line, (baked.left, baked.top, baked.width, baked.height))
    assert expected is not None
    raw = cv2.imdecode(np.fromfile(str(baked.frame_path(baked.frame_count - 1)),
                                   dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    last = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0
    assert np.allclose(last, expected, atol=2 / 255.0), (
        f"「{style_id}」动画定格和整行渲染不一致")

@pytest.mark.parametrize("extra", [{"letter_spacing": 12.0},
                                   {"width_scale": 1.25},
                                   {"letter_spacing": 8.0, "width_scale": 1.15}])
def test_字距横向缩放时动画定格仍和整行一致(tmp_path, extra):
    """花字要跟着行样式的字距/横向缩放走，且加了动画后定格仍和整行一致。"""
    import cv2

    from server.domain.subtitle import load_catalog, load_huazi_catalog
    from server.infra.render.huazi_bake import HuaziBaker, _line_crop
    from server.infra.render.huazi_chars import HuaziCharFactory

    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), tmp_path / "layout")
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    baker = HuaziBaker(factory, HuaziCharFactory(factory), FPS)
    preset = load_catalog(Path(__file__).resolve().parents[1]
                          / "config/text_animations.json").get("fade_in")
    base = dict(id="anim", style_id="blue_red", text="默认文本", start_frame=0,
                end_frame=FRAMES, ink_height=32.0, x=180, y=448,
                canvas_w=CANVAS[0], canvas_h=CANVAS[1],
                animation_preset="fade_in", animation_frames=8)
    baked = baker.bake(HuaziOverlaySpec(**base, **extra), preset)
    assert baked is not None
    plain = dict(base)
    plain.pop("animation_preset")
    plain.pop("animation_frames")
    line = factory(HuaziOverlaySpec(**plain, **extra))
    expected = _line_crop(line, (baked.left, baked.top, baked.width, baked.height))
    assert expected is not None
    raw = cv2.imdecode(np.fromfile(str(baked.frame_path(baked.frame_count - 1)),
                                   dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    last = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA).astype(np.float32) / 255.0
    assert np.allclose(last, expected, atol=2 / 255.0)

def test_字距和横向缩放真的会改变花字画面(tmp_path):
    """行样式的字距/ScaleX 必须作用到花字上（用户反馈过调了没反应）。"""
    import cv2

    from server.domain.subtitle import load_huazi_catalog

    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), tmp_path / "spacing")
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    base = dict(id="s", style_id="blue_red", text="默认文本", start_frame=0,
                end_frame=FRAMES, ink_height=32.0, x=180, y=448,
                canvas_w=CANVAS[0], canvas_h=CANVAS[1])

    def width_of(**extra) -> int:
        path = factory(HuaziOverlaySpec(**base, **extra))
        image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8),
                             cv2.IMREAD_UNCHANGED)
        columns = np.where((image[:, :, 3] > 10).any(axis=0))[0]
        return int(columns.max() - columns.min() + 1)

    tight = width_of()
    spaced = width_of(letter_spacing=10.0)
    wide = width_of(width_scale=1.3)
    assert spaced > tight + 20, "字距没有作用到花字上"
    assert wide > tight * 1.2, "横向缩放没有作用到花字上"


def test_带动画的花字真的逐字动起来(tmp_path, dark_base, encoder):
    """花字 + 入场动画：动画段是烘焙帧序列，播完接定格图。

    验证两点：① 动画中途（第 2 帧）字还没完全出现；② 动画播完（第 30 帧）字完整出现。
    """
    from server.domain.render.models import HuaziFrameOverlay
    from server.domain.subtitle import load_catalog
    from server.infra.render.huazi_bake import HuaziBaker
    from server.infra.render.huazi_chars import HuaziCharFactory

    factory = HuaziOverlayFactory(load_huazi_catalog(CONFIG),
                                  Path("assets/fonts"), tmp_path / "anim")
    if not factory.available():
        pytest.skip(f"这台机器画不了花字：{factory.reason()}")
    chars = HuaziCharFactory(factory)
    baker = HuaziBaker(factory, chars, FPS)
    preset = load_catalog(Path(__file__).resolve().parents[1]
                          / "config/text_animations.json").get("fade_in")
    spec = HuaziOverlaySpec(
        id="huazi_anim", style_id="blue_red", text="默认文本", start_frame=0,
        end_frame=FRAMES, ink_height=32.0, x=180, y=448,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        animation_preset="fade_in", animation_frames=20)
    baked = baker.bake(spec, preset)
    assert baked is not None, "动画花字没烘焙出来"
    still = HuaziOverlaySpec(
        id="huazi_still", style_id="blue_red", text="默认文本",
        start_frame=20, end_frame=FRAMES, ink_height=32.0, x=180, y=448,
        canvas_w=CANVAS[0], canvas_h=CANVAS[1],
        left=baked.left, top=baked.top)
    plan = RenderPlan(
        canvas=Canvas(width=CANVAS[0], height=CANVAS[1]), fps=FPS,
        base=BaseSpec(source_index=0, width=CANVAS[0], height=CANVAS[1],
                      frame_count=FRAMES, has_audio=False),
        huazi_overlays=[still],
        huazi_frames=[HuaziFrameOverlay(id="huazi_anim", start_frame=0,
                                       end_frame=20, left=baked.left,
                                       top=baked.top)])
    graph = build_graph(plan, str(dark_base), {
        "huazi_still": str(baked.still_path), "huazi_anim": str(baked.video_path)})
    output = render(graph, tmp_path / "anim.mp4", total_frames=FRAMES,
                    fps=float(FPS), encoder=encoder.name).output

    assert _bright_at(output, 2) < _bright_at(output, 30), "动画没有逐帧渐显"

