"""画面思路打标缓存：同样输入只问一次模型，输入/版本变了要重问。

2026-11-20 补：模型整批空回时不能把"14 段全空 strategy"写进缓存（prj_989 重跑后
计划所有段 strategy='' 的根因）；全空要重试一次，两次都空不落盘，历史坏条目当未命中。
"""

import json

from server.domain.video.project import Category, Project
from server.infra.video import scene_label_cache

PROJECT = Project(id="普拉提", categories=(
    Category("素人体式", "普通学员/素人做动作"),
    Category("示例老师甲老师单人体式", "只有示例老师甲老师一个人示范")))


def _fake_labeler(calls: list):
    def label(key, units, project, model=None):
        calls.append(list(units))
        return [{"strategy": f"策略{index}", "intents": ["动作"]}
                for index, _ in enumerate(units)]
    return label


def _labels(*strategies):
    return [{"strategy": strategy, "intents": ["动作"]} for strategy in strategies]


def _fixed_labeler(calls: list, *answers):
    """第 n 次调用返回 answers[n]（不够就重复最后一个）。"""
    def label(key, units, project, model=None):
        calls.append(list(units))
        return answers[min(len(calls) - 1, len(answers) - 1)]
    return label


def _version() -> str:
    return "|".join((scene_label_cache.CACHE_VERSION,
                     scene_label_cache.PROMPT_VERSION, scene_label_cache.MODEL))


def test_same_units_hit_cache(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(scene_label_cache, "_label_units", _fake_labeler(calls))
    path = tmp_path / "scene_labels_cache.json"
    units = [("练习普拉提", "老师在垫子上演示动作"), ("身材变紧致", "对镜展示身材")]

    first = scene_label_cache.label_units_cached("", units, PROJECT, path)
    second = scene_label_cache.label_units_cached("", units, PROJECT, path)

    assert first == second
    assert len(calls) == 1


def test_units_changed_recompute(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(scene_label_cache, "_label_units", _fake_labeler(calls))
    path = tmp_path / "scene_labels_cache.json"
    scene_label_cache.label_units_cached("", [("A", "画面一")], PROJECT, path)
    scene_label_cache.label_units_cached("", [("A", "画面二")], PROJECT, path)
    assert len(calls) == 2


def test_order_matters(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(scene_label_cache, "_label_units", _fake_labeler(calls))
    path = tmp_path / "scene_labels_cache.json"
    scene_label_cache.label_units_cached("", [("A", "一"), ("B", "二")], PROJECT, path)
    scene_label_cache.label_units_cached("", [("B", "二"), ("A", "一")], PROJECT, path)
    assert len(calls) == 2


def test_prompt_version_change_invalidates(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(scene_label_cache, "_label_units", _fake_labeler(calls))
    monkeypatch.setattr(scene_label_cache, "PROMPT_VERSION", "1")
    path = tmp_path / "scene_labels_cache.json"
    units = [("A", "一")]
    scene_label_cache.label_units_cached("", units, PROJECT, path)
    monkeypatch.setattr(scene_label_cache, "PROMPT_VERSION", "2")
    scene_label_cache.label_units_cached("", units, PROJECT, path)
    assert len(calls) == 2


def test_corrupt_cache_recomputes(tmp_path, monkeypatch):
    calls: list = []
    monkeypatch.setattr(scene_label_cache, "_label_units", _fake_labeler(calls))
    path = tmp_path / "scene_labels_cache.json"
    path.write_text("{not json", encoding="utf-8")
    result = scene_label_cache.label_units_cached("", [("A", "一")], PROJECT, path)
    assert result and len(calls) == 1


class TestEmptyLabels:
    """模型整批空回：不能把空标签固化进缓存。"""

    def test_全空重试一次_第二次有效就保存(self, tmp_path, monkeypatch):
        calls: list = []
        units = [("A", "一"), ("B", "二")]
        monkeypatch.setattr(scene_label_cache, "_label_units", _fixed_labeler(
            calls, _labels("", ""), _labels("素人体式", "示例老师甲老师单人体式")))
        path = tmp_path / "scene_labels_cache.json"

        result = scene_label_cache.label_units_cached("", units, PROJECT, path)

        assert len(calls) == 2
        assert [item["strategy"] for item in result] == ["素人体式", "示例老师甲老师单人体式"]
        assert path.is_file()
        again = scene_label_cache.label_units_cached("", units, PROJECT, path)
        assert again == result and len(calls) == 2

    def test_两次都全空_不写缓存下次还会重打(self, tmp_path, monkeypatch):
        calls: list = []
        units = [("A", "一")]
        monkeypatch.setattr(scene_label_cache, "_label_units",
                            _fixed_labeler(calls, _labels(""), _labels("")))
        path = tmp_path / "scene_labels_cache.json"

        result = scene_label_cache.label_units_cached("", units, PROJECT, path)

        assert len(calls) == 2
        assert [item["strategy"] for item in result] == [""]
        assert not path.is_file(), "全空结果不能落盘"
        scene_label_cache.label_units_cached("", units, PROJECT, path)
        assert len(calls) == 4, "上次全空下次要继续重打（两次）"

    def test_历史全空缓存当未命中_重算并覆盖(self, tmp_path, monkeypatch):
        units = [("A", "一")]
        digest = scene_label_cache._digest(
            units, scene_label_cache.category_signature(PROJECT))
        path = tmp_path / "scene_labels_cache.json"
        path.write_text(json.dumps({"version": _version(),
                                    "items": {digest: _labels("")}},
                                   ensure_ascii=False), encoding="utf-8")
        calls: list = []
        monkeypatch.setattr(scene_label_cache, "_label_units",
                            _fixed_labeler(calls, _labels("素人体式")))

        result = scene_label_cache.label_units_cached("", units, PROJECT, path)

        assert len(calls) == 1
        assert result[0]["strategy"] == "素人体式"
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["items"][digest][0]["strategy"] == "素人体式"

    def test_部分空是正常情况_直接保存不重试(self, tmp_path, monkeypatch):
        calls: list = []
        units = [("A", "一"), ("B", "二")]
        monkeypatch.setattr(scene_label_cache, "_label_units",
                            _fixed_labeler(calls, _labels("", "素人体式")))
        path = tmp_path / "scene_labels_cache.json"

        result = scene_label_cache.label_units_cached("", units, PROJECT, path)

        assert len(calls) == 1
        assert [item["strategy"] for item in result] == ["", "素人体式"]
        assert path.is_file()
        scene_label_cache.label_units_cached("", units, PROJECT, path)
        assert len(calls) == 1
