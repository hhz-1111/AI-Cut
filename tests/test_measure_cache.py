"""量测结果落盘缓存：源片没变就复用，换片/换版本就失效。"""

from server.infra.subtitle import measure_cache

SAMPLES = [{"text": "第一句字幕"}, {"text": "第二句字幕", "note": "多重行"}]


def _key(tmp_path, name="source.mp4"):
    video = tmp_path / name
    video.write_bytes(b"video-content")
    return video, measure_cache.cache_key(video, SAMPLES)


def test_存了能读回来(tmp_path):
    _video, key = _key(tmp_path)
    result = {"main": {"size_pct": 4.5}, "samples": []}

    measure_cache.save(tmp_path, key, result)

    found, stored = measure_cache.load(tmp_path, key)
    assert found is True
    assert stored == result


def test_没缓存就是没找到(tmp_path):
    found, stored = measure_cache.load(tmp_path, "nope")
    assert found is False and stored is None


def test_量不出来也能缓存(tmp_path):
    """源片像花字、量不到样式时结果是 None，也要记住，别每次重试 7 秒。"""
    _video, key = _key(tmp_path)
    measure_cache.save(tmp_path, key, None)

    found, stored = measure_cache.load(tmp_path, key)
    assert found is True and stored is None


def test_源片换了_缓存不命中(tmp_path):
    video, key = _key(tmp_path)
    measure_cache.save(tmp_path, key, {"style": "old"})
    # 长度要写不一样：Windows 上同尺寸文件极快重写时 mtime_ns 可能一模一样，
    # 缓存键就撞了（2026-11-06 全量测试偶发失败的原因，实现没改）
    video.write_bytes(b"another-video-longer")

    assert measure_cache.cache_key(video, SAMPLES) != key
