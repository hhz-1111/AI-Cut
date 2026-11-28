"""gold 整段批处理开关：默认值 / 路由 / 回退语义 / 装配副作用 / 预览不被带偏。

不碰真 GPU/ffmpeg 的部分（路由/装配/配置）用替身，锁「走哪条路」；
`render` 标记的两个用例跑真素材 + 真字形 + 真烘焙，锁「回退到 CPU 是逐字节的」和
「预览子进程仍用 CPU 帧源」。真批处理的质量/耗时见 `tests/test_gpu_gold_batch.py`、
`docs/GPU_GOLD_BATCH.md`。
"""

import json
import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from server.api import create_app
from server.infra.config import AppConfig
from server.infra.render import gpu_gold
from server.infra.render.gpu_gold import AutoEffectRenderer

ROOT = Path(__file__).resolve().parents[1]
ANIMATIONS = ROOT / "config" / "text_animations.json"
EFFECTS = ROOT / "config" / "text_effects.json"


def _spec(effect_id: str) -> SimpleNamespace:
    return SimpleNamespace(effect_id=effect_id)


class FakeSource:
    """帧源替身：记录被调用次数，产固定标记帧。"""

    name = "fake"

    def __init__(self, frames=(), error: str = "") -> None:
        self._frames = list(frames)
        self._error = error
        self.calls = 0

    def frames(self, preset, spec):
        self.calls += 1
        if self._error:
            raise AssertionError(self._error)
        yield from self._frames


def _auto(cpu, gpu_snow=None, gpu_gold_source=None, batch=None) -> AutoEffectRenderer:
    return AutoEffectRenderer(cpu, gpu_snow, gpu_gold_source, gpu_gold_batch=batch)


class TestConfigSwitch:
    def test_不写环境变量_默认开(self, tmp_path):
        assert AppConfig.load(root=tmp_path, env={}).gpu_gold_batch is True

    def test_显式关_识别0_false_off(self, tmp_path):
        for value in ("0", "false", "FALSE", "off", " off "):
            assert AppConfig.load(
                root=tmp_path, env={"CUT_GPU_GOLD_BATCH": value}).gpu_gold_batch is False

    def test_显式开_识别1_true_on(self, tmp_path):
        for value in ("1", "true", "ON", " on "):
            assert AppConfig.load(
                root=tmp_path, env={"CUT_GPU_GOLD_BATCH": value}).gpu_gold_batch is True

    def test_写歪了按默认开(self, tmp_path):
        assert AppConfig.load(
            root=tmp_path, env={"CUT_GPU_GOLD_BATCH": "yes"}).gpu_gold_batch is True


class TestGoldRouting:
    def test_gold_有批处理产出就只用批处理(self):
        cpu = FakeSource([[1.0]])
        batch = FakeSource([[2.0], [2.0]])
        frames = list(_auto(cpu, batch=batch).frames(None, _spec("gold")))

        assert frames == [[2.0], [2.0]]
        assert batch.calls == 1 and cpu.calls == 0

    def test_gold_批处理一帧不产_回CPU_不落逐帧GPU(self):
        cpu = FakeSource([[1.0]])
        batch = FakeSource([])
        per_frame_gpu = FakeSource(error="逐帧 gold GPU 不该被路由")
        frames = list(_auto(cpu, gpu_gold_source=per_frame_gpu,
                            batch=batch).frames(None, _spec("gold")))

        assert frames == [[1.0]]
        assert cpu.calls == 1 and batch.calls == 1
        assert per_frame_gpu.calls == 0

    def test_gold_GPU不可用_直接CPU(self, monkeypatch):
        monkeypatch.setattr(gpu_gold, "gpu_current",
                            lambda: SimpleNamespace(available=False))
        cpu = FakeSource([[1.0]])
        batch = FakeSource([])
        frames = list(_auto(cpu, batch=batch).frames(None, _spec("gold")))

        assert frames == [[1.0]] and cpu.calls == 1

    def test_批处理关_没有批处理_直接CPU(self):
        cpu = FakeSource([[1.0]])
        per_frame_gpu = FakeSource(error="逐帧 gold GPU 不该被路由")
        frames = list(_auto(cpu, gpu_gold_source=per_frame_gpu).frames(
            None, _spec("gold")))

        assert frames == [[1.0]]
        assert cpu.calls == 1 and per_frame_gpu.calls == 0

    def test_snow_仍走原来的逐帧GPU_不受gold批处理影响(self, monkeypatch):
        monkeypatch.setattr(gpu_gold, "gpu_current",
                            lambda: SimpleNamespace(available=True))
        cpu = FakeSource([[9.0]])
        snow = FakeSource([[7.0]])
        batch = FakeSource([[2.0]])
        frames = list(_auto(cpu, gpu_snow=snow, batch=batch).frames(
            None, _spec("snow")))

        assert frames == [[7.0]]
        assert snow.calls == 1 and batch.calls == 0 and cpu.calls == 0

    def test_snow_GPU不可用仍回CPU(self, monkeypatch):
        monkeypatch.setattr(gpu_gold, "gpu_current",
                            lambda: SimpleNamespace(available=False))
        cpu = FakeSource([[9.0]])
        frames = list(_auto(cpu, gpu_snow=FakeSource([[7.0]]),
                            batch=FakeSource([[2.0]])).frames(None, _spec("snow")))

        assert frames == [[9.0]] and cpu.calls == 1


