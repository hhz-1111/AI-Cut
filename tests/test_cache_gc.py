"""缓存回收测试：预算/年龄/keep/档位/危险路径/开发垃圾清单。

全部用临时 workspace，不碰真缓存、不需要 ffmpeg/GPU。盯的是"删错"和"该删没删"：
预算只删超限的、保护期和 keep 不动、apply 才落盘、危险路径拒绝、重复跑幂等。
"""

import os
import struct
import time
from pathlib import Path

import pytest

from server.infra.project import cache_budget, cache_fs, cache_junk, cache_tiers

MB = 1024 * 1024
NOW = time.time()


def make_workspace(tmp_path: Path) -> Path:
    """建一个最小 workspace：工程/素材/成片目录都在，用来证明回收不碰它们。"""
    workspace = tmp_path / "ws"
    for name in ("projects", "library", "output"):
        (workspace / name).mkdir(parents=True, exist_ok=True)
    return workspace


def write_file(path: Path, size: int, age_days: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = NOW - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def tiny_mp4(path: Path, height: int, age_days: float = 0.0,
             padding: int = 0) -> Path:
    """造假 mp4 头（ftyp + moov/trak/tkhd），够 cache_tiers 读出显示高度。"""
    tkhd = (b"\x00\x00\x00\x00" + b"\x00" * 72
            + struct.pack(">I", 304 << 16) + struct.pack(">I", height << 16))
    assert len(tkhd) == 84
    ftyp = box(b"ftyp", b"isom" + b"\x00" * 4)
    moov = box(b"moov", box(b"trak", box(b"tkhd", tkhd)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ftyp + moov + b"\x00" * padding)
    stamp = NOW - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


def names(units) -> list[str]:
    return [unit.path.name for unit in units]


class Test预算回收:
    def test_超预算只删最旧_预算内不删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        old = write_file(folder / "old.mp4", 400 * 1024, age_days=10)
        mid = write_file(folder / "mid.mp4", 400 * 1024, age_days=8)
        new = write_file(folder / "new.mp4", 400 * 1024, age_days=6)

        plan = cache_budget.plan_trim(ws, "preview_proxy", budget_mb=1, now=NOW)
        result = cache_budget.apply_trim(plan)

        # 1.2MB 超 1MB，只删最旧的一份；删多了会白白重转代理
        assert names(plan.selected) == ["old.mp4"]
        assert result.freed_mb == pytest.approx(400 * 1024 / MB)
        assert not old.exists() and mid.exists() and new.exists()

    def test_超龄的删_保护期内的不动(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        expired = write_file(folder / "expired.mp4", 10, age_days=40)
        warm = write_file(folder / "warm.mp4", 10, age_days=10)
        fresh = write_file(folder / "fresh.mp4", 10, age_days=1)

        plan = cache_budget.plan_trim(ws, "preview_proxy", now=NOW)

        assert names(plan.expired) == ["expired.mp4"]
        cache_budget.apply_trim(plan)
        assert not expired.exists() and warm.exists() and fresh.exists()

    def test_保护期内超预算也不删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        for name in ("a.mp4", "b.mp4", "c.mp4"):
            write_file(folder / name, 600 * 1024, age_days=1)

        plan = cache_budget.plan_trim(ws, "preview_proxy", budget_mb=1, now=NOW)

        # 全都 1 天前写过 → 在默认 3 天保护期内；超预算也不能动
        assert plan.total_mb > 1 and plan.selected == []

    def test_apply顺序_同档位最旧先删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        for name, age in (("d10.mp4", 10), ("d8.mp4", 8), ("d6.mp4", 6), ("d5.mp4", 5)):
            write_file(folder / name, 1 * MB, age_days=age)

        plan = cache_budget.plan_trim(ws, "preview_proxy", budget_mb=2, now=NOW)

        # 4MB 压到 2MB 要删两份：同档位下按 mtime 从旧到新，顺序必须稳定
        assert names(plan.selected) == ["d10.mp4", "d8.mp4"]
        assert [u.mtime for u in plan.selected] == sorted(u.mtime for u in plan.selected)


class Test档位优先:
    def test_先删1080p_fallback_再删低档位(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        # 三个都超过保护期；1080p 最新，但预算紧张时要先删它（最贵、用得少）
        lo = tiny_mp4(folder / "540.mp4", 540, age_days=10, padding=400 * 1024)
        mid = tiny_mp4(folder / "720.mp4", 720, age_days=8, padding=400 * 1024)
        hq = tiny_mp4(folder / "1080.mp4", 1280, age_days=5, padding=400 * 1024)

        plan = cache_budget.plan_trim(ws, "preview_proxy", budget_mb=1, now=NOW)

        assert names(plan.selected) == ["1080.mp4"]
        cache_budget.apply_trim(plan)
        assert not hq.exists() and lo.exists() and mid.exists()

    def test_档位从mp4头识别_垃圾文件算未知(self, tmp_path):
        folder = tmp_path / "cache/preview_proxy"

        assert cache_tiers.mp4_tier(tiny_mp4(folder / "540.mp4", 540)) == 0
        assert cache_tiers.mp4_tier(tiny_mp4(folder / "720.mp4", 720)) == 1
        assert cache_tiers.mp4_tier(tiny_mp4(folder / "1080.mp4", 1280)) == 2
        assert cache_tiers.mp4_tier(write_file(folder / "坏.mp4", 32)) == 0


class Test保护规则:
    def test_keep文件不删_同目录其它照样删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/preview_proxy"
        keep = write_file(folder / "using.mp4", 10, age_days=40)
        other = write_file(folder / "过期的.mp4", 10, age_days=40)

        plan = cache_budget.plan_trim(ws, "preview_proxy", keep=[keep], now=NOW)
        cache_budget.apply_trim(plan)

        assert keep.exists() and not other.exists()
        assert plan.keep_count == 1

    def test_keep是祖先目录时子条目也不删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/huazi"
        group = folder / "baked"
        write_file(group / "key1/seq.mov", 100, age_days=40)
        write_file(folder / "chars/c1.png", 100, age_days=40)

        plan = cache_budget.plan_trim(ws, "huazi", keep=[group], now=NOW)

        # keep 传的是 baked 这一整组：组内条目都算"在用"，只有 chars 下的过期文件能删
        assert names(plan.selected) == ["c1.png"]

    def test_不存在的目录返回空计划(self, tmp_path):
        ws = make_workspace(tmp_path)

        plan = cache_budget.plan_trim(ws, "huazi", now=NOW)

        assert plan.total_mb == 0 and plan.selected == []

    def test_默认预算和保护期(self):
        assert cache_budget.DEFAULT_POLICIES["preview_proxy"].budget_mb == 1024
        assert cache_budget.DEFAULT_POLICIES["effect"].budget_mb == 2048
        assert cache_budget.DEFAULT_POLICIES["huazi"].budget_mb == 1024
        assert cache_budget.DEFAULT_POLICIES["preview_proxy"].protect_days == 3


class Test删除安全:
    def test_干跑不落盘(self, tmp_path):
        ws = make_workspace(tmp_path)
        old = write_file(ws / "cache/preview_proxy/old.mp4", 10, age_days=40)

        plan = cache_budget.plan_trim(ws, "preview_proxy", now=NOW)

        assert plan.selected
        assert old.exists(), "plan_trim 只出计划，绝不能顺手删"

    def test_幂等_第二次没有可删的(self, tmp_path):
        ws = make_workspace(tmp_path)
        write_file(ws / "cache/preview_proxy/old.mp4", 700 * 1024, age_days=10)
        write_file(ws / "cache/preview_proxy/new.mp4", 700 * 1024, age_days=6)

        plan = cache_budget.plan_trim(ws, "preview_proxy", budget_mb=1, now=NOW)
        first = cache_budget.apply_trim(plan)
        again = cache_budget.apply_trim(
            cache_budget.plan_trim(ws, "preview_proxy", budget_mb=1, now=NOW))

        assert first.removed and again.removed == []

    def test_白名单外的缓存名直接拒(self, tmp_path):
        ws = make_workspace(tmp_path)

        for name in ("library", "projects", "output", "../library", "cache/preview_proxy"):
            with pytest.raises(cache_fs.CachePathError):
                cache_budget.plan_trim(ws, name, now=NOW)

    def test_伪造的缓存外条目_拒绝删除(self, tmp_path):
        ws = make_workspace(tmp_path)
        outside = write_file(ws / "library/别删.mp4", 10)
        root = cache_budget.cache_root(ws, "preview_proxy")
        plan = cache_budget.TrimPlan(
            policy=cache_budget.DEFAULT_POLICIES["preview_proxy"], root=root,
            units=[], keep_count=0,
            expired=[cache_fs.TrimUnit(outside, 10, NOW)], over_budget=[],
            total_bytes=10)

        result = cache_budget.apply_trim(plan)

        assert result.removed == [] and result.skipped
        assert outside.exists()

    def test_符号链接条目跳过(self, tmp_path):
        ws = make_workspace(tmp_path)
        outside = write_file(ws / "library/原文件.mp4", 10, age_days=40)
        link = ws / "cache/preview_proxy/link.mp4"
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(outside)
        except OSError:
            pytest.skip("这台机器建不了符号链接")

        plan = cache_budget.plan_trim(ws, "preview_proxy", now=NOW)

        assert plan.selected == []
        assert outside.exists()


class Test目录条目:
    def test_effect按整目录算大小_整目录删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/effect"
        old = write_file(folder / "key_old/seq.mov", 400 * 1024, age_days=10)
        write_file(folder / "key_old/region.json", 64, age_days=10)
        write_file(folder / "key_mid/seq.mov", 400 * 1024, age_days=8)
        write_file(folder / "key_new/seq.mov", 400 * 1024, age_days=6)
        (folder / ".preview").mkdir()

        plan = cache_budget.plan_trim(ws, "effect", budget_mb=1, now=NOW)
        cache_budget.apply_trim(plan)

        assert names(plan.units).count(".preview") == 0  # 点开头是进程临时文件，不动
        assert [u.kind for u in plan.selected] == ["dir"]
        assert not old.parent.exists() and (folder / "key_mid").exists()

    def test_huazi按子条目算_不整组删(self, tmp_path):
        ws = make_workspace(tmp_path)
        folder = ws / "cache/huazi"
        write_file(folder / "top.png", 100, age_days=40)
        write_file(folder / "baked/key1/seq.mov", 100, age_days=40)
        write_file(folder / "chars/c1.png", 100, age_days=40)
        write_file(folder / "gl/g1/manifest.json", 100, age_days=40)

        plan = cache_budget.plan_trim(ws, "huazi", now=NOW)

        # 条目是 baked/key1、chars/c1.png 这些具体对象，"baked" 这层分组目录不算条目
        assert sorted(names(plan.units)) == ["c1.png", "g1", "key1", "top.png"]
        assert all(u.path.parent != folder for u in plan.units if u.kind == "dir")


class Test开发垃圾:
    def _cache_dirs(self, ws: Path) -> None:
        cache = ws / "cache"
        for name in ("huazi", "huazi_bake3", "huazi_uvsearch", "probe4", "probe_each",
                     "thumb_probe", "unknown_dir", "style_probe", "preview_proxy", "effect"):
            (cache / name).mkdir(parents=True, exist_ok=True)
        write_file(cache / "huazi_bake3/x.bin", 100)
        write_file(cache / "probe4/y.bin", 50)
        write_file(cache / "说明.txt", 10)  # 顶层文件不是目录，不在候选里

    def test_候选是产品白名单之外的全部目录(self, tmp_path):
        ws = make_workspace(tmp_path)
        self._cache_dirs(ws)

        names_found = sorted(names(cache_junk.dev_junk_units(ws)))

        # 白名单之外全列出来（包括认不出的 unknown_dir），产品缓存一个都不能进候选
        assert names_found == ["huazi_bake3", "huazi_uvsearch", "probe4", "probe_each",
                               "thumb_probe", "unknown_dir"]
        assert not set(names_found) & set(cache_junk.PRODUCT_CACHES)

    def test_候选分类_调参残留和未知(self, tmp_path):
        ws = make_workspace(tmp_path)
        self._cache_dirs(ws)

        categories = {name: cache_junk.dev_junk_category(name)
                      for name in ("huazi_bake3", "huazi_uvsearch", "probe_each",
                                   "thumb_probe", "unknown_dir", "huazi")}

        assert categories["huazi_bake3"] == "调参残留"
        assert categories["huazi_uvsearch"] == "调参残留"
        assert categories["probe_each"] == "调参残留"
        assert categories["thumb_probe"] == "调参残留"
        assert categories["unknown_dir"] == "未知"
        assert categories["huazi"] == ""  # 产品缓存，不参与分类

    def test_产品白名单和预算白名单一致(self):
        """新增产品缓存目录时两边都要加；漏一边就会把它当垃圾列出来。"""
        assert set(cache_junk.PRODUCT_CACHES) == (
            set(cache_budget.BUDGET_CACHES) | set(cache_junk.REVIEW_CACHES))

    def test_style_probe只在报告里提示(self, tmp_path):
        ws = make_workspace(tmp_path)
        self._cache_dirs(ws)

        assert names(cache_junk.review_units(ws)) == ["style_probe"]
        cache_junk.remove_dev_junk(ws)
        assert (ws / "cache/style_probe").exists()

    def test_apply才删_产品缓存和工程素材不动(self, tmp_path):
        ws = make_workspace(tmp_path)
        self._cache_dirs(ws)
        write_file(ws / "library/素材.mp4", 10)
        write_file(ws / "projects/p1/project.json", 10)

        result = cache_junk.remove_dev_junk(ws)

        assert sorted(names(result.removed)) == [
            "huazi_bake3", "huazi_uvsearch", "probe4", "probe_each",
            "thumb_probe", "unknown_dir"]
        for keep in ("huazi", "style_probe", "preview_proxy", "effect", "说明.txt"):
            assert (ws / "cache" / keep).exists()
        assert (ws / "library/素材.mp4").exists()
        assert (ws / "projects/p1/project.json").exists()
        assert cache_junk.remove_dev_junk(ws).removed == []  # 幂等

    def test_有代码引用就拒绝删(self, tmp_path):
        repo = tmp_path / "repo"
        write_file(repo / "apps/server/use.py", 10)
        (repo / "apps/server/use.py").write_text(
            'path = root / "cache" / "probe4"\n', encoding="utf-8")
        ws = make_workspace(tmp_path)
        self._cache_dirs(ws)

        hits = cache_junk.code_reference_hits(repo, ["probe4", "huazi_bake3"])
        result = cache_junk.remove_dev_junk(ws, protect={"probe4"})

        assert hits["probe4"] and hits["huazi_bake3"] == []
        assert (ws / "cache/probe4").exists()
        assert not (ws / "cache/huazi_bake3").exists()
        assert any("代码" in reason for _, reason in result.skipped)

    def test_模块名和普通字符串不算代码引用(self, tmp_path):
        repo = tmp_path / "repo"
        write_file(repo / "apps/server/x.py", 10)
        (repo / "apps/server/x.py").write_text(
            "from .huazi_bake import HuaziBaker\nprobe = {\"probe\": 1}\n",
            encoding="utf-8")

        hits = cache_junk.code_reference_hits(repo, ["huazi_bake", "probe"])

        assert hits == {"huazi_bake": [], "probe": []}

    def test_回收工具自己的文件不算引用(self, tmp_path):
        repo = tmp_path / "repo"
        write_file(repo / "scripts/prune_caches.py", 10)
        (repo / "scripts/prune_caches.py").write_text(
            'print("cache/probe4")\n', encoding="utf-8")

        hits = cache_junk.code_reference_hits(repo, ["probe4"])

        # 回收工具自己会写"cache/probe*"这种模式说明，不能把自己算成引用
        assert hits == {"probe4": []}
