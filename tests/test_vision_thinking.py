"""MIMO 请求体里的深度思考开关。

mimo-v2.6-pro 默认开深度思考：排空镜这种"只回 JSON"的调用会把 completion
token 全花在 reasoning 上，content 为空。所以只有显式传 thinking="disabled"
才加 `"thinking": {"type": "disabled"}`；默认请求体必须和原来一模一样，
智能换空镜的视觉检测/配镜不受影响。

这里 monkeypatch 掉真正发请求的 `_post_limited`，只检查 payload，不碰网络。
"""

import json

from server.infra.video import vision

PROMPT = "只回一个 JSON"


def _fake_reply() -> dict:
    text = json.dumps({"plan": [{"clause": 0}]})
    return {"choices": [{"message": {"content": text}}],
            "usage": {"total_tokens": 12}}


def _capture_payloads(monkeypatch) -> list[dict]:
    seen: list[dict] = []

    def fake_post(payload, key, attempts=2):
        seen.append(payload)
        return _fake_reply()

    monkeypatch.setattr(vision, "_post_limited", fake_post)
    return seen


class TestAskJsonThinking:
    def test_默认请求体不带thinking(self, monkeypatch):
        seen = _capture_payloads(monkeypatch)

        vision.ask_json([], PROMPT, key="unit-test")

        assert seen == [{
            "model": vision.MODEL,
            "messages": [{"role": "user",
                          "content": [{"type": "text", "text": PROMPT}]}],
            "max_completion_tokens": 600,
            "temperature": 0.1,
        }]
        assert "thinking" not in seen[0]

    def test_传disabled时加关闭深度思考字段(self, monkeypatch):
        seen = _capture_payloads(monkeypatch)

        data = vision.ask_json([], PROMPT, key="unit-test", thinking="disabled")

        assert data == {"plan": [{"clause": 0}]}
        assert seen[0]["thinking"] == {"type": "disabled"}
        assert seen[0]["max_completion_tokens"] == 600

    def test_其它值不加thinking字段(self, monkeypatch):
        seen = _capture_payloads(monkeypatch)

        vision.ask_json([], PROMPT, key="unit-test", thinking="enabled")

        assert "thinking" not in seen[0]


class TestAskImagesThinking:
    def test_默认请求体不带thinking(self, monkeypatch):
        seen = _capture_payloads(monkeypatch)

        reply = vision.ask_images([], PROMPT, key="unit-test")

        assert "thinking" not in seen[0]
        assert reply.text == json.dumps({"plan": [{"clause": 0}]})

    def test_传disabled时带关闭深度思考字段(self, monkeypatch):
        seen = _capture_payloads(monkeypatch)

        vision.ask_images([], PROMPT, key="unit-test", thinking="disabled")

        assert seen[0]["thinking"] == {"type": "disabled"}
