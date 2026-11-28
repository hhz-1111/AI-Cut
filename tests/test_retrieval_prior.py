"""原片大类优先 + 子分类参与排序 + 文案纠错（方案 §3.3）。

守的四条：
  · 候选池只留原片大类的 scope（含子分类），不跨用途；
  · 子分类有 hint 时同子类排前面；
  · 文案纠错白名单命中才把目标大类并进来；
  · 原片大类未知（旧词表）才退回按文案兜底。
"""

from server.domain.video.copy_reading import CopyReading
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.domain.video.retrieval import (
    PrefilterConfig,
    prefilter as _prefilter,
    strategy_similarity,
)
from server.domain.video.style import StyleProfile, StyleUnit

#: 这里守的是 2026-11-08 的硬边界口径（原片大类决定候选池）。
#: 3.4 之后默认值改成 soft 了，所以显式传 hard —— 测老契约，别跟着默认值漂。
HARD = PrefilterConfig(scope_mode="hard")


def prefilter(*args, **kwargs):
    kwargs.setdefault("config", HARD)
    return _prefilter(*args, **kwargs)


def project() -> Project:
    return Project(
        id="普拉提", teacher="示例老师甲", teachers=("示例老师甲",), keywords=("普拉提",),
        teacher_categories=("示例老师甲老师单人体式",),
        categories=(
            Category("利益点", "身材/价格", children=(
                Category("腰腹"), Category("手臂"))),
            Category("痛点", "久坐酸痛", children=(
                Category("肩颈酸痛"),)),
            Category("示例老师甲老师单人体式", "示例老师甲本人在演示"),
            Category("助教老师", "助教带练"),
        ))


def profile(asset_id: str, group: str, summary: str = "", intents=()) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group=group, summary=summary,
                           intents=tuple(intents), content_hash=asset_id, frames=90)


def unit(strategy: str, text: str = "", scene: str = "", intents=()) -> StyleUnit:
    return StyleUnit(text=text, scene=scene, strategy=strategy,
                     intents=tuple(intents), frames=90, start_frame=0)


def style_of(*strategies: str) -> StyleProfile:
    return StyleProfile.from_units("v1", [unit(item) for item in strategies])


def test_候选池只留原片大类的父子类():
    candidates = [profile("waist", "利益点/腰腹", summary="对镜展示腰腹"),
                  profile("arm", "利益点/手臂", summary="展示手臂"),
                  profile("pain", "痛点/肩颈酸痛", summary="按肩颈"),
                  profile("teacher", "示例老师甲老师单人体式")]
    got = prefilter(unit("利益点", "腰腹", "对镜展示"), "腰腹的肉",
                    candidates, style_of("利益点"), project())
    groups = [item.group for item in got.candidates]
    assert groups and all(group.startswith("利益点") for group in groups)
    assert got.candidates[0].asset_id == "waist"


def test_子类hint让同子类排前面():
    candidates = [profile("arm", "利益点/手臂", summary="手臂动作"),
                  profile("waist", "利益点/腰腹", summary="腰腹展示")]
    got = prefilter(unit("利益点", "展示身材", "对镜展示"), "身材变化",
                    candidates, style_of("利益点"), project(), hint="利益点/腰腹")
    assert got.candidates[0].asset_id == "waist"
    assert got.hint == "利益点/腰腹"


def test_文案纠错命中才并进目标大类():
    candidates = [profile("teacher", "示例老师甲老师单人体式"),
                  profile("staff", "助教老师", summary="助教带练")]
    reading = CopyReading(subject="学员/助教", intent="学员见证")
    got = prefilter(unit("示例老师甲老师单人体式", "演示动作"), "助教老师带练",
                    candidates, style_of("示例老师甲老师单人体式"), project(),
                    reading=reading)
    assert got.correction[0] == "助教老师"
    assert "文案纠错" in got.mode
    assert {item.group for item in got.candidates} == {"示例老师甲老师单人体式", "助教老师"}


def test_普通文案不纠错_候选池只有原片大类():
    candidates = [profile("teacher", "示例老师甲老师单人体式"),
                  profile("staff", "助教老师")]
    reading = CopyReading(subject="老师本人", intent="动作教学")
    got = prefilter(unit("示例老师甲老师单人体式"), "跟着我练",
                    candidates, style_of("示例老师甲老师单人体式"), project(),
                    reading=reading)
    assert got.correction == ("", "")
    assert [item.group for item in got.candidates] == ["示例老师甲老师单人体式"]


def test_原片大类未知时退回文案兜底():
    candidates = [profile("waist", "利益点/腰腹", summary="腰腹展示")]
    got = prefilter(unit("老师本人示范", "旧词表"), "腰腹的肉",
                    candidates, style_of("利益点"), project())
    assert got.mode.startswith("文案兜底")
    assert [item.asset_id for item in got.candidates] == ["waist"]


def test_子类兄弟相似度高于大类族():
    assert strategy_similarity("利益点/腰腹", "利益点/手臂", project()) == 0.9
    assert strategy_similarity("利益点", "痛点", project()) < 0.9


def test_原片大类本身没素材时按同大类族兜底():
    # 原片标"痛点"，但库里只有"利益点/腰腹"：same_family 兜底，候选不为空
    candidates = [profile("waist", "利益点/腰腹", summary="腰腹展示")]
    got = prefilter(unit("痛点"), "腰腹的肉", candidates, style_of("痛点"), project())
    assert got.mode
    assert got.candidates


def test_不跨项目():
    candidates = [profile("yoga", "利益点/腰腹")]
    candidates[0] = MaterialProfile(asset_id="yoga", filename="yoga.mp4",
                                    project="瑜伽", group="利益点/腰腹",
                                    content_hash="yoga", frames=90)
    got = prefilter(unit("利益点"), "腰腹", candidates, style_of("利益点"), project())
    assert got.candidates == []


def test_原片画面写着户外就允许户外素材():
    candidates = [profile("run", "户外运动", summary="女子在户外跑步")]
    got = prefilter(unit("户外运动", "", "一位老年女士在户外石板路上走路演示动作"),
                    "不是靠运动量", candidates, style_of("户外运动"), project())
    assert [item.asset_id for item in got.candidates] == ["run"]


def test_原片和文案都没提跑步_跑步素材不许用():
    candidates = [profile("run", "户外运动", summary="女子在户外跑步")]
    got = prefilter(unit("利益点", "", "对镜展示身材"), "身材紧致",
                    candidates, style_of("利益点"), project())
    assert got.candidates == []


def test_两人场景_原片大类是素人时不会配到单人老师():
    two_person = Project(id="普拉提", categories=(
        Category("示例老师甲老师单人体式", "老师一个人演示"),
        Category("素人体式", "两位学员一起练")))
    candidates = [profile("single", "示例老师甲老师单人体式", summary="老师一个人做动作"),
                  profile("pair", "素人体式", summary="两位女性一起做动作")]
    got = prefilter(unit("素人体式", "", "两人在瑜伽垫上一起做动作"),
                    "简单轻柔的动作", candidates, style_of("素人体式"), two_person)
    assert [item.asset_id for item in got.candidates] == ["pair"]
