from fractions import Fraction

from server.domain.timeline.models import Broll, AudioTrack, SubtitleLine, Timeline
from server.domain.timeline.validator import TimelineValidator

FPS = Fraction(30, 1)


def make_broll(broll_id="br_1", start=100, end=200, asset_id="ast_a"):
    return Broll(
        id=broll_id,
        start_frame=start,
        end_frame=end,
        asset={"asset_id": asset_id} if asset_id else {},
    )


def make_timeline(brolls=None, sub_lines=None, duration=5400):
    return Timeline(
        project_id="prj_test",
        fps=FPS,
        duration_frames=duration,
        brolls=brolls or [],
        subtitles={"lines": sub_lines or []},
    )


def codes(result):
    return [i.code for i in result.issues]


class TestBroll:
    def test_区间长度(self):
        assert make_broll(start=100, end=250).frame_count == 150

    def test_半开区间_终点那一帧不算被盖(self):
        broll = make_broll(start=100, end=200)
        assert broll.covers(100) is True
        assert broll.covers(199) is True
        assert broll.covers(200) is False

    def test_首尾相接不算重叠(self):
        left = make_broll("br_1", 100, 200)
        right = make_broll("br_2", 200, 300)
        assert left.overlaps(right) is False

    def test_真的压在一起才算重叠(self):
        left = make_broll("br_1", 100, 200)
        right = make_broll("br_2", 199, 300)
        assert left.overlaps(right) is True

    def test_存回来读出来不丢东西(self):
        original = make_broll("br_9", 375, 540)
        original.semantics = {"category": "利益点", "reason": "命中「立减」"}
        original.fit = {"mode": "cover_crop"}
        restored = Broll.from_dict(original.to_dict())
        assert restored.to_dict() == original.to_dict()


class TestTimelineAccessors:
    def test_找到盖住这一帧的空镜(self):
        timeline = make_timeline([make_broll("br_1", 100, 200), make_broll("br_2", 300, 400)])
        assert timeline.broll_at(150).id == "br_1"
        assert timeline.broll_at(350).id == "br_2"
        assert timeline.broll_at(250) is None

    def test_空镜占比(self):
        timeline = make_timeline([make_broll("br_1", 0, 540)], duration=5400)
        assert timeline.covered_ratio() == 0.1

    def test_按时长排好序(self):
        timeline = make_timeline([make_broll("br_b", 500, 600), make_broll("br_a", 100, 200)])
        assert [b.id for b in timeline.brolls_sorted()] == ["br_a", "br_b"]


class TestValidatorBroll:
    def test_干净的时间轴通过(self):
        result = TimelineValidator().validate(make_timeline([make_broll(start=100, end=200)]))
        assert result.passed is True
        assert result.summary() == "时间轴没问题"

    def test_超出视频时长(self):
        timeline = make_timeline([make_broll(start=5300, end=5500)], duration=5400)
        assert "BROLL_OUT_OF_RANGE" in codes(TimelineValidator().validate(timeline))

    def test_区间太短(self):
        timeline = make_timeline([make_broll(start=100, end=103)])
        assert "BROLL_TOO_SHORT" in codes(TimelineValidator().validate(timeline))

    def test_没挂素材(self):
        timeline = make_timeline([make_broll(start=100, end=200, asset_id=None)])
        assert "BROLL_NO_ASSET" in codes(TimelineValidator().validate(timeline))

    def test_区间压在一起(self):
        timeline = make_timeline([make_broll("a", 100, 300), make_broll("b", 250, 400)])
        result = TimelineValidator().validate(timeline)
        assert "BROLL_OVERLAP" in codes(result)
        assert "重叠 50 帧" in result.errors[0].message

    def test_首尾相接不报错(self):
        timeline = make_timeline([make_broll("a", 100, 200), make_broll("b", 200, 300)])
        assert TimelineValidator().validate(timeline).passed is True

    def test_报错信息带编号且说人话(self):
        timeline = make_timeline([make_broll("br_x", 5300, 5500)], duration=5400)
        message = TimelineValidator().validate(timeline).errors[0].message
        assert "第 1 个空镜" in message
        assert "br_x" in message
        assert "超出" in message


class TestValidatorSubtitle:
    def test_正常字幕通过(self):
        line = {"id": "s1", "start_frame": 0, "end_frame": 60, "text": "今天价格很划算"}
        result = TimelineValidator().validate(make_timeline(sub_lines=[line]))
        assert result.passed is True

    def test_起止时间反了(self):
        line = {"id": "s1", "start_frame": 60, "end_frame": 30, "text": "错了"}
        assert "SUB_BAD_RANGE" in codes(TimelineValidator().validate(make_timeline(sub_lines=[line])))

    def test_超出视频时长(self):
        line = {"id": "s1", "start_frame": 5300, "end_frame": 5500, "text": "越界"}
        assert "SUB_OUT_OF_RANGE" in codes(TimelineValidator().validate(make_timeline(sub_lines=[line])))

    def test_字太多给提醒不拦截(self):
        line = {"id": "s1", "start_frame": 0, "end_frame": 90,
                "text": "这句话实在是太长了观众一行根本读不完要拆开"}
        result = TimelineValidator().validate(make_timeline(sub_lines=[line]))
        assert result.passed is True
        assert "SUB_TOO_LONG" in codes(result)

    def test_读太快给提醒(self):
        line = {"id": "s1", "start_frame": 0, "end_frame": 15,
                "text": "十二个字挤在半秒里"}
        assert "SUB_TOO_FAST" in codes(TimelineValidator().validate(make_timeline(sub_lines=[line])))


class TestValidatorBasics:
    def test_空时间轴报错(self):
        timeline = Timeline(project_id="p", fps=FPS, duration_frames=0)
        assert "EMPTY_TIMELINE" in codes(TimelineValidator().validate(timeline))

    def test_阈值可以外置调整(self):
        from server.domain.timeline.validator import ValidationConfig

        loose = TimelineValidator(ValidationConfig(min_broll_frames=2))
        timeline = make_timeline([make_broll(start=100, end=103)])
        assert loose.validate(timeline).passed is True

        strict = TimelineValidator(ValidationConfig(min_broll_frames=30))
        assert strict.validate(timeline).passed is False


class TestAudioTrack:
    def test_只有bgm才谈得上闪避(self):
        bgm = AudioTrack(id="a1", kind="bgm", asset_id="x", start_frame=0, end_frame=100,
                         ducking={"enabled": True})
        sfx = AudioTrack(id="a2", kind="sfx", asset_id="y", start_frame=0, end_frame=100,
                         ducking={"enabled": True})
        assert bgm.wants_ducking() is True
        assert sfx.wants_ducking() is False

    def test_存回来读出来不丢东西(self):
        track = AudioTrack(id="a1", kind="bgm", asset_id="x", start_frame=0, end_frame=5400,
                           gain_db=-18.0, loop=True, fade_in_frames=45)
        assert AudioTrack.from_dict(track.to_dict()).to_dict() == track.to_dict()


class TestSubtitleLine:
    def test_有字级时间才做逐字动画(self):
        line = SubtitleLine(id="s1", start_frame=0, end_frame=60, text="测试")
        assert line.has_char_times() is False
        line.char_times = [{"ch": "测", "f": 0}]
        assert line.has_char_times() is True