class CountingBatch:
    """装配替身：记录被构造几次，frames 不产出（路由测试不经过它）。"""

    instances: list["CountingBatch"] = []

    def __init__(self, text_layers, assets, ffmpeg=None) -> None:
        self.ffmpeg = ffmpeg
        CountingBatch.instances.append(self)

    def frames(self, preset, spec):
        return iter(())


def _config(tmp_path, *, gold_batch: bool) -> AppConfig:
    return AppConfig(
        projects_dir=tmp_path / "projects",
        library_dir=tmp_path / "library",
        output_dir=tmp_path / "output",
        text_animations_file=ANIMATIONS,
        text_effects_file=EFFECTS,
        texture_root=tmp_path / "textures",
        gpu_gold_batch=gold_batch,
    )


def _make_app(tmp_path, monkeypatch, *, gold_batch: bool):
    CountingBatch.instances = []
    monkeypatch.setattr("server.api.app.GpuGoldBatchRenderer", CountingBatch)
    monkeypatch.delenv("CUT_GPU_EFFECTS", raising=False)
    return create_app(_config(tmp_path, gold_batch=gold_batch))


class TestAppAssembly:
    def test_显式关_不构造批处理_也不装GPU渲染器(self, tmp_path, monkeypatch):
        app = _make_app(tmp_path, monkeypatch, gold_batch=False)

        assert CountingBatch.instances == []
        # RowEffectBaker 自己兜底成 CPU 帧源；关键是没有构造 GPU/批处理
        assert app.state.effect_baker.renderer.name == "cpu-numpy"

    def test_默认开_构造批处理且不构造snow(self, tmp_path, monkeypatch):
        app = _make_app(tmp_path, monkeypatch, gold_batch=True)
        renderer = app.state.effect_baker.renderer

        assert isinstance(renderer, AutoEffectRenderer)
        assert len(CountingBatch.instances) == 1
        assert renderer.gpu_gold_batch is CountingBatch.instances[0]
        # 没开 CUT_GPU_EFFECTS：snow GPU 不构造，避免把仍比 CPU 慢的 snow 一起打开
        assert renderer.gpu_snow is None and renderer.gpu_gold is None

    def test_CUT_GPU_EFFECTS_开但批处理关_不构造批处理(self, tmp_path, monkeypatch):
        CountingBatch.instances = []
        monkeypatch.setattr("server.api.app.GpuGoldBatchRenderer", CountingBatch)
        monkeypatch.setenv("CUT_GPU_EFFECTS", "1")
        app = create_app(_config(tmp_path, gold_batch=False))

        assert CountingBatch.instances == []
        renderer = app.state.effect_baker.renderer
        assert renderer is not None and renderer.gpu_gold_batch is None
        assert renderer.gpu_snow is not None

    def test_无GPU环境启动不探测不报错(self, tmp_path, monkeypatch):
        """默认开之后每次启动都会构造批处理：构造必须只是保存引用，不能探测 GPU。"""
        def _no_probe():
            raise AssertionError("启动阶段不该探测 GPU")

        monkeypatch.setattr(gpu_gold, "gpu_current", _no_probe)
        monkeypatch.setattr("server.infra.render.effect_gpu_gold.gpu_current", _no_probe)
        app = _make_app(tmp_path, monkeypatch, gold_batch=True)

        renderer = app.state.effect_baker.renderer
        assert isinstance(renderer, AutoEffectRenderer)
        assert renderer.gpu_gold_batch is not None


