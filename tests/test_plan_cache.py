"""整条分镜计划缓存：key 只跟真正影响这条片子的输入走。"""

from server.infra.video import plan_cache


def make_inputs(tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video-1")
    pairs = tmp_path / "pairs.json"
    pairs.write_text("[]", encoding="utf-8")
    return source, pairs


def signature(source, pairs, project: str = "proj-a", materials: str = "mat-a",
              split_version: str = "2"):
    return plan_cache.signature(
        source_path=source, asset_id="sample_v01", project=project,
        materials=materials, pairs_file=pairs,
        chooser_prompt="1", classifier_prompt="1", scene_prompt="1",
        script_version="2", split_version=split_version, model="mimo")


def test_输入没变_key就不变(tmp_path):
    source, pairs = make_inputs(tmp_path)

    first = signature(source, pairs)
    second = signature(source, pairs)

    assert first == second


def test_源片换了_key就变(tmp_path):
    source, pairs = make_inputs(tmp_path)
    before = signature(source, pairs)
    source.write_bytes(b"video-2")

    assert signature(source, pairs) != before


def test_本项目配置或素材画像变了_key就变(tmp_path):
    source, pairs = make_inputs(tmp_path)
    before = signature(source, pairs)

    assert signature(source, pairs, project="proj-b") != before
    assert signature(source, pairs, materials="mat-b") != before


def test_检测切分版本变了_key也变(tmp_path):
    """检测缓存会因切分版本作废；计划要一起作废，别先白花一次检测的钱。"""
    source, pairs = make_inputs(tmp_path)

    assert signature(source, pairs, split_version="3") != signature(source, pairs)


def test_别的项目变化不算输入(tmp_path):
    """别的项目改了配置/加了素材，这条片子的 key 不该变（2026-11-06 用户要求）。"""
    source, pairs = make_inputs(tmp_path)
    before = signature(source, pairs)
    (tmp_path / "reuse_history.json").write_text(
        '{"other_film": ["h1", "h2"]}', encoding="utf-8")

    assert signature(source, pairs) == before


def test_已经算过源片哈希就不重复读文件(tmp_path):
    """调用方已经有整文件 sha256 时直接传进来，别再读一遍大文件。"""
    missing = tmp_path / "not-there.mp4"
    other = tmp_path / "also-not-there.mp4"
    pairs = tmp_path / "pairs.json"
    pairs.write_text("[]", encoding="utf-8")

    first = plan_cache.signature(
        source_path=missing, source_hash="same", asset_id="a", project="p",
        materials="m", pairs_file=pairs, chooser_prompt="1",
        classifier_prompt="1", scene_prompt="1", script_version="2", model="mimo")
    second = plan_cache.signature(
        source_path=other, source_hash="same", asset_id="a", project="p",
        materials="m", pairs_file=pairs, chooser_prompt="1",
        classifier_prompt="1", scene_prompt="1", script_version="2", model="mimo")

    assert first == second


def test_存了能读回来(tmp_path):
    plan = {"project": "普拉提", "segments": []}

    plan_cache.save(tmp_path, "key1", plan)

    assert plan_cache.load(tmp_path, "key1") == plan


def test_没有缓存就是空(tmp_path):
    assert plan_cache.load(tmp_path, "没有") is None


def test_旧版本的缓存不认(tmp_path):
    """key 口径/切分规则改了，旧计划不能原样返回（这是 VERSION 往上加的原因）。"""
    folder = tmp_path / plan_cache.CACHE_DIRNAME
    folder.mkdir()
    old = str(int(plan_cache.VERSION) - 1)
    (folder / "key1.json").write_text(
        '{"schema": "%s", "plan": {"segments": []}}' % old, encoding="utf-8")

    assert plan_cache.load(tmp_path, "key1") is None
