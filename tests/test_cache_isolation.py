"""工程/片之间的缓存必须独立：别的项目加素材、改分类，不能把本片的缓存 key 顶掉。"""

from server.api.match_cache_key import materials_fingerprint, plan_key, project_fingerprint
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.infra.video import copy_reader

PROJECT_A = Project(id="普拉提", teacher="示例老师甲", categories=(
    Category("痛点", "展示肩颈腰不舒服"),
    Category("利益点", "对镜展示身材"),
))
PROJECT_B = Project(id="瑜伽", teacher="示例老师乙", categories=(
    Category("痛点", "展示瑜伽练习的不适"),
))
#: 同一个项目，改了一条分类说明（AI 的判定标准变了，本片缓存应该作废）
PROJECT_A_EDITED = Project(id="普拉提", teacher="示例老师甲", categories=(
    Category("痛点", "新的说明：只露肩颈，不露全身"),
    Category("利益点", "对镜展示身材"),
))


def profile(asset_id: str, project: str) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, project=project, group="痛点",
                           summary=f"{project} 的画面", content_hash=f"h-{asset_id}",
                           frames=90)


def test_项目配置指纹只看这个项目自己():
    assert project_fingerprint(PROJECT_A) != project_fingerprint(PROJECT_A_EDITED)
    assert project_fingerprint(PROJECT_A) != project_fingerprint(PROJECT_B)


def test_别的项目加素材_不影响本项目的素材指纹():
    before = materials_fingerprint(
        {"a1": profile("a1", "普拉提")}, "普拉提")

    with_other_project = {
        "a1": profile("a1", "普拉提"),
        "b1": profile("b1", "瑜伽"),
        "b2": profile("b2", "瑜伽"),
    }
    assert materials_fingerprint(with_other_project, "普拉提") == before


def test_本项目加素材_本项目指纹要变():
    before = materials_fingerprint({"a1": profile("a1", "普拉提")}, "普拉提")
    after = materials_fingerprint(
        {"a1": profile("a1", "普拉提"), "a2": profile("a2", "普拉提")}, "普拉提")

    assert after != before


def _ctx(tmp_path, profiles: dict) -> dict:
    pairs = tmp_path / "broll_pairs.json"
    pairs.write_text("[]", encoding="utf-8")
    return {"digest": "source-digest", "asset_id": "源片/普拉提/a.mp4",
            "paths": {"pairs": pairs}, "profiles": profiles}


def test_别的项目加素材_不改本片计划缓存key(tmp_path):
    before = plan_key(_ctx(tmp_path, {"a1": profile("a1", "普拉提")}), PROJECT_A)
    after = plan_key(_ctx(tmp_path, {
        "a1": profile("a1", "普拉提"),
        "b1": profile("b1", "瑜伽"),
        "b2": profile("b2", "瑜伽"),
    }), PROJECT_A)

    assert before == after


def test_本片自己的输入变了_计划缓存key要变(tmp_path):
    base = _ctx(tmp_path, {"a1": profile("a1", "普拉提")})
    before = plan_key(base, PROJECT_A)

    assert plan_key(_ctx(tmp_path, {"a1": profile("a1", "普拉提"),
                                    "a2": profile("a2", "普拉提")}), PROJECT_A) != before
    assert plan_key(_ctx(tmp_path, {"a1": profile("a1", "普拉提")}), PROJECT_A_EDITED) != before
    changed_source = {**base, "digest": "另一个源片"}
    assert plan_key(changed_source, PROJECT_A) != before


def test_检测切分版本变了_计划缓存key也要变(tmp_path, monkeypatch):
    """检测缓存会因切分版本作废；计划 key 必须一起变，否则会拿旧切分的旧计划。"""
    from server.api import detection_cache

    ctx = _ctx(tmp_path, {"a1": profile("a1", "普拉提")})
    before = plan_key(ctx, PROJECT_A)

    monkeypatch.setattr(detection_cache, "SPLIT_VERSION", "下一个版本")

    assert plan_key(ctx, PROJECT_A) != before


def test_打标缓存按项目分开_交替跑不互相作废(tmp_path, monkeypatch):
    from server.infra.video import scene_label_cache

    calls: list = []

    def fake_label(key, units, project, model=None):
        calls.append(project.id)
        return [{"category": "痛点", "intents": ["动作"]} for _ in units]

    monkeypatch.setattr(scene_label_cache, "_label_units", fake_label)
    path = tmp_path / "scene_labels_cache.json"
    units = [("这句话在说肩颈", "原片这里配的是痛点画面")]

    scene_label_cache.label_units_cached("", units, PROJECT_A, path)
    scene_label_cache.label_units_cached("", units, PROJECT_B, path)
    scene_label_cache.label_units_cached("", units, PROJECT_A, path)

    # A 第二次应该命中缓存，不该再问一次模型
    assert calls == ["普拉提", "瑜伽"]


def test_文案理解缓存按项目和分类说明分开():
    assert copy_reader._entry_key("a1@digest", PROJECT_A) != \
        copy_reader._entry_key("a1@digest", PROJECT_B)
    assert copy_reader._entry_key("a1@digest", PROJECT_A) != \
        copy_reader._entry_key("a1@digest", PROJECT_A_EDITED)
