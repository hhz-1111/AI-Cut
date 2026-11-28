"""素材库进程内索引：find_entry 不再每次全库扫描，库变了要重建。

2026-11-22 性能 4.3 第 5 项：素材 200+ 条时，每个详情/换素材接口都先
`LocalLibrary.scan()` 全库扫一遍再线性找 entry —— 列表之外最贵的一步。
索引缓存只服务"按 asset_id 找一条"，列表接口仍然自己全扫，保证看到最新探测结果。
"""

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from server.api.library_pages import entry_at, find_entry
from server.domain.render.assets import AssetNotFound
from server.infra.media import LocalLibrary, cached_library, scan_cache

A = "普拉提/利益点/a"
B = "普拉提/利益点/b"


def build_library(root):
    folder = root / "普拉提" / "利益点"
    folder.mkdir(parents=True)
    for name in ("a", "b"):
        (folder / f"{name}.mp4").write_bytes(b"x")
    return root


def state_of(root):
    return SimpleNamespace(config=SimpleNamespace(library_dir=root))


@pytest.fixture(autouse=True)
def clean_cache():
    scan_cache.clear()
    yield
    scan_cache.clear()


class TestIndexHit:
    def test_命中后复用同一份扫描结果(self, tmp_path):
        root = build_library(tmp_path / "library")

        first = cached_library(root)
        second = cached_library(root)

        assert second is first, "指纹没变就该直接复用，不再扫盘"
        assert first.keys() == [A, B]

    def test_find_entry_走索引并且结果和全量扫描一致(self, tmp_path):
        root = build_library(tmp_path / "library")
        state = state_of(root)

        entry = find_entry(state, A)

        assert entry.asset_id == A
        assert entry.filename == "a.mp4"
        assert entry.project == "普拉提"
        assert entry.category == "利益点"
        assert entry.path.is_file()

    def test_只改文件内容不触发重扫(self, tmp_path):
        """id→路径没变，重扫没必要；列表接口自己全扫，探测结果仍是最新的。"""
        root = build_library(tmp_path / "library")
        first = cached_library(root)

        (root / "普拉提" / "利益点" / "a.mp4").write_bytes(b"content-changed")

        assert cached_library(root) is first

    def test_不同库根互不影响(self, tmp_path):
        root_a = build_library(tmp_path / "lib_a")
        root_b = tmp_path / "lib_b"
        (root_b / "瑜伽").mkdir(parents=True)
        (root_b / "瑜伽" / "c.mp4").write_bytes(b"x")

        lib_a = cached_library(root_a)
        lib_b = cached_library(root_b)

        assert lib_a is not lib_b
        assert lib_a.keys() == [A, B]
        assert lib_b.keys() == ["瑜伽/c"]


class TestRebuild:
    def test_新增文件后重建_新id马上能查到(self, tmp_path):
        root = build_library(tmp_path / "library")
        before = cached_library(root)

        (root / "普拉提" / "利益点" / "c.mp4").write_bytes(b"x")
        after = cached_library(root)

        assert after is not before
        assert "普拉提/利益点/c" in after.keys()
        assert find_entry(state_of(root), "普拉提/利益点/c").filename == "c.mp4"

    def test_删除文件后重建_老id按原行为报找不到(self, tmp_path):
        root = build_library(tmp_path / "library")
        cached_library(root)
        (root / "普拉提" / "利益点" / "a.mp4").unlink()

        after = cached_library(root)

        assert A not in after.keys()
        with pytest.raises(AssetNotFound):
            after.entry_of(A)
        with pytest.raises(HTTPException) as exc:
            find_entry(state_of(root), A)
        assert exc.value.status_code == 404

    def test_改名后重建_新名字生效老名字失效(self, tmp_path):
        root = build_library(tmp_path / "library")
        cached_library(root)
        os.replace(root / "普拉提" / "利益点" / "a.mp4",
                   root / "普拉提" / "利益点" / "renamed.mp4")

        after = cached_library(root)

        assert "普拉提/利益点/renamed" in after.keys()
        assert A not in after.keys()
        assert find_entry(state_of(root), "普拉提/利益点/renamed").asset_id \
            == "普拉提/利益点/renamed"
        with pytest.raises(HTTPException):
            find_entry(state_of(root), A)

    def test_manifest_改了也重建(self, tmp_path):
        root = build_library(tmp_path / "library")
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"alias": "普拉提/利益点/a.mp4"}),
                            encoding="utf-8")
        first = cached_library(root)
        assert first.path_of("alias").endswith("a.mp4")

        time.sleep(0.01)  # 让 manifest 的 mtime 确实变（文件系统时间分辨率）
        manifest.write_text(json.dumps({"alias": "普拉提/利益点/b.mp4"}),
                            encoding="utf-8")
        second = cached_library(root)

        assert second is not first
        assert second.path_of("alias").endswith("b.mp4")

    def test_上传完立刻按路径找得到(self, tmp_path):
        """entry_at 是上传后认 id 用的：新文件马上要能查到，不能拿旧缓存糊弄。"""
        root = build_library(tmp_path / "library")
        state = state_of(root)
        cached_library(root)  # 先暖一份旧缓存

        target = root / "普拉提" / "利益点" / "uploaded.mp4"
        target.write_bytes(b"x")

        entry = entry_at(state, target)

        assert entry is not None
        assert entry.asset_id == "普拉提/利益点/uploaded"
        assert entry_at(state, root / "普拉提" / "利益点" / "不存在.mp4") is None


    def test_指纹看不出来时_找不到会全扫一次兜底(self, tmp_path, monkeypatch):
        """网络盘/时钟异常可能让目录指纹看起来没变；真找不到时必须兜底重扫。"""
        root = build_library(tmp_path / "library")
        stale = lambda root, manifest: ("stale",)  # noqa: E731
        monkeypatch.setattr(scan_cache, "signature_of", stale)
        monkeypatch.setattr("server.infra.media.library.signature_of", stale)
        cached_library(root)  # 缓存里存的是过期指纹

        (root / "普拉提" / "利益点" / "late.mp4").write_bytes(b"x")

        entry = find_entry(state_of(root), "普拉提/利益点/late")

        assert entry.filename == "late.mp4"

    def test_兜底重扫后找不到仍然是404(self, tmp_path, monkeypatch):
        root = build_library(tmp_path / "library")
        stale = lambda root, manifest: ("stale",)  # noqa: E731
        monkeypatch.setattr(scan_cache, "signature_of", stale)
        monkeypatch.setattr("server.infra.media.library.signature_of", stale)
        cached_library(root)

        with pytest.raises(HTTPException) as exc:
            find_entry(state_of(root), "普拉提/利益点/真没有")

        assert exc.value.status_code == 404