def _preview_payload(config, assets, spec, fps, cache_dir, workdir: Path) -> Path:
    """effect_bake_worker 子进程要的 payload（和 `PreviewBakeQueue._payload` 同结构）。"""
    from dataclasses import asdict

    from server.infra.media import find_ffmpeg

    payload = {
        "catalog_path": str(config.text_effects_file),
        "texture_root": str(assets.texture_root or ""),
        "bundled_root": str(assets.bundled_root or ""),
        "fonts_dir": str(config.fonts_dir), "ffmpeg": str(find_ffmpeg()),
        "cache_dir": str(cache_dir),
        "id": spec.id, "effect_id": spec.effect_id, "text": spec.text,
        "start_frame": spec.start_frame, "end_frame": spec.end_frame,
        "anim_frames": spec.anim_frames, "canvas_w": spec.canvas_w,
        "canvas_h": spec.canvas_h, "x": spec.x, "y": spec.y,
        "ink_height": spec.ink_height, "style": asdict(spec.style),
        "highlight": [], "preview_progress": list(spec.preview_progress or ()),
        "fps_num": fps.numerator, "fps_den": fps.denominator,
    }
    path = workdir / "payload.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _real_stack():
    """真配置 + 真素材 + 真字形 + 真花字工厂：render 用例共用。"""
    from server.domain.subtitle import load_huazi_catalog
    from server.infra.render import HuaziOverlayFactory
    from server.infra.render.effect_assets import EffectAssets
    from server.infra.render.effect_chars import EffectTextLayers
    from server.infra.render.effect_params import load_effect_catalog
    from server.infra.render.effect_text import EffectTextRenderer

    config = AppConfig.load(root=ROOT, env={})
    assets = EffectAssets(config.texture_root, config.effect_assets_dir)
    huazi = HuaziOverlayFactory(load_huazi_catalog(config.huazi_styles_file),
                                config.fonts_dir, config.huazi_cache_dir,
                                texture_root=config.texture_root)
    layers = EffectTextLayers(EffectTextRenderer(config.fonts_dir), huazi)
    catalog = load_effect_catalog(config.text_effects_file)
    return config, assets, layers, catalog


def _gold_spec(anim_frames: int = 6):
    from server.domain.render.effect_models import RowEffectSpec
    from server.domain.subtitle.style import SubtitleStyle

    style = SubtitleStyle(font="特黑体", size=64, x=360, y=900, width_scale=1.08)
    return RowEffectSpec(
        id="it", effect_id="gold", text="默认文本", start_frame=0, end_frame=anim_frames + 1,
        anim_frames=anim_frames, canvas_w=720, canvas_h=1280, style=style,
        x=360, y=900, ink_height=60.0, preview_progress=(0.3, 0.7, 1.0))


def _huazi_spec(anim_frames: int = 30):
    """预览尺寸（540p）的「花字 + 金粉」行：预览队列的花字分支才会走线程。"""
    from server.domain.render.effect_models import RowEffectSpec
    from server.domain.render.overlay_models import HuaziOverlaySpec
    from server.domain.subtitle.style import SubtitleStyle

    width, height = 304, 540
    huazi = HuaziOverlaySpec(id="hz", style_id="blue_red", text="测试",
                             start_frame=0, end_frame=anim_frames + 1,
                             ink_height=60.0, x=width // 2, y=int(height * 0.7),
                             canvas_w=width, canvas_h=height)
    style = SubtitleStyle(font="特黑体", size=40, x=width // 2,
                          y=int(height * 0.7), width_scale=1.0)
    return RowEffectSpec(id="preview", effect_id="gold", text="测试", start_frame=0,
                         end_frame=anim_frames + 1, anim_frames=anim_frames,
                         canvas_w=width, canvas_h=height, style=style,
                         x=width // 2, y=int(height * 0.7), ink_height=60.0,
                         huazi=huazi)


def _frames_of(baked) -> list[np.ndarray]:
    from server.infra.render.gpu_rgba import read_rgba_png

    return [read_rgba_png(baked.frame_path(index)) for index in range(baked.frame_count)]


@pytest.mark.render
class TestRealFallback:
    def test_批处理失败时真烘焙回CPU且逐字节相同(self, tmp_path, monkeypatch):
        from server.infra.render import effect_gpu_gold
        from server.infra.render.effect_bake import RowEffectBaker
        from server.infra.render.effect_cpu import CpuNumpyRenderer
        from server.infra.render.effect_gpu_gold import GpuGoldBatchRenderer

        config, assets, layers, catalog = _real_stack()
        spec, fps = _gold_spec(), Fraction(30, 1)
        cpu_baker = RowEffectBaker(catalog, layers, assets, tmp_path / "cpu")
        batch_renderer = AutoEffectRenderer(
            CpuNumpyRenderer(layers, assets),
            gpu_gold_batch=GpuGoldBatchRenderer(layers, assets))
        batch_baker = RowEffectBaker(catalog, layers, assets, tmp_path / "batch",
                                     renderer=batch_renderer)
        monkeypatch.setattr(effect_gpu_gold, "_run_ffmpeg", lambda *args, **kwargs: False)

        cpu = cpu_baker.bake(spec, fps)
        got = batch_baker.bake(spec, fps)

        assert cpu is not None and got is not None
        assert got.frame_count == cpu.frame_count
        for index, (left, right) in enumerate(zip(_frames_of(cpu), _frames_of(got))):
            assert np.array_equal(left, right), f"第 {index} 帧和 CPU 不一致（说明没回 CPU）"
            assert float(right[:, :, 3].max()) > 0.0, f"第 {index} 帧是黑的"


