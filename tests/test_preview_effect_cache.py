"""预览 effects_of 查询缓存（Step 2）的测试。

覆盖：键一致性（同 spec 稳定 / key_of 变⇒键变 / 只有 id 变不算变化）、各类变化 must miss、
只缓存"就绪"结果、文件被删/过期失效、素材命名空间变化清表、LRU 上限、并发、异常降级、
开关关闭时行为不变（默认已开，`CUT_PREVIEW_QUERY_CACHE=0` 关）。
"""

import json
import threading
import time
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from server.api import preview_effect_cache as pec
from server.api import preview_effects
from server.api.preview_effects import _remember, effects_of
from server.domain.render.effect_models import RowEffectSpec
from server.domain.subtitle import SubtitleStyle
from server.infra.render.effect_assets import EffectAssets
from server.infra.render.effect_bake import RowEffectBaker
from server.infra.render.effect_params import load_effect_catalog

CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_effects.json"
CANVAS = (304, 540)
#: 预览按工程帧率烘焙（2026-11-14 起不再固定 30）；测试里挑一个常见工程帧率。
RATE = Fraction(30, 1)


# ---------- 真实烘焙器（不烘，只借 key_of/catalog/assets） ----------

def _real_baker(tmp_path) -> RowEffectBaker:
    catalog = load_effect_catalog(CONFIG)
    return RowEffectBaker(catalog, None, EffectAssets(None, None), tmp_path / "cache")


def _spec(effect: str = "snow", text: str = "冰雪测试", **overrides) -> RowEffectSpec:
    fields = dict(id="fx_1", effect_id=effect, text=text, start_frame=0, end_frame=30,
                  anim_frames=10, canvas_w=CANVAS[0], canvas_h=CANVAS[1],
                  style=SubtitleStyle(size=60.0), x=100, y=400, ink_height=30.0)
    fields.update(overrides)
    return RowEffectSpec(**fields)


def _key(cache, baker, spec, *, canvas=CANVAS, quality=540, gl=True, fps=RATE,
         project_fps=None):
    return cache.key_for(baker, spec, canvas, quality, gl, fps, project_fps=project_fps)


# ---------- 键一致性 ----------

def test_same_spec_gives_same_key(tmp_path):
    cache, baker = pec.PreviewEffectCache(), _real_baker(tmp_path)
    spec = _spec()
    other = pec.PreviewEffectCache()
    assert _key(cache, baker, spec) == _key(other, baker, spec)


def test_id_only_change_does_not_miss(tmp_path):
    """id 只是行标签，key_of 不看它；指纹也不该因为它单独变化。"""
    cache, baker = pec.PreviewEffectCache(), _real_baker(tmp_path)
    preset = baker.catalog.get("snow")
    first = _spec(id="fx_1")
    second = _spec(id="fx_9")
    assert baker.key_of(first, preset, RATE) == baker.key_of(second, preset, RATE)
    assert _key(cache, baker, first) == _key(cache, baker, second)


def test_key_of_change_implies_fingerprint_change(tmp_path):
    """性质断言：任何 key_of 的输入变了，缓存键都必须变（否则会返回旧结果）。"""
    cache, baker = pec.PreviewEffectCache(), _real_baker(tmp_path)
    preset = baker.catalog.get("snow")
    base = _spec()
    variants = [
        _spec(text="换了文字"),
        _spec(style=SubtitleStyle(size=72.0)),
        _spec(anim_frames=20),
        _spec(x=120),
        _spec(ink_height=31.0),
        _spec(canvas_w=202),
        _spec(highlight=({"start": 0, "end": 1, "color": "#FFFFFF"},)),
        _spec(preview_progress=(0.1, 0.5)),
    ]
    base_key_of = baker.key_of(base, preset, RATE)
    base_cache_key = _key(cache, baker, base)
    for variant in variants:
        assert baker.key_of(variant, preset, RATE) != base_key_of
        assert _key(cache, baker, variant) != base_cache_key


def test_fps_quality_gl_and_canvas_are_part_of_key(tmp_path):
    cache, baker = pec.PreviewEffectCache(), _real_baker(tmp_path)
    spec = _spec()
    base = _key(cache, baker, spec)
    assert _key(cache, baker, spec, fps=Fraction(25, 1)) != base
    assert _key(cache, baker, spec, quality=720) != base
    assert _key(cache, baker, spec, gl=False) != base
    assert _key(cache, baker, spec, canvas=(202, 360)) != base
    # 返回的 start_sec/end_sec 按工程 fps 换算：25fps 和 30fps 工程不能共用条目
    assert _key(cache, baker, spec, project_fps=Fraction(25, 1)) != base


# ---------- 缓存条目寿命 / 失效 ----------

