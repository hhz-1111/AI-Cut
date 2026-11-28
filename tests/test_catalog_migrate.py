"""升级安装时把新版内置分类（子分类）补进用户已有配置，且不能冲掉用户改动。

背景：装新版不会覆盖 config/projects.json（怕冲掉同事自加的分类），
但 2026-11-09 的分类树给「利益点/痛点」加了 children。老配置没有这个字段，
界面就一直不显示子分类 —— 这里守住"补字段"和"不破坏用户数据"两条。
"""

import json

from server.infra.config import AppConfig
from server.infra.project.catalog_migrate import merge_catalog_defaults


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _user_config(**kwargs):
    data = {
        "version": "2",
        "projects": [{
            "id": "普拉提",
            "teacher": "示例老师甲",
            "categories": {
                "利益点": {"note": "我自己改过的说明", "short": "利益点"},
                "自加分类": {"note": "同事自己加的"},
            },
        }],
    }
    data.update(kwargs)
    return data


def _defaults():
    return {
        "version": "3",
        "projects": [{
            "id": "普拉提",
            "categories": {
                "利益点": {"note": "出厂说明",
                           "children": {"肩颈": {}, "手臂": {}, "腰腹": {}}},
                "痛点": {"children": {"肥胖": {}, "肩颈酸痛": {}}},
            },
        }],
    }


def test_补子分类且保留用户改动(tmp_path):
    user_file = tmp_path / "projects.json"
    defaults_file = tmp_path / "projects.defaults.json"
    _write(user_file, _user_config())
    _write(defaults_file, _defaults())

    assert merge_catalog_defaults(user_file, defaults_file) is True

    saved = _read(user_file)
    categories = saved["projects"][0]["categories"]
    assert set(categories["利益点"]["children"]) == {"肩颈", "手臂", "腰腹"}
    assert categories["利益点"]["note"] == "我自己改过的说明"
    assert categories["自加分类"]["note"] == "同事自己加的"
    assert "痛点" not in categories        # 用户删掉的分类不复活
    assert saved["version"] == "3"


def test_已经有新版版本号就不再动(tmp_path):
    user_file = tmp_path / "projects.json"
    defaults_file = tmp_path / "projects.defaults.json"
    _write(user_file, _user_config(version="3"))
    _write(defaults_file, _defaults())

    assert merge_catalog_defaults(user_file, defaults_file) is False
    assert _read(user_file)["projects"][0]["categories"]["利益点"].get("children") is None


def test_用户自己的子分类不被覆盖(tmp_path):
    user_file = tmp_path / "projects.json"
    defaults_file = tmp_path / "projects.defaults.json"
    user = _user_config()
    user["projects"][0]["categories"]["利益点"]["children"] = {"自加子类": {}, "肩颈": {}}
    _write(user_file, user)
    _write(defaults_file, _defaults())

    assert merge_catalog_defaults(user_file, defaults_file) is True

    children = _read(user_file)["projects"][0]["categories"]["利益点"]["children"]
    assert children["自加子类"] == {}
    assert set(children) == {"自加子类", "肩颈", "手臂", "腰腹"}


def test_文件不存在时什么都不做(tmp_path):
    assert merge_catalog_defaults(tmp_path / "user.json", tmp_path / "defaults.json") is False


def test_AppConfig_启动时自动合并(tmp_path):
    _write(tmp_path / "config" / "projects.json", _user_config())
    _write(tmp_path / "config" / "projects.defaults.json", _defaults())

    config = AppConfig.load(tmp_path)
    project = config.projects.by_id("普拉提")

    assert project.is_category("利益点/肩颈")
    assert project.is_category("利益点/腰腹")
