"""素材库预筛与配镜编排的纯逻辑测试（不调模型、不碰 ffmpeg）。

这里守的是用户定下的三条：
  · 只从这个项目的专属库挑，认不准项目就不配
  · 先按原片这一镜的思路挑；库里没有同思路的，才按文案兜底
  · 同一条片子里素材不重复；一段素材片只配一条素材、入点在素材中段
"""

from server.domain.video.copy_reading import CopyReading
from server.domain.video.match import NOTE_PICK_FALLBACK, Pick
from server.domain.video.matching import match_film as _match_film
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.domain.video.retrieval import (
    PrefilterConfig,
    prefilter as _prefilter,
    project_pool,
    strategy_similarity,
    text_overlap,
)
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleProfile, StyleUnit

#: 这个文件守的是 2026-11-08 的硬边界口径（原片大类是标准答案）。
#: 3.4 之后默认值改成 soft 了，所以这里显式传 hard —— 测的是老契约，别跟着默认值漂。
HARD = PrefilterConfig(scope_mode="hard")


def prefilter(*args, **kwargs):
    if "config" not in kwargs and len(args) <= 5:
        kwargs["config"] = HARD
    return _prefilter(*args, **kwargs)


def match_film(*args, **kwargs):
    kwargs.setdefault("config", HARD)
    return _match_film(*args, **kwargs)

PROJECT = Project(id="普拉提", teacher="示例老师甲", keywords=("普拉提",),
                  teacher_categories=("示例老师甲老师动作",),
                  categories=(Category("示例老师甲老师动作", "示例老师甲演示"),
                              Category("示例老师甲老师带学员练习", "和学员一起练"),
                              Category("利益点", "身材和价格"),
                              Category("痛点", "久坐酸痛")))


def profile(asset_id: str, group: str = "利益点", *, project: str = "普拉提",
            frames: int = 90, summary: str = "",
            intents=(), content_hash: str = "") -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project=project, group=group,
                           summary=summary, intents=tuple(intents),
                           content_hash=content_hash or asset_id, frames=frames)


def unit(category: str, scene: str = "", intents=(), frames: int = 90,
         start: int = 0, text: str = "") -> StyleUnit:
    return StyleUnit(text=text, scene=scene, strategy=category,
                     intents=tuple(intents), frames=frames, start_frame=start)


def style_of(*strategies: str) -> StyleProfile:
    return StyleProfile.from_units("v01", [unit(item) for item in strategies])


class TestTextTools:
    def test_同一个思路是一分_相近的半分_同大类三成_不相干零分(self):
        assert strategy_similarity("示例老师甲老师动作", "示例老师甲老师动作") == 1.0
        assert strategy_similarity("示例老师甲老师动作", "示例老师甲老师带学员练习", PROJECT) == 0.3
        assert strategy_similarity("示例老师甲老师动作", "多宫格排版", PROJECT) == 0.0

    def test_文字重合按两个字一组算(self):
        assert text_overlap("镜子前展示身材", "镜子前展示身材曲线") > 0.5
        assert text_overlap("镜子前展示身材", "户外跑步") == 0.0


class TestProjectPool:
    def test_只留这个项目的素材(self):
        pool = project_pool([profile("a", "示例老师甲老师动作"),
                             profile("b", "示例老师甲老师动作", project="瑜伽")], "普拉提")

        assert [item.asset_id for item in pool] == ["a"]

    def test_太短的素材排掉(self):
        assert project_pool([profile("a", "示例老师甲老师动作", frames=3)], "普拉提") == []

    def test_同内容的多份只留一条(self):
        pool = project_pool([profile("a", "示例老师甲老师动作", content_hash="same"),
                             profile("b", "示例老师甲老师动作", content_hash="same")], "普拉提")

        assert [item.asset_id for item in pool] == ["a"]


