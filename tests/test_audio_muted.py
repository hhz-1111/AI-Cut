"""原声静音（base.audio_muted）要能导出生效。

前端在时间轴 JSON 里写 `base.audio_muted = true`，表示"成片不要原声，BGM 照混"。
base 是原样透传的 dict，多这个字段不该让模型报错；施工单那边把它翻成 has_audio=False
就够了 —— 音频链在 has_audio=False 时只拼 BGM，正好是想要的效果。
"""

from golden.timeline_fixture import convert as _convert
from golden.timeline_fixture import timeline as _timeline
from server.domain.render.models import BgmSpec
from server.domain.timeline import Timeline
from server.infra.render.graph import build_graph

BASE = {"asset_id": "ast_base", "in_frame": 0, "out_frame": 600}


def _plan(tmp_path, **base):
    return _convert(_timeline(base={**BASE, **base}), tmp_path).plan


class Test原声静音:
    def test_没写就是有原声(self, tmp_path):
        assert _plan(tmp_path).base.has_audio is True

    def test_写了就关掉原声(self, tmp_path):
        assert _plan(tmp_path, audio_muted=True).base.has_audio is False

    def test_模型容忍这个字段(self):
        timeline = Timeline.from_dict({
            "project_id": "prj", "fps": "30", "duration_frames": 600,
            "base": {**BASE, "audio_muted": True}})

        assert timeline.base["audio_muted"] is True
        assert timeline.to_dict()["base"]["audio_muted"] is True

    def test_关了原声还剩BGM(self, tmp_path):
        """原声静音不能把整条音轨也丢掉 —— BGM 还得混进去。"""
        plan = _plan(tmp_path, audio_muted=True)
        plan.bgms = [BgmSpec(id="bgm", source_index=1, start_frame=0,
                             end_frame=600)]

        graph = build_graph(plan, "base.mp4",
                            {"bgm": "bgm.mp4", "ast_broll@30": "mat.mp4"}, seek=None)

        assert graph.audio_label == "aout"
        assert "[0:a]" not in graph.filter_complex
