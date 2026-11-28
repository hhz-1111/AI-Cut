"""v1「重选素材时段」后端：src_in_frame 写回/保留/校验。

范围：
  · `/broll-intervals` 的 interval 带 src_in_frame（素材原生帧，默认 0）；
  · 写回后 broll.asset.src_in_frame 保留（含 AI 自动配镜的非零入点）；
  · 保留原片→恢复替换、fixed 写回不会清零；
  · 越界/非零入点剩余帧不足 → 422 人话；src_in=0 保持旧行为（只受现有循环上限约束）；
  · fixed 模式下字幕数据一个字都不动。
"""

from server.domain.render.assets import MediaDetails
from test_api_broll_intervals import (
    FakeProbe,
    app_of,
    interval,
    old_broll,
    post_intervals,
    saved_timeline,
    subtitle_line,
    timeline_with,
    write_materials,
)

MATERIAL = "普拉提/利益点/m1"


def _timeline(src_in: int = 0, duration: int = 300, lines=None) -> dict:
    row = old_broll(30, 60)
    row["asset"] = {"asset_id": MATERIAL, "src_in_frame": src_in}
    return timeline_with([row], lines=lines, duration=duration)


def _interval(start: int, end: int, src_in: int) -> dict:
    return {**interval(start, end, MATERIAL), "src_in_frame": src_in}


def _latest_version(client, record) -> int:
    return client.get(f"/api/projects/{record.id}").json()["version"]


def _post(client, record, intervals, mode="fixed"):
    response = post_intervals(client, record, intervals, mode=mode,
                              version=_latest_version(client, record))
    return response


def _setup(tmp_path, **kwargs):
    timeline = _timeline(**kwargs)
    client, record = app_of(tmp_path, timeline)
    write_materials(tmp_path / "library", MATERIAL)
    return client, record


class _FpsProbe(FakeProbe):
    """按指定素材帧率回探测（默认 FakeProbe 固定 30fps）。"""

    def __init__(self, fps: str, frames: dict[str, int] | None = None) -> None:
        super().__init__(frames)
        self.fps = fps

    def details_of(self, path):
        from pathlib import Path

        return MediaDetails(width=720, height=1280,
                            frame_count=self.frames.get(Path(path).stem, 300),
                            has_audio=False, has_video=True, fps=self.fps)


class TestWriteBack:
    def test_非零入点写回后保留(self, tmp_path):
        client, record = _setup(tmp_path, src_in=126)

        response = _post(client, record, [_interval(30, 60, 126)])

        assert response.status_code == 200, response.text
        saved = saved_timeline(client, record)
        assert saved["brolls"][0]["asset"] == {"asset_id": MATERIAL, "src_in_frame": 126}

    def test_保留原片再恢复_入点不清零(self, tmp_path):
        client, record = _setup(tmp_path, src_in=126)

        # 保留原片 = 这段不写进 intervals
        assert _post(client, record, []).status_code == 200
        assert saved_timeline(client, record)["brolls"] == []

        # 恢复替换 = 再把原入点带回来
        response = _post(client, record, [_interval(30, 60, 126)])

        assert response.status_code == 200, response.text
        assert saved_timeline(client, record)["brolls"][0]["asset"]["src_in_frame"] == 126


class TestSubtitleIndependent:
    def test_fixed_写回_字幕行一字节不动(self, tmp_path):
        lines = [subtitle_line(30, 45, "A"), subtitle_line(45, 60, "B")]
        client, record = _setup(tmp_path, src_in=126, lines=lines)
        before = saved_timeline(client, record)["subtitles"]["lines"]

        response = _post(client, record, [_interval(30, 60, 200)])

        assert response.status_code == 200, response.text
        assert saved_timeline(client, record)["subtitles"]["lines"] == before
        assert saved_timeline(client, record)["brolls"][0]["asset"]["src_in_frame"] == 200


class TestValidation:
    def test_负入点被请求模型拒绝(self, tmp_path):
        client, record = _setup(tmp_path)

        response = _post(client, record, [_interval(30, 60, -1)])

        assert response.status_code == 422

    def test_入点等于素材总帧_422(self, tmp_path):
        client, record = _setup(tmp_path, src_in=0)

        response = _post(client, record, [_interval(30, 60, 300)])   # FakeProbe 默认 300 帧

        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "超出" in detail and "300" in detail

    def test_非零入点剩余帧不足_422(self, tmp_path):
        client, record = _setup(tmp_path)

        response = _post(client, record, [_interval(30, 60, 290)])   # 只剩 10 帧，这段要 30

        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "只剩" in detail and "不够" in detail and "起点往前" in detail

    def test_src_in为0时保持旧行为_允许循环上限(self, tmp_path):
        # 900 帧区间 + 300 帧素材：循环 2 次（MAX_LOOP_TIMES=2）旧行为允许
        client, record = _setup(tmp_path, duration=900)

        response = _post(client, record, [_interval(0, 900, 0)])

        assert response.status_code == 200, response.text

    def test_同样长区间但非零入点就走严格校验(self, tmp_path):
        client, record = _setup(tmp_path, duration=900)

        response = _post(client, record, [_interval(0, 900, 1)])

        assert response.status_code == 422
        assert "只剩" in response.json()["detail"]

    def test_25fps素材_按素材帧率换算所需帧(self, tmp_path):
        """工程 30fps、素材 25fps：30 工程帧 = 25 素材帧；素材 120 帧从 100 起只剩 20 → 422。"""
        timeline = _timeline(src_in=0)
        client, record = app_of(tmp_path, timeline)
        write_materials(tmp_path / "library", MATERIAL)
        client.app.state.probe = _FpsProbe("25", {"m1": 120})

        too_late = _post(client, record, [_interval(30, 60, 100)])
        assert too_late.status_code == 422
        assert "只剩 20 帧" in too_late.json()["detail"]

        fits = _post(client, record, [_interval(30, 60, 95)])   # 剩 25 帧 = 30 工程帧
        assert fits.status_code == 200, fits.text