class TestPrefilter:
    def test_优先筛跟原片同一思路的(self):
        unit_row = unit("利益点", "女子在镜子前展示身材曲线")
        candidates = [profile("mirror", "利益点", summary="女子对镜展示身材"),
                      profile("teacher", "示例老师甲老师动作",
                              summary="老师在瑜伽垫上演示动作")]

        got = prefilter(unit_row, "让身材更加凹凸有致", candidates,
                        style_of("利益点"), PROJECT)

        assert got.mode == "按原片思路"
        assert got.candidates[0].asset_id == "mirror"

    def test_库里没有同思路就退回按文案挑(self):
        unit_row = unit("多宫格排版", "多宫格拼接画面", intents=("课程介绍",))
        candidates = [profile("sit", "痛点",
                              summary="办公椅上演示缓解酸痛的动作",
                              intents=("久坐酸痛",)),
                      profile("run", "跑步 跳广场舞",
                              summary="户外跑步画面", intents=("运动对比",))]

        got = prefilter(unit_row, "久坐腰酸怎么办", candidates,
                        style_of("多宫格排版"), PROJECT)

        assert got.mode.startswith("文案兜底")
        assert got.candidates[0].asset_id == "sit"

    def test_认不准项目就不配(self):
        got = prefilter(unit("示例老师甲老师动作"), "文案",
                        [profile("a", "示例老师甲老师动作")], style_of("示例老师甲老师动作"), None)

        assert got.candidates == []
        assert "没认准项目" in got.mode

    def test_项目库里一条都没有要说清楚(self):
        got = prefilter(unit("示例老师甲老师动作"), "文案",
                        [profile("a", "示例老师甲老师动作", project="瑜伽")],
                        style_of("示例老师甲老师动作"), PROJECT)

        assert got.candidates == []
        assert "普拉提" in got.mode

    def test_候选数量受上限约束(self):
        candidates = [profile(f"m{index}", "利益点") for index in range(30)]

        got = prefilter(unit("利益点", "镜子前展示身材"), "身材",
                        candidates, style_of("利益点"), PROJECT,
                        PrefilterConfig(limit=5))

        assert len(got.candidates) == 5

    def test_同一个思路只从对应素材分类里挑(self):
        project = Project(
            id="普拉提",
            categories=(Category("对着手机练习", "在家对着手机或支架跟练"),
                        Category("跑步 跳广场舞", "户外跑步画面")))
        phone = profile("phone", "对着手机练习",
                        summary="在家对着手机跟练")
        run = profile("run", "跑步 跳广场舞",
                      summary="户外跑步跳广场舞")

        got = prefilter(unit("对着手机练习", "在家拿一部手机跟着练"),
                        "在家拿一部手机就可以跟着学习", [run, phone],
                        style_of("对着手机练习"), project)

        assert [item.asset_id for item in got.candidates] == ["phone"]

    def test_文案纠错目标会进候选池并优先配额(self):
        """P：原片标了户外运动，但文案在讲身材效果 —— 纠错目标必须进池且排前面。"""
        project = Project(
            id="普拉提",
            categories=(Category("户外运动", "户外跑步、跳广场舞"),
                        Category("利益点", "展示身材变化、体态")))
        candidates = [profile("run", "户外运动", summary="户外跑步画面"),
                      profile("benefit", "利益点", summary="对镜展示身材变化")]

        got = prefilter(unit("户外运动", "户外场地做普拉提"),
                        "中老年普拉提吧，等看到身材惊讶的变化", candidates,
                        style_of("户外运动"), project,
                        reading=CopyReading(intent="效果展示", categories=("利益点",)))

        assert "文案纠错" in got.mode and "利益点" in got.mode
        assert got.candidates[0].asset_id == "benefit"

    def _correction_project(self) -> Project:
        return Project(
            id="普拉提", teacher="示例老师甲", teacher_categories=("示例老师甲老师单人体式",),
            categories=(Category("素人体式", "普通学员在做动作"),
                        Category("利益点", "展示身材变化、体态"),
                        Category("示例老师甲老师单人体式", "示例老师甲本人在演示")))

    def _correction_candidates(self, benefits: int = 3) -> list:
        rows = [profile("plain1", "素人体式"), profile("plain2", "素人体式"),
                profile("plain3", "素人体式")]
        rows += [profile(f"benefit{index}", "利益点") for index in range(benefits)]
        rows += [profile(f"teacher{index}", "示例老师甲老师单人体式") for index in range(3)]
        return rows

    def test_纠错池足够时只留纠错大类(self):
        got = prefilter(unit("素人体式", "对镜展示身材"),
                        "现在的身材变化，惊艳了所有人", self._correction_candidates(),
                        style_of("素人体式"), self._correction_project(),
                        reading=CopyReading(intent="效果展示", categories=("利益点",)))

        assert got.correction[0] == "利益点"
        assert {item.group for item in got.candidates} == {"利益点"}
        assert "文案纠错" in got.mode and "纠错目标" in got.mode

    def test_纠错池不足才放宽回原片_并说清楚(self):
        got = prefilter(unit("素人体式", "对镜展示身材"), "身体舒展了",
                        self._correction_candidates(benefits=1),
                        style_of("素人体式"), self._correction_project(),
                        reading=CopyReading(intent="效果展示", categories=("利益点",)))

        groups = {item.group for item in got.candidates}
        assert "利益点" in groups and "素人体式" in groups
        assert got.candidates[0].group == "利益点"
        assert "纠错目标素材不够，允许回原片" in got.mode

    def test_老师主体纠错_候选池只留老师类(self):
        got = prefilter(unit("素人体式", "素人跟练"),
                        "跟着我练习，中老年美体普拉提吧", self._correction_candidates(),
                        style_of("素人体式"), self._correction_project(),
                        reading=CopyReading(subject="老师本人", intent="跟练方式",
                                            categories=("示例老师甲老师单人体式",)))

        assert got.correction[0] == "示例老师甲老师单人体式"
        assert {item.group for item in got.candidates} == {"示例老师甲老师单人体式"}

    def test_纠错后最终素材来自纠错大类(self):
        def chooser(text, candidates, wanted, used, hint=""):
            return [Pick(asset_id=candidates[0].asset_id)]

        script = VideoScript(asset_id="v",
                             captions=(Caption(0, 90, "现在的身材变化惊艳了所有人"),))
        got = match_film("v01", [unit("素人体式", "对镜展示身材")], script,
                         self._correction_candidates(), chooser,
                         self._correction_project(), style_of("素人体式"),
                         readings=[CopyReading(intent="效果展示",
                                               categories=("利益点",))])

        assert got.matches[0].pieces[0].asset_id.startswith("benefit")


