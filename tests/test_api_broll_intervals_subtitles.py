"""broll-intervals 的增量字幕、去重历史、乐观锁。

字幕是编辑器最容易丢的东西：用户手改过的字不能被空镜操作冲掉；
区间真改了的那一段才从源片文案重建。
"""

import json

from server.api import apply_support
from server.domain.video.script import Caption, VideoScript
from server.infra.video import materials as material_cache
from server.infra.video.materials import content_hash
from server.infra.video.script_reader import save_scripts

from test_api_broll_intervals import (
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
SCRIPT_KEY = "sample_v01"


def script_with(*rows) -> VideoScript:
    return VideoScript(asset_id=SCRIPT_KEY, captions=tuple(
        Caption(start_frame=start, end_frame=end, text=text) for start, end, text in rows))


def patch_scripts(monkeypatch, tmp_path, script: VideoScript | None) -> None:
    """把接口读的文案缓存指到临时文件（不碰真实 workspace）。"""
    path = tmp_path / "video_scripts.json"
    if script is not None:
        save_scripts(path, {SCRIPT_KEY: script})
    monkeypatch.setattr(apply_support, "SCRIPTS_CACHE", path)


def keep_timeline(lines):
    return timeline_with([old_broll(30, 60)], lines=lines)


class TestKeepSubtitles:
    def test_保留用户改过的字幕行(self, tmp_path):
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 45, "手动A"), subtitle_line(45, 60, "手动B")]))
        write_materials(tmp_path / "library", MATERIAL)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)])

        assert response.status_code == 200, response.text
        assert response.json()["subtitle_lines"] == 2
        saved = saved_timeline(client, record)
        assert [row["text"] for row in saved["subtitles"]["lines"]] == ["手动A", "手动B"]

    def test_缺失区间从文案补生成(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline([subtitle_line(0, 10, "片头")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "补上的")))

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)])

        assert response.status_code == 200, response.text
        assert response.json()["warnings"] == []
        # 空镜区间外的用户字幕原样保留（审计 BUG-2），缺失的区间照样补
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "片头", "补上的"]

    def test_没读到文案时给提醒(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline([]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path, None)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)])

        assert response.status_code == 200, response.text
        assert "没读到" in response.json()["warnings"][0]
        assert response.json()["subtitle_lines"] == 0
        assert response.json()["brolls"] == 1

    def test_不传模式默认就是_keep(self, tmp_path):
        client, record = app_of(tmp_path, keep_timeline([subtitle_line(30, 60, "手动")]))
        write_materials(tmp_path / "library", MATERIAL)

        response = client.post(f"/api/projects/{record.id}/broll-intervals",
                               json={"version": record.version,
                                     "intervals": [interval(30, 60, MATERIAL)]})

        assert response.status_code == 200, response.text
        assert [row["text"] for row in saved_timeline(client, record)["subtitles"]["lines"]] == [
            "手动"]


class TestRegenerateChanged:
    def test_没变的区间保留_变化的区间重建(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 45, "手动A"), subtitle_line(45, 60, "手动B")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path,
                      script_with((30, 60, "脚本A"), (60, 90, "脚本C")))

        response = post_intervals(
            client, record,
            [interval(30, 60, MATERIAL), interval(60, 90, MATERIAL)],
            mode="regenerate_changed")

        assert response.status_code == 200, response.text
        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert [row["text"] for row in lines] == ["手动A", "手动B", "脚本C"]
        # 保留下来的旧行沿用旧 id，只有重建出来的那句发新号（审计 BUG-5）
        assert [row["id"] for row in lines] == ["se_30", "se_45", "se_3"]

    def test_边界改了整段重建_结尾跨界句不烧(self, tmp_path, monkeypatch):
        """区间从 30-60 改到 30-75：句尾被切在 75 的那句整句不烧（原片还有整句），
        块内最后一条完整句拉满到 75、文字不动。"""
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 45, "手动A"), subtitle_line(45, 60, "手动B")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path,
                      script_with((30, 60, "脚本A"), (60, 90, "脚本C")))

        response = post_intervals(client, record, [interval(30, 75, MATERIAL)],
                                  mode="regenerate_changed")

        assert response.status_code == 200, response.text
        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert [row["text"] for row in lines] == ["脚本A"]
        assert lines[-1]["end_frame"] == 75


class TestRetime:
    """手动拖区间：用户改过的字要留着，字幕不能悬空。"""

    def test_拖短边界_字幕夹短文字不动(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 60, "手打的字")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path, script_with((30, 60, "脚本原句")))

        response = post_intervals(client, record, [interval(30, 45, MATERIAL)],
                                  mode="retime")

        assert response.status_code == 200, response.text
        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert [row["text"] for row in lines] == ["手打的字"]
        assert lines[0]["end_frame"] == 45

    def test_拖长边界_空出来的地方按文案补(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 45, "手打的字")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path,
                      script_with((30, 45, "脚本A"), (45, 90, "补的句子")))

        response = post_intervals(client, record, [interval(30, 90, MATERIAL)],
                                  mode="retime")

        assert response.status_code == 200, response.text
        lines = saved_timeline(client, record)["subtitles"]["lines"]
        assert lines[0]["text"] == "手打的字"
        assert any("补的句子" in row["text"] for row in lines)
        assert lines[-1]["end_frame"] == 90

    def test_没文案时提醒有些新画面没字幕(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline(
            [subtitle_line(30, 45, "手打的字")]))
        write_materials(tmp_path / "library", MATERIAL)
        patch_scripts(monkeypatch, tmp_path, None)

        response = post_intervals(client, record, [interval(30, 90, MATERIAL)],
                                  mode="retime")

        assert response.status_code == 200, response.text
        assert "没字幕" in response.json()["warnings"][0]
        assert saved_timeline(client, record)["subtitles"]["lines"][0]["text"] == "手打的字"


class TestReuseAndVersion:
    def test_写回时记进跨片去重历史(self, tmp_path, monkeypatch):
        client, record = app_of(tmp_path, keep_timeline([]))
        library = tmp_path / "library"
        write_materials(library, MATERIAL)
        digest = content_hash(library / f"{MATERIAL}.mp4")
        material_cache.save_cache(tmp_path / "materials_profile.json",
                                  {digest: {"summary": "示例老师甲老师在示范动作"}})
        reuse_file = tmp_path / "reuse.json"
        monkeypatch.setattr(apply_support, "REUSE_HISTORY", reuse_file)

        response = post_intervals(client, record, [interval(30, 60, MATERIAL)])

        assert response.status_code == 200, response.text
        payload = json.loads(reuse_file.read_text(encoding="utf-8"))
        assert payload["items"][SCRIPT_KEY] == [digest]

    def test_版本对不上给_409(self, tmp_path):
        client, record = app_of(tmp_path, keep_timeline([]))

        response = post_intervals(client, record, [], version=record.version + 1)

        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["server_version"] == record.version

    def test_冲突时不动时间轴(self, tmp_path):
        client, record = app_of(tmp_path, keep_timeline([]))

        post_intervals(client, record, [interval(30, 60, "普拉提/利益点/m1")],
                       version=record.version + 1)

        body = client.get(f"/api/projects/{record.id}").json()
        assert body["version"] == record.version
        assert body["timeline"]["brolls"][0]["id"] == "br_old_30"
