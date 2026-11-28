"""时间轴里的动画设置 → 每一行字幕 → ASS。

这条链路是纯逻辑（字幕轨道 → ASS 文本），不跑 ffmpeg。盯五件事：
  1. 整片开动画，每一行都带上
  2. 单行覆盖能盖过整片设置
  3. 预设表缺失/名字写错 → 退成不加动画 + 人话提醒；行太短 → 动画缩到整行，出片不能挂
  4. 逐字动画按字拆事件
  5. 老工程（没有 animation 字段）画面一个字不变
"""

from pathlib import Path

import pytest

from golden.timeline_fixture import convert as _convert
from golden.timeline_fixture import timeline as _timeline
from server.domain.subtitle import load_catalog

CONFIG = Path(__file__).resolve().parents[1] / "config" / "text_animations.json"


@pytest.fixture(scope="module")
def catalog():
    return load_catalog(CONFIG)


def ass_content(result) -> str:
    """施工单里的字幕文件内容（路径由 AssSpec 给出，别自己拼）。"""
    spec = result.plan.subtitles
    return (Path(spec.directory) / spec.filename).read_text(encoding="utf-8")


def animation_lines(content: str) -> list[str]:
    """带 \\t 或 \\move 的字幕事件（＝真的在做动画的行）。"""
    return [row for row in content.splitlines()
            if row.startswith("Dialogue: 1,") and ("\\t(" in row or "\\move(" in row)]


def project(**subtitles):
    """一份"字幕是重点"的时间轴；行都落在夹具默认空镜区间 [100,160) 里。"""
    base = {"enabled": True, "lines": [
        {"id": "s1", "start_frame": 100, "end_frame": 130, "text": "第一行字幕"},
        {"id": "s2", "start_frame": 130, "end_frame": 160, "text": "第二行字幕"},
    ]}
    base.update(subtitles)
    return _timeline(subtitles=base)


class TestWholeFilm:
    def test_整片开动画每行都带(self, tmp_path, catalog):
        result = _convert(project(animation={"preset": "fade_in"}), tmp_path,
                          animation_catalog=catalog)

        assert len(animation_lines(ass_content(result))) == 2

    def test_默认时长是半秒(self, tmp_path, catalog):
        result = _convert(project(animation={"preset": "fade_in"}), tmp_path,
                          animation_catalog=catalog)

        assert any("\\t(0,500," in row for row in ass_content(result).splitlines())

    def test_不给预设表就是老画面(self, tmp_path):
        result = _convert(project(animation={"preset": "fade_in"}), tmp_path)

        assert animation_lines(ass_content(result)) == []

    def test_没有动画字段的老工程画面不变(self, tmp_path, catalog):
        result = _convert(project(), tmp_path, animation_catalog=catalog)

        assert animation_lines(ass_content(result)) == []


class TestPerLineOverride:
    def test_单行覆盖盖过整片(self, tmp_path, catalog):
        subtitles = {
            "enabled": True,
            "animation": {"preset": "fade_in"},
            "lines": [
                {"id": "s1", "start_frame": 100, "end_frame": 130, "text": "第一行",
                 "animation": {"preset": "slide_up"}},
                {"id": "s2", "start_frame": 130, "end_frame": 160, "text": "第二行"},
            ],
        }
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        content = ass_content(result)
        moves = [row for row in content.splitlines() if "\\move(" in row]
        alphas = [row for row in content.splitlines() if "\\alpha&HFF&" in row]
        # 滑动按曲线拆成多段（只有一段直线会把配置里的 ease 丢成匀速）
        assert len([row for row in moves if row.endswith("第一行")]) >= 2
        assert [row for row in moves if row.endswith("第二行")] == []
        assert len(alphas) == 2         # s1 的滑动本身也带淡入 + s2 继承整片淡入

    def test_单行写none可以关掉整片动画(self, tmp_path, catalog):
        subtitles = {
            "enabled": True,
            "animation": {"preset": "fade_in"},
            "lines": [
                {"id": "s1", "start_frame": 100, "end_frame": 130, "text": "第一行",
                 "animation": {"preset": "none"}},
                {"id": "s2", "start_frame": 130, "end_frame": 160, "text": "第二行"},
            ],
        }
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        assert len(animation_lines(ass_content(result))) == 1


class TestFallbacks:
    def test_预设名字写错要说清楚(self, tmp_path, catalog):
        result = _convert(project(animation={"preset": "不存在的动画"}), tmp_path,
                          animation_catalog=catalog)

        assert any("不认识的动画预设" in text for text in result.warning_messages())
        assert animation_lines(ass_content(result)) == []

    def test_预设表缺失要提醒但不挂(self, tmp_path):
        empty = load_catalog(tmp_path / "没有这个文件.json")
        result = _convert(project(animation={"preset": "fade_in"}), tmp_path,
                          animation_catalog=empty)

        assert any("预设表没找到" in text for text in result.warning_messages())
        assert animation_lines(ass_content(result)) == []

    def test_行太短就缩到整行时长并提醒(self, tmp_path, catalog):
        """新口径：能放 1 帧就 1 帧，不断言"放不下就不加"。"""
        subtitles = {"enabled": True, "animation": {"preset": "fade_in"},
                     "lines": [{"id": "s1", "start_frame": 100, "end_frame": 108,
                                "text": "太短"}]}
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        assert any("太长" in text for text in result.warning_messages())
        assert len(animation_lines(ass_content(result))) == 1

    def test_0帧就是有预设但不播动画(self, tmp_path, catalog):
        """frames=0 合法：读得回来、面板能看到预设；但这行按静态字幕出。"""
        subtitles = {"enabled": True, "animation": {"preset": "fade_in", "frames": 0},
                     "lines": [{"id": "s1", "start_frame": 100, "end_frame": 160,
                                "text": "不动"}]}
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        assert animation_lines(ass_content(result)) == []
        assert result.warning_messages() == []


class TestPerChar:
    def test_逐字动画按字拆事件(self, tmp_path, catalog):
        subtitles = {"enabled": True, "animation": {"preset": "wave_in"},
                     "lines": [{"id": "s1", "start_frame": 100, "end_frame": 280,
                                "text": "测试"}]}
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        rows = [row for row in ass_content(result).splitlines()
                if row.startswith("Dialogue: 1,")]
        chars = [row[-1] for row in rows]
        # 每个字多段移动（按帧采样后拆折线）+ 一条保持；同一个字的事件连在一起
        assert len(rows) >= 6
        assert chars == sorted(chars, key=lambda char: 0 if char == "测" else 1)


class TestBoxWarning:
    def test_底框加动画要提醒(self, tmp_path, catalog):
        subtitles = {
            "enabled": True,
            "animation": {"preset": "fade_in"},
            "style": {"box_enabled": True},
            "lines": [{"id": "s1", "start_frame": 100, "end_frame": 160, "text": "有底框"}],
        }
        result = _convert(_timeline(subtitles=subtitles), tmp_path,
                          animation_catalog=catalog)

        assert any("底框" in text for text in result.warning_messages())