def _make_paths(tmp_path: Path):
    still = tmp_path / "still.png"
    last = tmp_path / "frames" / "frame_0002.png"
    last.parent.mkdir(parents=True, exist_ok=True)
    still.write_bytes(b"x")
    last.write_bytes(b"x")
    return [still, last]


def test_hit_returns_copy_and_missing_file_evicts(tmp_path):
    cache = pec.PreviewEffectCache()
    paths = _make_paths(tmp_path)
    item = {"effect": "snow", "image_url": "/x"}
    assert cache.put("k", item, paths) is True
    hit = cache.get("k")
    assert hit == item and hit is not item
    hit["effect"] = "改坏了"
    assert cache.get("k")["effect"] == "snow"
    paths[0].unlink()
    assert cache.get("k") is None
    assert cache.stats()["entries"] == 0


def test_expired_entry_misses(tmp_path):
    cache = pec.PreviewEffectCache(ttl_sec=0.0)
    paths = _make_paths(tmp_path)
    assert cache.put("k", {"a": 1}, paths) is True
    time.sleep(0.001)
    assert cache.get("k") is None


def test_assets_namespace_change_clears_entries(tmp_path):
    cache = pec.PreviewEffectCache(assets_ttl_sec=0.0)
    baker = _real_baker(tmp_path)
    paths = _make_paths(tmp_path)
    token = {"digest": "v1"}
    class FakeAssets:
        def digest(self, preset):
            return token["digest"]
    baker.assets = FakeAssets()
    first = _key(cache, baker, _spec())
    assert cache.put(first, {"a": 1}, paths) is True
    token["digest"] = "v2"
    second = _key(cache, baker, _spec())
    assert second != first
    assert cache.stats()["entries"] == 0
    assert cache.stats()["clears"] >= 1


def test_lru_eviction(tmp_path):
    cache = pec.PreviewEffectCache(max_entries=2)
    paths = _make_paths(tmp_path)
    for name in ("a", "b", "c"):
        assert cache.put(name, {"n": name}, paths) is True
    stats = cache.stats()
    assert stats["entries"] == 2 and stats["evictions"] == 1
    assert cache.get("a") is None  # 最旧的被淘汰


def test_concurrent_access_is_safe(tmp_path):
    cache = pec.PreviewEffectCache()
    paths = _make_paths(tmp_path)
    cache.put("k", {"a": 1}, paths)
    errors = []

    def work():
        try:
            for _ in range(200):
                cache.get("k")
                cache.put("k", {"a": 1}, paths)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert cache.stats()["hits"] > 0


# ---------- 异常降级 / 开关 ----------

def test_exceptions_are_swallowed(tmp_path):
    cache = pec.PreviewEffectCache()
    class BrokenBaker:
        class catalog:
            @staticmethod
            def get(effect_id):
                raise RuntimeError("参数表坏了")
        assets = None
    assert cache.key_for(BrokenBaker(), _spec(), CANVAS, 540, True, RATE) is None
    assert cache.put(None, {}, []) is False
    assert cache.get(("不存在的键",)) is None


def test_cache_for_respects_flag():
    off = SimpleNamespace(config=SimpleNamespace(preview_query_cache=False))
    assert pec.cache_for(off) is None
    on = SimpleNamespace(config=SimpleNamespace(preview_query_cache=True))
    first, second = pec.cache_for(on), pec.cache_for(on)
    assert isinstance(first, pec.PreviewEffectCache)
    assert first is second


# ---------- "只缓存就绪结果" 规则 ----------

class _FakeCache:
    def __init__(self):
        self.calls = []

    def put(self, key, item, paths):
        self.calls.append((key, item, paths))
        return True


class _FakeBaked:
    key = "a1b2c3d4e5f60718"
    frame_count = 3

    def __init__(self, folder: Path):
        self.folder = folder
        self.still_path = folder / "still.png"

    def frame_path(self, index: int) -> Path:
        return self.folder / "frames" / f"frame_{index:04d}.png"

    def materialize(self) -> None:
        self.still_path.parent.mkdir(parents=True, exist_ok=True)
        self.still_path.write_bytes(b"x")
        self.frame_path(self.frame_count - 1).parent.mkdir(parents=True, exist_ok=True)
        self.frame_path(self.frame_count - 1).write_bytes(b"x")


def _remember_args(tmp_path, gl_item, gl_waiting, gl, effect="snow"):
    folder = tmp_path / "cache" / "abc"
    baked = _FakeBaked(folder)
    baker = SimpleNamespace(cache_dir=tmp_path / "cache")
    spec = _spec(effect=effect)
    return _FakeCache(), baker, spec, baked, gl_item, gl_waiting, gl


