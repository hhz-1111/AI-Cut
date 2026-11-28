"""分镜计划：原片空镜按镜头边界切段、每段标出用了哪类素材。"""

from server.domain.video.brolls import BrollInterval, Shot
from server.domain.video.detector import DetectionResult
from server.domain.video.match import Piece, SegmentMatch
from server.domain.video.matching import FilmMatch
from server.domain.video.materials import MaterialProfile
from server.domain.video.plan import (
    build_plan,
    units_from_detection,
    with_labels,
)
from server.domain.video.project import Category, Project


PROJECT = Project(
    id="普拉提", teacher="示例老师甲",
    categories=(Category("示例老师甲老师带学员练习", "带学员"),
                Category("利益点", "身材")))


def detection() -> DetectionResult:
    return DetectionResult(
        total_frames=300, total_shots=2, talking_shots=0,
        replaceable=[BrollInterval(start_frame=100, end_frame=250,
                                   confidence=0.95, shots=2, reasons=[])],
        shots=(Shot(start_frame=100, end_frame=130),
               Shot(start_frame=130, end_frame=250)),
        kinds=("做动作", "做动作"), scenes=("原片第一镜", "原片第二镜"))


def profile(asset_id: str, group: str = "示例老师甲老师带学员练习") -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group=group,                            summary="画面", frames=200, content_hash=asset_id)


def match(start: int, end: int, asset_id: str = "m1") -> SegmentMatch:
    return SegmentMatch(start_frame=start, end_frame=end, script_text="文案",
                        pieces=(Piece(start_frame=start, end_frame=end,
                                      asset_id=asset_id),),
                        mode="按原片思路", strategy="示例老师甲老师带学员练习")


class TestUnits:
    def test_按原片镜头边界切段(self):
        units = units_from_detection(detection())

        assert [(item.start_frame, item.end_frame) for item in units] == [
            (100, 130), (130, 250)]
        assert [item.scene for item in units] == ["原片第一镜", "原片第二镜"]

    def test_没有镜头信息就一个区间一段_不猜(self):
        result = DetectionResult(
            total_frames=300, total_shots=0, talking_shots=0,
            replaceable=[BrollInterval(start_frame=100, end_frame=250,
                                       confidence=0.95, shots=1, reasons=[])])

        units = units_from_detection(result)

        assert [(item.start_frame, item.end_frame) for item in units] == [(100, 250)]

    def test_把模型标签贴回单元(self):
        units = units_from_detection(detection())
        labeled = with_labels(units, [{"strategy": "老师带学员", "intents": ["动作教学"]},
                                      {"strategy": "对镜展示身材", "intents": ["身材变化"]}])

        assert labeled[0].strategy == "老师带学员"
        assert labeled[1].intents == ("身材变化",)

    def test_标签条数对不上就原样返回_不硬贴(self):
        units = units_from_detection(detection())

        assert with_labels(units, []) == units


class TestBuildPlan:
    def test_每段带出分类名(self):
        film = FilmMatch(film="v01", project="普拉提",
                         matches=(match(100, 130, "m1"), match(130, 250, "m2")))
        profiles = {"m1": profile("m1"), "m2": profile("m2", "利益点")}

        plan = build_plan(film, PROJECT, detection(), units_from_detection(detection()),
                          profiles, fps=30.0)
        data = plan.to_dict()

        assert data["project"] == "普拉提"
        assert data["segments"][0]["category_short"] == "示例老师甲老师带学员练习"
        assert data["segments"][1]["category_short"] == "利益点"
        assert data["segments"][0]["start_sec"] == round(100 / 30, 2)
        assert data["segments"][0]["pieces"][0]["filename"] == "m1.mp4"

    def test_一段里多片素材取帧数最多的分类(self):
        pieces = (Piece(start_frame=100, end_frame=120, asset_id="m1"),
                  Piece(start_frame=120, end_frame=130, asset_id="m2"))
        film = FilmMatch(film="v01", project="普拉提", matches=(
            SegmentMatch(start_frame=100, end_frame=130, script_text="文案",
                         pieces=pieces),))
        profiles = {"m1": profile("m1"), "m2": profile("m2", "利益点")}

        plan = build_plan(film, PROJECT, detection(), units_from_detection(detection()),
                          profiles, fps=30.0)

        assert plan.segments[0].category_short == "示例老师甲老师带学员练习"

    def test_没画像的素材不炸_分类留空(self):
        film = FilmMatch(film="v01", project="普拉提",
                         matches=(match(100, 130, "missing"),))

        plan = build_plan(film, PROJECT, detection(), units_from_detection(detection()),
                          {}, fps=30.0)

        assert plan.segments[0].pieces[0].filename == "missing"
        assert plan.segments[0].category_short == ""