def fake_chooser(picks: list[str]):
    def choose(script_text, candidates, wanted, used, hint=""):
        by_id = {item.asset_id for item in candidates}
        return [Pick(asset_id=asset_id) for asset_id in picks if asset_id in by_id]

    return choose


class TestMatchFilm:
    def test_一段一条素材_同片不重复_入点在素材中段(self):
        """2026-11-14 口径：一段素材片只挑一条素材；同片不重复；入点避开素材头部。"""
        units = [unit("利益点", "镜子前展示身材", start=0),
                 unit("利益点", "镜子前展示身材", start=90)]
        script = VideoScript(asset_id="v", captions=(Caption(0, 90, "第一句"),
                                                     Caption(90, 180, "第二句")))
        candidates = [profile("m1", "利益点", frames=900),
                      profile("m2", "利益点", frames=900)]

        got = match_film("v01", units, script, candidates,
                         fake_chooser(["m1", "m2"]), PROJECT, style_of("利益点"))

        assert len(got.matches) == 2
        used = [match.pieces[0].asset_id for match in got.matches]
        assert len(used) == len(set(used)), "同一条片子里素材不能重复"
        assert all(match.covered == match.frame_count for match in got.matches)
        assert all(len(match.pieces) == 1 for match in got.matches)
        at = got.matches[0].pieces[0]
        assert 4 * 30 <= at.src_in_frame <= 900 - 90, "入点要在 [4 秒, 素材长-本条时长]"

    def test_模型没挑出来就按预筛兜底_不能留空(self):
        """模型空回/回了废编号时这段也得配上 —— 没配上的段在成片里还是原片画面。"""
        got = match_film("v01", [unit("利益点", "镜子前展示身材")],
                         VideoScript(asset_id="v", captions=(Caption(0, 90, "一句话"),)),
                         [profile("m1", "利益点")], fake_chooser([]),
                         PROJECT, style_of("利益点"))

        assert got.matches[0].note == NOTE_PICK_FALLBACK
        assert got.matches[0].covered == got.matches[0].frame_count

    def test_没文案的镜头不硬配(self):
        got = match_film("v01", [unit("利益点", "镜子前展示身材")],
                         VideoScript(asset_id="v", captions=()),
                         [profile("m1", "利益点")], fake_chooser(["m1"]),
                         PROJECT, style_of("利益点"))

        assert "没读到文案" in got.matches[0].note

    def test_结果里带着走的模式_方便看出这次是思路配还是兜底(self):
        got = match_film("v01", [unit("利益点", "镜子前展示身材")],
                         VideoScript(asset_id="v", captions=(Caption(0, 90, "身材"),)),
                         [profile("m1", "利益点")], fake_chooser(["m1"]),
                         PROJECT, style_of("利益点"))

        assert got.modes == {"按原片思路": 1}
        assert got.matches[0].to_dict()["mode"] == "按原片思路"

class TestCrossFilmAvoid:
    def test_别的片子用过的素材先排掉(self):
        profiles = [profile("m1", "利益点", content_hash="h1"),
                    profile("m2", "利益点", content_hash="h2"),
                    profile("m3", "利益点", content_hash="h3"),
                    profile("m4", "利益点", content_hash="h4")]

        pool = project_pool(profiles, "普拉提", avoid={"h1", "h2"})

        assert [item.asset_id for item in pool] == ["m3", "m4"]

    def test_排完只剩一点点就放宽_不把段配死(self):
        profiles = [profile("m1", "利益点", content_hash="h1"),
                    profile("m2", "利益点", content_hash="h2")]

        got = prefilter(unit("利益点", "镜子前展示身材"), "身材", profiles,
                        style_of("利益点"), PROJECT, avoid={"h1"})

        assert "库不够" in got.mode
        assert any(item.asset_id == "m1" for item in got.candidates)

    def test_候选够就不放宽(self):
        profiles = [profile(f"m{index}", "利益点", content_hash=f"h{index}")
                    for index in range(1, 5)]

        got = prefilter(unit("利益点", "镜子前展示身材"), "身材", profiles,
                        style_of("利益点"), PROJECT, avoid={"h1"})

        assert "库不够" not in got.mode
        assert all(item.asset_id != "m1" for item in got.candidates)

    def test_被挡掉的候选里有同思路的也放宽(self):
        mirror = profile("mirror", "利益点", content_hash="h1")
        others = [profile(f"o{index}", "跑步 跳广场舞",
                          content_hash=f"o{index}")
                  for index in range(3)]
        profiles = [mirror, *others]

        got = prefilter(unit("利益点", "镜子前展示身材"), "身材", profiles,
                        style_of("利益点"), PROJECT, avoid={"h1"})

        assert "库不够" in got.mode
        assert any(item.asset_id == "mirror" for item in got.candidates)