def test_remember_skips_unready_gl(tmp_path):
    cache, baker, spec, baked, *_ = _remember_args(tmp_path, None, True, True)
    _remember(cache, "k", spec, baked, {"a": 1}, None, True, baker, True)
    assert cache.calls == []
    _remember(cache, "k", spec, baked, {"a": 1}, {"key": "k2"}, False, baker, True)
    assert len(cache.calls) == 1


def test_remember_skips_snow_without_gl_material(tmp_path):
    cache, baker, spec, baked, *_ = _remember_args(tmp_path, None, False, True)
    _remember(cache, "k", spec, baked, {"a": 1}, None, False, baker, True)
    assert cache.calls == []          # snow 的 GL 材料失败：不缓存，下一轮还能重试


def test_remember_caches_non_gl_and_gold(tmp_path):
    cache, baker, spec, baked, *_ = _remember_args(tmp_path, None, False, False)
    _remember(cache, "k", spec, baked, {"a": 1}, None, False, baker, False)
    assert len(cache.calls) == 1
    gold = _spec(effect="gold")
    _remember(cache, "k", gold, baked, {"a": 1}, None, False, baker, True)
    assert len(cache.calls) == 2      # gold 不支持 GL，本来就没有 gl 块


# ---------- effects_of 集成（假烘焙器，gl=False） ----------

class _FakePreview:
    def __init__(self, folder: Path):
        self.done = False
        self.status_calls = 0
        self.requests = 0
        self.folder = folder

    def status(self, spec, fps):
        self.status_calls += 1
        return "done" if self.done else "new"

    def cached(self, spec, fps):
        return _FakeBaked(self.folder) if self.done else None

    def request(self, spec, fps):
        self.requests += 1


class _FakePreset:
    id = "snow"

    def digest(self):
        return "params-v1"


class _FakeCatalog:
    def get(self, effect_id):
        return _FakePreset()


class _FakeAssets:
    def digest(self, preset):
        return "assets-v1"


class _FakeBaker:
    def __init__(self, folder: Path = Path(".")):
        self.catalog = _FakeCatalog()
        self.assets = _FakeAssets()
        self.preview = _FakePreview(folder)
        self.cache_dir = folder

    def available(self):
        return True

    def missing_assets(self, preset):
        return []


def _effects_state():
    return SimpleNamespace(effect_baker=_FakeBaker(),
                           config=SimpleNamespace(preview_query_cache=True))


def test_effects_of_pending_not_cached_then_ready(tmp_path, monkeypatch):
    baker = _FakeBaker(tmp_path / "bake")
    state = SimpleNamespace(effect_baker=baker,
                            config=SimpleNamespace(preview_query_cache=True))
    monkeypatch.setattr(preview_effects, "row_effect_specs_of",
                        lambda lines, style, canvas: [_spec()])
    calls = []
    first = effects_of(state, [], None, CANVAS, Fraction(30, 1), calls)
    assert first["effects"] == []
    assert baker.preview.requests == 1
    assert state._preview_effect_cache.stats()["entries"] == 0  # pending 不缓存
    baker.preview.done = True
    _FakeBaked(baker.preview.folder).materialize()
    second = effects_of(state, [], None, CANVAS, Fraction(30, 1), calls)
    assert len(second["effects"]) == 1
    assert state._preview_effect_cache.stats()["entries"] == 1
    status_before = baker.preview.status_calls
    third = effects_of(state, [], None, CANVAS, Fraction(30, 1), calls)
    assert len(third["effects"]) == 1
    assert third["effects"] == second["effects"]
    assert baker.preview.status_calls == status_before  # 命中缓存：没再查 status


def test_effects_of_text_change_misses(tmp_path, monkeypatch):
    baker = _FakeBaker(tmp_path / "bake")
    baker.preview.done = True
    _FakeBaked(baker.preview.folder).materialize()
    state = SimpleNamespace(effect_baker=baker,
                            config=SimpleNamespace(preview_query_cache=True))
    specs = {"current": _spec()}
    monkeypatch.setattr(preview_effects, "row_effect_specs_of",
                        lambda lines, style, canvas: [specs["current"]])
    effects_of(state, [], None, CANVAS, Fraction(30, 1), [])
    before = baker.preview.status_calls
    specs["current"] = _spec(text="换了文字")
    effects_of(state, [], None, CANVAS, Fraction(30, 1), [])
    assert baker.preview.status_calls > before


def test_预览查询缓存默认开_环境变量可关():
    from server.infra.config import AppConfig

    assert AppConfig.load(env={}).preview_query_cache is True
    assert AppConfig.load(env={"CUT_PREVIEW_QUERY_CACHE": "0"}).preview_query_cache is False
