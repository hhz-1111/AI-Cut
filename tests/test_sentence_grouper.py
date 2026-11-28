"""句子分组器：纯文本一次调用、只回下标、校验 1..N 恰好一次、缓存、失败不报错。"""

import json

from server.infra.video import sentence_grouper
from server.infra.video.vision import VisionUnavailable

TEXTS = ["今天我们来练习", "一个非常重要的动作", "大家跟我一起做"]


def groups_of(tmp_path, key=""):
    return sentence_grouper.groups_of("ast_1", TEXTS,
                                      sentence_grouper.cache_path_of(tmp_path),
                                      key=key)


class TestGroups:
    def test_合法分组按序返回(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: {"groups": [[1], [2, 3]]})

        assert groups_of(tmp_path) == [[1], [2, 3]]

    def test_模型输出漏一条就丢弃(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: {"groups": [[1], [2]]})

        assert groups_of(tmp_path) == []

    def test_模型输出重复一条就丢弃(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: {"groups": [[1, 1], [2, 3]]})

        assert groups_of(tmp_path) == []

    def test_模型返回空就回退(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json", lambda *args, **kwargs: None)

        assert groups_of(tmp_path) == []

    def test_模型调不通也不抛(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")

        def boom(*args, **kwargs):
            raise VisionUnavailable("连不上模型服务")

        monkeypatch.setattr(sentence_grouper, "ask_json", boom)

        assert groups_of(tmp_path) == []

    def test_没key直接回退且不调模型(self, tmp_path, monkeypatch):
        asked: list = []
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: asked.append(1))

        assert groups_of(tmp_path) == []
        assert asked == []


class TestCache:
    def test_一次调用结果落盘_下次直接命中(self, tmp_path, monkeypatch):
        calls: list = []
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: calls.append(1)
                            or {"groups": [[1], [2, 3]]})

        first = groups_of(tmp_path)
        second = groups_of(tmp_path)

        assert first == second == [[1], [2, 3]]
        assert len(calls) == 1   # 第二次命中缓存，没再问模型

    def test_缓存key含模型和全片文本(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "sk-test")
        monkeypatch.setattr(sentence_grouper, "ask_json",
                            lambda *args, **kwargs: {"groups": [[1], [2, 3]]})

        groups_of(tmp_path)
        raw = json.loads(sentence_grouper.cache_path_of(tmp_path)
                         .read_text(encoding="utf-8"))

        assert raw["version"] == sentence_grouper.CACHE_VERSION
        entry_key = next(iter(raw["items"]))
        assert sentence_grouper.MODEL in entry_key
        assert f"v{sentence_grouper.PROMPT_VERSION}" in entry_key
        # 换一段文字就是另一个 key（不会拿旧片子的分组套上来）
        other = sentence_grouper._entry_key(["换了一段文案"])
        assert other != entry_key

    def test_缓存里是坏数据就当没命中(self, tmp_path, monkeypatch):
        path = sentence_grouper.cache_path_of(tmp_path)
        entry = sentence_grouper._entry_key(TEXTS)
        path.write_text(json.dumps({
            "version": sentence_grouper.CACHE_VERSION,
            "items": {entry: {"groups": [[1]]}},
        }), encoding="utf-8")
        monkeypatch.setattr(sentence_grouper, "api_key", lambda key: "")

        assert groups_of(tmp_path) == []
