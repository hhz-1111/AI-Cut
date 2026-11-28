"""量化打分的纯逻辑测试：分怎么算、硬伤怎么扣、比较是不是稳定。

不碰模型、不碰 ffmpeg。真报告可以用 scripts/score_matching.py 跑一遍看结果。
"""

from server.domain.video.match import Piece, SegmentMatch
from server.domain.video.matching import FilmMatch
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.domain.video.score import (
    score_film,
    score_match,
    summarize,
    style_overlap,
    worst_segments,
)
from server.domain.video.style import StyleProfile, StyleUnit

PROJECT = Project(id="普拉提", teacher="示例老师甲",
                  categories=(Category("老师动作", "老师演示"),
                              Category("利益点", "身材展示")))


def unit(strategy: str, scene: str, start: int = 0, frames: int = 90) -> StyleUnit:
    return StyleUnit(text="", scene=scene, strategy=strategy, intents=("动作教学",),
                     frames=frames, start_frame=start)


def profile(asset_id: str = "m1", *, strategy: str = "老师动作",
            project: str = "普拉提", group: str = "老师动作",
            summary: str = "老师在瑜伽垫上演示动作", frames: int = 120) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project=project, group=group,
                           summary=summary, intents=("动作教学",), frames=frames,
                           content_hash=asset_id)


def match(start: int = 0, end: int = 90, asset_id: str = "m1", *, covered: int = 90,
          mode: str = "按原片思路", strategy: str = "老师动作") -> SegmentMatch:
    piece = Piece(start_frame=start, end_frame=start + covered, asset_id=asset_id)
    return SegmentMatch(start_frame=start, end_frame=end, script_text="动作教学",
                        pieces=(piece,), mode=mode, strategy=strategy)


def style_of(*strategies: str) -> StyleProfile:
    return StyleProfile.from_units("v", [unit(item, "画面") for item in strategies])


def film_with(*matches: SegmentMatch) -> FilmMatch:
    return FilmMatch(film="v", project="普拉提", matches=tuple(matches))


STYLE = style_of("老师动作")


class TestScoreMatch:
    def test_对得上原片思路和文案_分就高(self):
        got = score_match(match(), unit("老师动作", "老师在瑜伽垫上演示动作"),
                          {"m1": profile()}, PROJECT, STYLE)

        assert got.constraints == ()
        assert got.reference > 0.7
        assert got.copy > 0
        assert got.score > 70

    def test_没配上素材是零分并说明原因(self):
        empty = SegmentMatch(start_frame=0, end_frame=90, script_text="文案")

        got = score_match(empty, unit("老师动作", "演示动作"), {}, PROJECT, STYLE)

        assert got.score == 0
        assert "没配上素材" in got.constraints

    def test_没铺满要算硬伤(self):
        got = score_match(match(covered=40), unit("老师动作", "演示动作"),
                          {"m1": profile()}, PROJECT, STYLE)

        assert "没铺满" in got.constraints
        assert got.score < score_match(match(), unit("老师动作", "演示动作"),
                                       {"m1": profile()}, PROJECT, STYLE).score

    def test_串项目要算硬伤(self):
        got = score_match(match(), unit("老师动作", "演示动作"),
                          {"m1": profile(project="瑜伽")}, PROJECT, STYLE)

        assert any("串项目" in issue for issue in got.constraints)

    def test_素材没画像要算硬伤(self):
        got = score_match(match(), unit("老师动作", "演示动作"), {}, PROJECT, STYLE)

        assert any("没画像" in issue for issue in got.constraints)

    def test_原片这一段没标准答案要提示(self):
        got = score_match(match(), None, {"m1": profile()}, PROJECT, STYLE)

        assert any("没有标准答案" in issue for issue in got.constraints)


class TestStyleOverlap:
    def test_用上剪辑人惯用的思路就得满分(self):
        original = style_of("老师动作", "老师动作")
        picks = (match(), match(start=90))

        assert style_overlap(picks, {"m1": profile()}, original) == 1.0

    def test_完全没用惯用思路就是零分(self):
        original = style_of("对镜展示身材", "对镜展示身材")
        picks = (match(),)

        assert style_overlap(picks, {"m1": profile()}, original) == 0.0

    def test_原片没有标签时不惩罚(self):
        assert style_overlap((match(),), {"m1": profile()}, StyleProfile(film="空")) == 1.0


class TestScoreFilm:
    def test_风格一致比风格不对分高(self):
        good = score_film(film_with(match()), [unit("老师动作", "演示动作")],
                          {"m1": profile()}, style_of("老师动作"), PROJECT)
        bad = score_film(film_with(match()), [unit("老师动作", "演示动作")],
                         {"m1": profile()}, style_of("对镜展示身材"), PROJECT)

        assert good.style > bad.style
        assert good.total > bad.total

    def test_有硬伤总分打折而不是归零(self):
        clean = score_film(film_with(match()), [unit("老师动作", "演示动作")],
                           {"m1": profile()}, style_of("老师动作"), PROJECT)
        broken = score_film(film_with(match(covered=40)),
                            [unit("老师动作", "演示动作")],
                            {"m1": profile()}, style_of("老师动作"), PROJECT)

        assert broken.constraints
        assert broken.total < clean.total
        assert broken.total > 0

    def test_同一素材重复用会计数(self):
        got = score_film(film_with(match(), match(start=90)),
                         [unit("老师动作", "演示动作", start=0),
                          unit("老师动作", "演示动作", start=90)],
                         {"m1": profile()}, style_of("老师动作"), PROJECT)

        assert got.reuse_count == 1

    def test_每片最差的段排前面(self):
        good = match()
        bad = match(start=90, covered=30)
        got = score_film(film_with(good, bad),
                         [unit("老师动作", "演示动作", start=0),
                          unit("老师动作", "演示动作", start=90)],
                         {"m1": profile()}, style_of("老师动作"), PROJECT)

        assert worst_segments(got, 1)[0].start_frame == 90


class TestReport:
    def test_整体分按段数加权(self):
        long_film = score_film(film_with(match(end=90)),
                               [unit("老师动作", "演示动作")],
                               {"m1": profile()}, style_of("老师动作"), PROJECT)
        short_film = score_film(FilmMatch(film="短", project="普拉提", matches=(
            SegmentMatch(start_frame=0, end_frame=10, script_text="x"),)),
            [], {}, StyleProfile(film="短"), PROJECT)

        report = summarize([long_film, short_film])

        assert report.total_segments == 2
        assert report.overall > short_film.total


class TestReportRoundtrip:
    def test_报告写出去能读回来(self):
        original = match()
        restored = SegmentMatch.from_dict(original.to_dict())

        assert restored == original

    def test_片子结果能从报告列表还原(self):
        film = FilmMatch.from_list("v", "普拉提", [match().to_dict()])

        assert film.film == "v"
        assert film.matches[0].pieces[0].asset_id == "m1"
