"""gold 整段批处理：和逐帧 GPU / CPU 的等价性 + 失败语义 + 确定性。

画布用 480×270：ROI 会盖满画布，跑得快，又足够让 4 个 block / metadata 行走一遍。
文字层是可复现的合成图（不走 libass），这样 CPU/GPU/批量三条路吃的是同一张输入。
"""

import hashlib
import tempfile
from pathlib import Path

import numpy as np
import pytest

from server.domain.render.effect_models import RowEffectSpec
from server.domain.subtitle.style import SubtitleStyle
from server.infra.render import effect_gpu_gold as batch_module
from server.infra.render import gold_effect as ge
from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_gpu_gold import GpuGoldBatchRenderer
from server.infra.render.effect_params import load_effect_catalog
from server.infra.render.gpu import current
from server.infra.render.gpu_gold import render_frame
from server.infra.render.gpu_gold_batch import batch_material_hook, layout_of

ROOT = Path(__file__).resolve().parents[1]
PRESET = load_effect_catalog(ROOT / "config" / "text_effects.json").get("gold")
ASSETS = EffectAssets(ROOT / "workspace" / "assets" / "jianying_textures")
WIDTH, HEIGHT = 480, 270
#: 0.25/0.6 有辉光（走完整 4 条链），1.0 是定格帧（radius/intensity 归零 → 走源层回退）。
PROGRESSES = (0.25, 0.6, 1.0)


def _text() -> np.ndarray:
    yy, xx = np.mgrid[0:HEIGHT, 0:WIDTH]
    mask = np.zeros((HEIGHT, WIDTH), np.float32)
    for index in range(5):
        left = 60 + index * 70
        inside = ((xx - left) ** 2 / 28.0 ** 2 + (yy - 140) ** 2 / 45.0 ** 2) < 1.0
        mask = np.maximum(mask, inside.astype(np.float32))
    image = np.zeros((HEIGHT, WIDTH, 4), np.float32)
    image[:, :, :3] = 1.0
    image[:, :, 3] = mask
    return image


class _FakeTextLayers:
    def __init__(self, text: np.ndarray) -> None:
        self.text = text

    def gold_text(self, spec) -> np.ndarray:
        return self.text


