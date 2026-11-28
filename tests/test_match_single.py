"""配镜口径（2026-11-20）：一段素材片一条素材、入点随机可复现、
**优先模型第 1 名**（第 1 名用过再按名单顺序取下一个未用）、同片不重复。
"""

from server.domain.video.match import (
    MATCH_RULE_VERSION,
    NOTE_PICK_FALLBACK,
    NOTE_REUSE,
    Pick,
    in_point,
    match_segment,
    pick_index,
    pick_one,
    seed_for,
    single_piece,
)
from server.domain.video.materials import MaterialProfile
from server.domain.video.matching import match_film
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleProfile, StyleUnit

FPS = 30.0
PROJECT = Project(id="普拉提", categories=(Category("利益点", "身材变化"),))


def profile(asset_id: str, frames: int = 900) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group="利益点", frames=frames,
                           fps="30", content_hash=asset_id)


def unit(start: int = 0, frames: int = 90, category: str = "利益点") -> StyleUnit:
    return StyleUnit(scene="对镜展示身材", strategy=category,
                     frames=frames, start_frame=start)


def script_of(count: int, frames: int = 90) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(index * frames, (index + 1) * frames, f"第{index}句")
        for index in range(count)))


def chooser_of(picks: list[str]):
    def choose(script_text, candidates, wanted, used, hint=""):
        return [Pick(asset_id=asset_id) for asset_id in picks]

    return choose


def style_of(count: int = 1) -> StyleProfile:
    return StyleProfile.from_units("v01", [unit() for _ in range(count)])


class TestInPoint:
    def test_同种子结果可复现_入点落在素材中段(self):
        material = profile("m1")

        first = in_point(material, 3.0, seed_for("v01", 0), FPS)
        again = in_point(material, 3.0, seed_for("v01", 0), FPS)

        assert first == again, "重渲染必须拿到同一个入点"
        assert 4 * 30 <= first <= 900 - 90

    def test_不同段起点能拿到不同入点(self):
        material = profile("m1")

        values = {in_point(material, 3.0, seed_for("v01", start), FPS)
                  for start in range(0, 900, 90)}

        assert len(values) > 1, "所有段都从同一帧开播就等于没随机"

    def test_素材不够长就从0开始(self):
        assert in_point(profile("short", frames=120), 3.0, 7, FPS) == 0


class TestPick:
    def test_优先模型第1名_不再前三随机(self):
        picks = [Pick(f"m{index}") for index in range(1, 7)]
        candidates = [profile(f"m{index}") for index in range(1, 7)]

        first = pick_one(picks, candidates, {}, 123)
        again = pick_one(picks, candidates, {}, 123)

        assert first[0].asset_id == "m1", "模型第 1 名可用就直接用，不再随机到第 2/3 名"
        assert again[0].asset_id == first[0].asset_id
        assert first[1] == ""

    def test_第1名用过就按名单顺序取下一个未用的(self):
        picks = [Pick("m3"), Pick("m1"), Pick("m2")]
        candidates = [profile("m1"), profile("m2"), profile("m3")]

        chosen, note = pick_one(picks, candidates, {"m3": 1, "m1": 1}, 5)

        assert chosen.asset_id == "m2", "按模型名单顺序，不是按候选 id 顺序"
        assert note == ""

    def test_用过的不再挑(self):
        picks = [Pick("m1"), Pick("m2")]
        candidates = [profile("m1"), profile("m2")]

        chosen, note = pick_one(picks, candidates, {"m1": 1}, 5)

        assert chosen.asset_id == "m2"
        assert note == ""

    def test_模型名单全用过就从没用的候选里补(self):
        picks = [Pick("m1")]
        candidates = [profile("m1"), profile("m2"), profile("m3")]

        chosen, _ = pick_one(picks, candidates, {"m1": 1}, 5)

        assert chosen.asset_id == "m2", "兜底取预筛顺序的第一条，不再随机"

    def test_全片素材都用完才复用_并说明原因(self):
        picks = [Pick("m1")]
        candidates = [profile("m1")]

        chosen, note = pick_one(picks, candidates, {"m1": 2}, 5)

        assert chosen.asset_id == "m1"
        assert note == NOTE_REUSE

    def test_模型没挑出可用素材时给兜底说明(self):
        chosen, note = pick_one([Pick("不存在")], [profile("m1")], {}, 5)

        assert chosen.asset_id == "m1"
        assert note == NOTE_PICK_FALLBACK

    def test_pick_index_单候选恒为0(self):
        assert pick_index(1, 999) == 0


class TestSinglePiece:
    def test_一段只出一条素材_盖满整段(self):
        piece = single_piece(90, 180, profile("m1"), seed_for("v01", 90), FPS)

        assert (piece.start_frame, piece.end_frame) == (90, 180)
        assert piece.frame_count == 90

    def test_串行入口直接取模型第1名(self):
        got = match_segment(0, 90, "一句话", [profile("m1"), profile("m2")],
                            chooser_of(["m2", "m1"]), seed=3, fps=FPS)

        assert len(got.pieces) == 1
        assert got.covered == got.frame_count
        assert got.pieces[0].asset_id == "m2", "名单第 1 名是 m2，就该配 m2"


class TestMatchFilm:
    def test_每段一条素材且同片不重复(self):
        profiles = [profile(f"m{index}") for index in range(1, 7)]

        got = match_film("v01", [unit(index * 90) for index in range(4)],
                         script_of(4), profiles, chooser_of(["m1", "m2", "m3"]),
                         PROJECT, style_of(4))

        assert len(got.matches) == 4
        assert all(len(match.pieces) == 1 for match in got.matches)
        used = [match.pieces[0].asset_id for match in got.matches]
        assert len(used) == len(set(used))
        # 每段名单都是 m1/m2/m3：依次取第 1 名未用的；第 4 段名单全用过，按预筛顺序取 m4
        assert used == ["m1", "m2", "m3", "m4"]
        assert all(match.covered == match.frame_count for match in got.matches)

    def test_同样的输入跑两遍结果完全一样(self):
        profiles = [profile(f"m{index}") for index in range(1, 7)]
        units = [unit(index * 90) for index in range(3)]

        first = match_film("v01", units, script_of(3), profiles,
                           chooser_of(["m1", "m2", "m3"]), PROJECT, style_of(3))
        second = match_film("v01", units, script_of(3), profiles,
                            chooser_of(["m1", "m2", "m3"]), PROJECT, style_of(3))

        assert first.matches == second.matches


def test_配镜规则版本存在():
    assert MATCH_RULE_VERSION
