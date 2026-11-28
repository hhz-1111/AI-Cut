"""配镜并发：滚动窗口问模型、再按真实已用素材重挑，段序和"同一素材只用一次"不变。"""

from server.domain.video import matching
from server.domain.video.match import (
    NOTE_NO_CANDIDATES,
    NOTE_PICK_FALLBACK,
    Pick,
    match_segment,
)
from server.domain.video.matching import match_film
from server.domain.video.materials import MaterialProfile
from server.domain.video.project import Category, Project
from server.domain.video.script import Caption, VideoScript
from server.domain.video.style import StyleProfile, StyleUnit

PROJECT = Project(id="普拉提",
                  categories=(Category("利益点", "身材和价格"),))
UNIT_FRAMES = 90


def profile(asset_id: str, frames: int = UNIT_FRAMES) -> MaterialProfile:
    return MaterialProfile(asset_id=asset_id, filename=f"{asset_id}.mp4",
                           project="普拉提", group="利益点",
                           summary="对镜展示身材", content_hash=f"h-{asset_id}",
                           frames=frames)


def units(count: int) -> list[StyleUnit]:
    return [StyleUnit(scene="对镜展示身材", strategy="利益点",
                      frames=UNIT_FRAMES, start_frame=index * UNIT_FRAMES)
            for index in range(count)]


def script_of(count: int) -> VideoScript:
    return VideoScript(asset_id="v", captions=tuple(
        Caption(index * UNIT_FRAMES, (index + 1) * UNIT_FRAMES, f"第{index}句")
        for index in range(count)))


def style_of(count: int) -> StyleProfile:
    return StyleProfile.from_units("v", units(count))


def chooser_of(picks: list[str], seen: list | None = None):
    """假 chooser：不管 used 是什么，永远返回同一份名单（专门考并发重挑）。"""
    def choose(script_text, candidates, wanted, used, hint=""):
        if seen is not None:
            seen.append((script_text, dict(used or {})))
        return [Pick(asset_id=asset_id) for asset_id in picks]

    return choose


def run(count: int, profiles, chooser, on_unit=None):
    return match_film("v01", units(count), script_of(count), profiles, chooser,
                      PROJECT, style_of(count), on_unit=on_unit)


def test_段序不变且每段都铺满():
    profiles = [profile(f"m{index}") for index in range(1, 11)]

    got = run(6, profiles, chooser_of(["m1"]))

    assert [match.start_frame for match in got.matches] == [index * 90 for index in range(6)]
    assert all(match.covered == match.frame_count for match in got.matches)


def test_同一个素材全片只用一次():
    """模型每段都挑同一条：重挑时要换成本片还没用过的候选，不能反复上同一条。"""
    profiles = [profile(f"m{index}") for index in range(1, 11)]

    got = run(6, profiles, chooser_of(["m1"]))

    used = [piece.asset_id for match in got.matches for piece in match.pieces]
    assert len(used) == len(set(used))


def test_模型没挑出来就按预筛兜底_不能留空():
    profiles = [profile(f"m{index}") for index in range(1, 4)]

    got = run(2, profiles, chooser_of([]))

    assert all(match.note == NOTE_PICK_FALLBACK for match in got.matches)
    assert all(match.covered == match.frame_count for match in got.matches)


def test_模型回了不存在的素材也算没挑出来():
    profiles = [profile(f"m{index}") for index in range(1, 4)]

    got = run(1, profiles, chooser_of(["根本不存在的素材"]))

    assert got.matches[0].note == NOTE_PICK_FALLBACK
    assert got.matches[0].covered == got.matches[0].frame_count


def test_串行和并发对不依赖used的用例结果一致(monkeypatch):
    """模型不理会"已用过"时，滚动并发和逐段串行应该配出一模一样的结果。"""
    profiles = [profile(f"m{index}") for index in range(1, 11)]
    concurrent = run(6, profiles, chooser_of(["m1", "m2"]))

    monkeypatch.setattr(matching, "CHOOSE_WORKERS", 1)
    serial = run(6, profiles, chooser_of(["m1", "m2"]))

    assert serial.matches == concurrent.matches


def test_并发问时传的是当时已落定的已用快照():
    """滚动并发：第一段看到空表；排到后面的段能看到前面已经用掉的素材。"""
    seen: list[tuple[str, dict]] = []
    profiles = [profile(f"m{index}") for index in range(1, 21)]

    run(12, profiles, chooser_of(["m1"], seen))

    assert seen[0][1] == {}, "第一段必须看到空表"
    assert len(seen[-1][1]) > 0, "后面的段应该能看到前面已用掉的素材"


def test_没有任何候选时直接说清楚_不白问模型():
    seen: list[tuple[str, dict]] = []

    got = match_film("v01", units(1), script_of(1), [], chooser_of(["m1"], seen),
                     PROJECT, style_of(1))

    assert got.matches[0].note == NOTE_NO_CANDIDATES
    assert seen == []
    assert got.matches[0].pieces == ()


def test_进度还是逐段回调():
    profiles = [profile(f"m{index}") for index in range(1, 11)]
    progress: list[tuple[int, int]] = []

    run(5, profiles, chooser_of(["m1"]),
        on_unit=lambda done, total: progress.append((done, total)))

    assert progress == [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)]


class TestMatchSegment:
    """单段配镜（串行入口）的兜底口径跟并发编排保持一致。"""

    def test_模型没挑出来也按预筛兜底铺满(self):
        got = match_segment(0, 90, "一句话", [profile("m1")], chooser_of([]))

        assert got.note == NOTE_PICK_FALLBACK
        assert got.covered == got.frame_count

    def test_没有候选就直说没有(self):
        got = match_segment(0, 90, "一句话", [], chooser_of([]))

        assert got.note == NOTE_NO_CANDIDATES
        assert got.pieces == ()
