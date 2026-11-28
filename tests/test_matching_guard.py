"""配镜前的素材库守卫：一条空镜都没有时，不许把任务排进模型（省一次花钱）。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from server.api.match_inputs import MatchError, project_of
from server.api.matching_pipeline import _require_materials
from server.domain.video.project import ProjectCatalog

CATALOG = ProjectCatalog.from_dict({"projects": [
    {"id": "普拉提", "categories": {"痛点": {"short": "痛点"}}},
]})


def entry(project: str, category: str) -> SimpleNamespace:
    return SimpleNamespace(project=project, category=category)


def state_with(entries) -> SimpleNamespace:
    library = SimpleNamespace(entries=lambda: entries)
    return SimpleNamespace(
        library_factory=lambda _ids: library,
        config=SimpleNamespace(projects=CATALOG),
    )


def test_素材库一条空镜都没有就不让配镜():
    with pytest.raises(MatchError, match="素材库内暂无空镜，请先上传空镜再上传口播"):
        _require_materials(state_with([]))


def test_只有源片没有空镜也一样拦():
    # 「上传/」目录是源片，不算空镜分类
    with pytest.raises(MatchError):
        _require_materials(state_with([entry("上传", "")]))


def test_有登记过的空镜就放行():
    _require_materials(state_with([entry("普拉提", "痛点")]))


def test_认不出项目时不再让用户把源片塞进_library(tmp_path):
    class NoEntry:
        def entry_of(self, asset_id):
            raise KeyError(asset_id)

    state = SimpleNamespace(config=SimpleNamespace(projects=CATALOG),
                            library_factory=lambda ids: NoEntry())
    script = SimpleNamespace(spoken=[])
    paths = {"faces": tmp_path / "faces.json"}

    with pytest.raises(MatchError) as err:
        project_of(state, "", script, paths, "")

    text = str(err.value)
    assert "library" not in text
    assert "换项目重新分析" in text
    assert "示例老师乙" in text
