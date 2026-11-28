"""出片编排的测试（不跑 ffmpeg）。

`render_project` 是个纯编排：素材库和渲染器都是传进来的，所以这里用假的，
毫秒级跑完。真正跑 ffmpeg 出片子由 tests/test_api_render.py 守。

盯的是：步骤对不对、状态有没有报出去、素材 id 收全没有、报错翻不翻成人话。
"""

import pytest

from server.domain.render.assets import AssetNotFound
from server.domain.render.rules import TimelineToPlanError
from server.domain.render.service import (
    OUTPUT_NAME,
    RenderFailed,
    collect_asset_ids,
    render_project,
)

from golden.timeline_fixture import (
    DETAILS,
    FakeProbe,
    make_resolver,
    timeline,
    timeline_dict,
)


class FakeRenderer:
    """假装渲染完成：写一个文件出来，记下拿到了什么。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list = []

    def __call__(self, plan, graph, output):
        from server.domain.render.service import RenderOutcome

        self.calls.append({"plan": plan, "graph": graph, "output": output})
        if self.error:
            raise self.error
        output.write_bytes(b"fake video bytes")
        return RenderOutcome(elapsed_sec=1.5, size_bytes=output.stat().st_size)


def do_render(tmp_path, project=None, renderer=None, library=None, statuses=None):
    return render_project(
        project or timeline(),
        tmp_path / "out",
        library_factory=library or (lambda ids: make_resolver()),
        probe=FakeProbe(dict(DETAILS)),
        build_graph=lambda plan, base, paths: "假的滤镜图",
        renderer=renderer or FakeRenderer(),
        on_status=(statuses.append if statuses is not None else None),
    )


class TestCollectAssetIds:
    def test_收全三种素材(self):
        ids = collect_asset_ids(timeline())

        assert ids == ["ast_base", "ast_broll", "ast_bgm"]

    def test_源片排第一(self):
        """顺序稳定，日志和报错看着才顺眼。"""
        assert collect_asset_ids(timeline())[0] == "ast_base"

    def test_同一个素材用两次只算一次(self):
        project = timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {}},
            {"id": "br_2", "start_frame": 300, "end_frame": 400,
             "asset": {"asset_id": "ast_broll"}, "fit": {}},
        ])

        assert collect_asset_ids(project).count("ast_broll") == 1

    def test_没挂素材的空镜不算(self):
        project = timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160, "asset": {}, "fit": {}},
        ])

        assert collect_asset_ids(project) == ["ast_base", "ast_bgm"]


class TestRenderProject:
    def test_出片成功(self, tmp_path):
        result = do_render(tmp_path)

        assert result.output.name == OUTPUT_NAME
        assert result.output.is_file()

    def test_带出帧数和画布(self, tmp_path):
        result = do_render(tmp_path)

        assert result.frames == 600
        assert result.canvas == (720, 1280)

    def test_带出耗时和文件大小(self, tmp_path):
        result = do_render(tmp_path)

        assert result.elapsed_sec == 1.5
        assert result.size_bytes > 0

    def test_渲染器拿到的是真施工单(self, tmp_path):
        renderer = FakeRenderer()
        do_render(tmp_path, renderer=renderer)

        assert renderer.calls[0]["plan"].base.frame_count == 600
        assert renderer.calls[0]["output"].name == OUTPUT_NAME

    def test_状态按顺序报出去(self, tmp_path):
        """接口要靠它把工程状态改成"出片中 / 已完成"。"""
        statuses: list[str] = []
        do_render(tmp_path, statuses=statuses)

        assert statuses == ["rendering", "done"]

    def test_重渲覆盖不堆文件(self, tmp_path):
        do_render(tmp_path)
        result = do_render(tmp_path)

        leftovers = sorted(path.name for path in result.output.parent.glob("*.mp4"))
        assert leftovers == [OUTPUT_NAME]

    def test_提醒跟着结果一起交出来(self, tmp_path):
        """提醒只打印到服务端日志等于没说，必须能返回给前端。"""
        project = timeline(brolls=[
            {"id": "br_1", "start_frame": 100, "end_frame": 160,
             "asset": {"asset_id": "ast_broll"}, "fit": {},
             "transition_in": {"type": "fade", "frames": 8}},
        ])
        result = do_render(tmp_path, project=project)

        assert result.warnings and "转场" in result.warnings[0]

    def test_没素材的工程要说人话(self, tmp_path):
        project = timeline(base={}, brolls=[], audio_tracks=[])
        with pytest.raises(TimelineToPlanError) as err:
            do_render(tmp_path, project=project)

        assert "还没有任何素材" in str(err.value)

    def test_素材库里没有要说人话(self, tmp_path):
        def empty_library(ids):
            raise AssetNotFound("素材库里没有这些素材：ast_broll")

        with pytest.raises(AssetNotFound):
            do_render(tmp_path, library=empty_library)

    def test_渲染失败原样传上去(self, tmp_path):
        """渲染层的报错已经是人话（"素材文件找不到了"这种），别再包一层。"""
        with pytest.raises(RenderFailed) as err:
            do_render(tmp_path, renderer=FakeRenderer(RenderFailed("渲染失败：素材不见了")))

        assert "素材不见了" in str(err.value)

    def test_渲染层的意外报错也翻成人话(self, tmp_path):
        with pytest.raises(RenderFailed):
            do_render(tmp_path, renderer=FakeRenderer(RuntimeError("ffmpeg exited with 1")))

    def test_失败时不报完成状态(self, tmp_path):
        statuses: list[str] = []
        with pytest.raises(RenderFailed):
            do_render(tmp_path, renderer=FakeRenderer(RenderFailed("炸了")), statuses=statuses)

        assert statuses == ["rendering"]