def _spec(effect_id: str = "gold") -> RowEffectSpec:
    style = SubtitleStyle(font="特黑体", size=60, x=WIDTH // 2, y=HEIGHT // 2)
    return RowEffectSpec(
        id="test", effect_id=effect_id, text="测试行", start_frame=0, end_frame=3,
        anim_frames=90, canvas_w=WIDTH, canvas_h=HEIGHT, style=style,
        x=WIDTH // 2, y=HEIGHT // 2, ink_height=45.0, preview_progress=PROGRESSES)


def _batch(spec=None) -> list:
    renderer = GpuGoldBatchRenderer(_FakeTextLayers(_text()), ASSETS)
    return list(renderer.frames(PRESET, spec or _spec()))


def _composed(rgba: np.ndarray) -> np.ndarray:
    return rgba[:, :, :3] * rgba[:, :, 3:4]


def _requires_gpu() -> None:
    if not (ROOT / "workspace" / "assets" / "jianying_textures").is_dir():
        pytest.skip("需要本机 workspace/assets/jianying_textures")
    if not current().available:
        pytest.skip("本机 libplacebo 不可用")


def _hashes(frames) -> list[str]:
    return [hashlib.sha256(np.round(frame * 255).astype(np.uint8).tobytes()).hexdigest()
            for frame in frames]


def test_batch和逐帧GPU逐像素一致(tmp_path):
    """同一 spec/参数下，批处理和逐帧路径必须一致（逐像素 ≤2/255，均值 <0.05/255）。

    测的是预乘/合成域（和 bench 的 mae_frame 同口径）：直通 RGBA 在 alpha≈1/255 的
    近透明像素上会被 keep-light 放大，那是表示差异不是观感差异。
    两个通道（RGB/alpha）各有 1 LSB 的 GPU 浮点尾差，叠到材料上最多 2/255；
    所以逐像素线取 2，均值线取 0.05。
    """
    _requires_gpu()
    frames = _batch()
    assert len(frames) == len(PROGRESSES)
    for index, (progress, got) in enumerate(zip(PROGRESSES, frames)):
        ref = render_frame(PRESET, ASSETS, _text(), progress, tmp_path)
        diff = np.abs(_composed(ref) - _composed(got))
        assert diff.max() * 255.0 <= 2.0, f"第 {index} 帧（progress={progress}）差 {diff.max()*255}"
        assert diff.mean() * 255.0 < 0.05


def test_定格帧和CPU逐像素一致():
    """progress=1.0 时半径/强度都是 0，逐帧路径直接返回源层（刚修过的双屏合 bug）。

    这一帧是动画播完后的定格帧，整行剩下的时间都在重复它，所以要求逐字节相等。
    """
    _requires_gpu()
    progress = PROGRESSES[2]
    got = _batch()[2]
    cpu = ge.render_gold(PRESET, ASSETS, _text(), 90, 91, progress)
    assert np.array_equal(got, cpu)


def test_同一spec连跑两次逐像素一致():
    """batch 里有两个线程池：顺序固定、没有随机量，两次结果必须逐字节相同。"""
    _requires_gpu()
    assert _hashes(_batch()) == _hashes(_batch())


def test_shader失败时一帧都不产出(monkeypatch):
    """上层 bake 会把产出的帧直接写进缓存；半段会被当成成功，所以必须一帧不产。"""
    _requires_gpu()
    monkeypatch.setattr(batch_module, "_run_ffmpeg", lambda *args, **kwargs: False)
    assert _batch() == []


def test_不是gold特效不产出():
    _requires_gpu()
    assert _batch(_spec(effect_id="snow")) == []


def test_抽头取整和CPU的round一致():
    """批处理的抽头位置必须用 `roundEven`：逐帧路径是 Python `round()`（五取偶）。

    720×1280、ROI 宽 720 时 step_x 正好 0.5，第一个抽头落在 0.5 上：
    `floor(x+0.5)` 会取 1，Python `round(0.5)` 取 0 —— 差一格整条辉光都偏
    （真工程验收里就是这么发现：修前 batch vs CPU 整帧 MAE 1.10、IoU 0.9776）。
    """
    layout = layout_of(PRESET, 720, 1280, 720, 847,
                       [(25.0, 0.25, 174.0, 2.2)])
    hook = batch_material_hook(PRESET, layout)

    assert layout.step_x == 0.5
    assert "roundEven((float(k) + 1.0) * step_px)" in hook
    assert "floor((float(k) + 1.0) * step_px + 0.5)" not in hook
    assert [round(value) for value in (0.5, 1.5, 2.5, 3.5)] == [0, 2, 2, 4]


def test_逐帧路径的抽头也是python_round():
    """逐帧 GPU 路径（没动过）生成抽头用的是 Python round：0.5→0 被跳过。"""
    from server.infra.render import gpu_gold as gg

    block = gg._blur_block("A", "B", 0, [0.1, 0.2], 0.5)

    assert block.count("const float S") == 1


def test_metadata按float32原样写回():
    if not (ROOT / "workspace" / "assets" / "jianying_textures").is_dir():
        pytest.skip("需要本机 workspace/assets/jianying_textures")
    """radius/intensity 必须逐位精确：量化过的值会把抽头翻到相邻档，整帧差几十/255。"""
    values = (25.0, 0.25, 174.0, 2.2)
    layout = layout_of(PRESET, WIDTH, HEIGHT, WIDTH, HEIGHT, [values])
    frame = batch_module._input_frame((PRESET, ASSETS, np.zeros((HEIGHT, WIDTH, 4), np.float32),
                                      (0, 0, WIDTH, HEIGHT)), 0.5, values, layout)
    row = frame[layout.input_h - 1]
    decoded = []
    for index in range(4):
        raw = bytes(list(row[2 * index, :3])) + bytes([int(row[2 * index + 1, 0])])
        decoded.append(float(np.frombuffer(raw, np.float32)[0]))
    assert decoded == [np.float32(value) for value in values]


def test_抽头上限覆盖整行所有帧():
    """shader 的循环上限是编译期常量：layout 必须按这一行最大抽头数算，少一个就掉辉光。"""
    progresses = [frame / 90.0 for frame in range(91)]
    params = [batch_module._glow_params(PRESET, progress) for progress in progresses]
    layout = layout_of(PRESET, WIDTH, HEIGHT, WIDTH, HEIGHT, params)
    for values in params:
        for radius in (values[0], values[2]):
            levels = ge.glow_levels(PRESET, radius, WIDTH, HEIGHT)
            for level, item in enumerate(levels):
                assert len(item["weights"]) <= layout.max_taps[level]


def test_batch整帧和CPU观感一致():
    """batch vs CPU（gold_effect.render_gold）按 01031 量尺：MAE ≤2/255、IoU ≥0.98。"""
    _requires_gpu()
    frames = _batch()
    for index, (progress, got) in enumerate(zip(PROGRESSES, frames)):
        cpu = ge.render_gold(PRESET, ASSETS, _text(), index, 3, progress)
        left, right = _composed(cpu), _composed(got)
        assert np.abs(left - right).mean() * 255.0 <= 2.0
        visible = (cpu[:, :, 3] > 8 / 255) | (got[:, :, 3] > 8 / 255)
        if visible.any():
            union = visible.sum()
            both = ((cpu[:, :, 3] > 8 / 255) & (got[:, :, 3] > 8 / 255)).sum()
            assert both / union >= 0.98