class TestSameBehaviour:
    def test_找不到时和原接口一致(self, tmp_path):
        root = build_library(tmp_path / "library")
        library = LocalLibrary.scan(root)

        with pytest.raises(AssetNotFound):
            library.entry_of("普拉提/利益点/没有这条")
        with pytest.raises(HTTPException) as exc:
            find_entry(state_of(root), "普拉提/利益点/没有这条")

        assert exc.value.status_code == 404
        assert "找不到" in exc.value.detail

    def test_大小写照旧不认(self, tmp_path):
        """老 entry_of 是精确比较 asset_id；索引不能顺手改成大小写不敏感。"""
        root = build_library(tmp_path / "library")
        library = LocalLibrary.scan(root)

        with pytest.raises(AssetNotFound):
            library.entry_of("普拉提/利益点/A")
        with pytest.raises(HTTPException) as exc:
            find_entry(state_of(root), "普拉提/利益点/A")

        assert exc.value.status_code == 404

    def test_公开接口和排序不变(self, tmp_path):
        root = build_library(tmp_path / "library")

        cached = cached_library(root)
        fresh = LocalLibrary.scan(root)

        assert cached.keys() == fresh.keys()
        assert cached.entries() == fresh.entries()
        assert [item.asset_id for item in cached.entries()] == sorted(
            [item.asset_id for item in fresh.entries()])
        assert cached.path_of(A) == fresh.path_of(A)
        assert cached.name_of(A) == fresh.name_of(A)
        assert cached.has(A) is True

    def test_entries_返回的是副本_改不动内部状态(self, tmp_path):
        root = build_library(tmp_path / "library")
        library = cached_library(root)

        library.entries().clear()

        assert len(library.entries()) == 2


class TestThreadSafety:
    def test_并发查询结果一致(self, tmp_path):
        root = build_library(tmp_path / "library")
        expected = cached_library(root).entry_of(A)

        def hit(_index):
            return cached_library(root).entry_of(A)

        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(hit, range(200)))

        assert all(row == expected for row in rows)

    def test_边写边读不会崩_最后能看到新文件(self, tmp_path):
        root = build_library(tmp_path / "library")
        state = state_of(root)
        stop = threading.Event()
        errors: list[Exception] = []

        def reader():
            try:
                while not stop.is_set():
                    find_entry(state, A)
                    cached_library(root).keys()
            except Exception as exc:  # noqa: BLE001 —— 线程里的异常要带回主线程断言
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads:
            thread.start()
        try:
            for index in range(20):
                (root / "普拉提" / "利益点" / f"new{index}.mp4").write_bytes(b"x")
                time.sleep(0.001)
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=5)

        assert not errors
        keys = cached_library(root).keys()
        assert "普拉提/利益点/new0" in keys
        assert "普拉提/利益点/new19" in keys