@pytest.mark.render
class TestPreviewStillCpu:
    def test_预览子进程烘的帧和CPU逐字节相同(self, tmp_path):
        """预览（纯字幕行）走 effect_bake_worker 子进程，它构造 baker 时不给 renderer。

        默认开批处理只影响出片侧；这里锁「预览帧仍由 CPU 烘」——同 spec 同 progress
        下和父进程 CPU 烘焙逐字节相等。
        """
        from server.infra.render import effect_bake_worker
        from server.infra.render.effect_bake import RowEffectBaker

        config, assets, layers, catalog = _real_stack()
        spec, fps = _gold_spec(), Fraction(30, 1)
        preview_dir = tmp_path / "preview"
        payload_path = _preview_payload(config, assets, spec, fps, preview_dir, tmp_path)
        assert effect_bake_worker.main(str(payload_path)) == 0

        cpu_baker = RowEffectBaker(catalog, layers, assets, tmp_path / "cpu")
        cpu = cpu_baker.bake(spec, fps)
        baked_dirs = [folder for folder in preview_dir.iterdir()
                      if folder.is_dir() and (folder / "frames").is_dir()]
        assert cpu is not None and len(baked_dirs) == 1
        from server.infra.render.gpu_rgba import read_rgba_png

        preview_frames = sorted(baked_dirs[0].joinpath("frames").glob("frame_*.png"))
        cpu_frames = _frames_of(cpu)
        assert len(preview_frames) == len(cpu_frames)
        for index, (path, left) in enumerate(zip(preview_frames, cpu_frames)):
            assert np.array_equal(left, read_rgba_png(path)), f"预览第 {index} 帧和 CPU 不一致"


@pytest.mark.render
class TestPreviewHuaziThread:
    def test_花字特效行预览线程用CPU_帧和CPU逐字节相等(self, tmp_path):
        """默认开批处理后，花字行的预览线程也**不能**用出片的 GPU 帧源。

        预览要的是快：同一行 540p/31 帧，批处理冷烘 5.5s、CPU 2.4s
        （scripts/bench/bench_gold_preview_cost.py）。所以队列线程分支必须自带 CPU baker。
        """
        from server.infra.render.effect_bake import RowEffectBaker
        from server.infra.render.effect_cpu import CpuNumpyRenderer
        from server.infra.render.effect_gpu_gold import GpuGoldBatchRenderer

        class SpyBatch(GpuGoldBatchRenderer):
            calls = 0

            def frames(self, preset, spec):
                SpyBatch.calls += 1
                return iter(())

        config, assets, layers, catalog = _real_stack()
        spec, fps = _huazi_spec(), Fraction(30, 1)
        renderer = AutoEffectRenderer(CpuNumpyRenderer(layers, assets),
                                      gpu_gold_batch=SpyBatch(layers, assets))
        baker = RowEffectBaker(catalog, layers, assets, tmp_path / "parent",
                               renderer=renderer)
        cpu_baker = RowEffectBaker(catalog, layers, assets, tmp_path / "cpu")
        assert layers.gold_text(spec) is not None, "花字文字层画不出来，用例无意义"
        cpu = cpu_baker.bake(spec, fps)

        queue = baker.preview
        queue.request(spec, fps)
        deadline = time.time() + 180
        while queue.status(spec, fps) not in ("done", "failed") and time.time() < deadline:
            time.sleep(0.05)
        assert queue.status(spec, fps) == "done", "预览线程没烘完"
        assert SpyBatch.calls == 0, "花字特效行的预览不该走批处理"
        got = queue.cached(spec, fps)
        assert got is not None and got.frame_count == cpu.frame_count
        for index, (left, right) in enumerate(zip(_frames_of(cpu), _frames_of(got))):
            assert np.array_equal(left, right), f"预览第 {index} 帧和 CPU 不一致"
