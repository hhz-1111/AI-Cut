"""本机设置接口：三把 key 分开存、只回尾号、保存后立刻生效。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.api import create_app
from server.infra.config import AppConfig


def make_client(tmp_path: Path, monkeypatch) -> TestClient:
    for name in ("MIMO_API_KEY", "HIFLY_API_KEY", "FISH_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    config = AppConfig(projects_dir=tmp_path / "projects",
                       library_dir=tmp_path / "library",
                       output_dir=tmp_path / "output")
    return TestClient(create_app(config))


def test_keys_start_empty_and_do_not_leak(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    body = client.get("/api/settings/keys").json()
    assert set(body) == {"vision", "hifly", "fish"}
    assert all(item["configured"] is False for item in body.values())

    saved = client.put("/api/settings/keys/fish", json={"key": "sk-fish-test-1234"})
    assert saved.status_code == 200
    assert saved.json() == {"configured": True, "hint": "尾号 1234",
                            "from_env": False}
    assert "sk-fish-test-1234" not in str(client.get("/api/settings/keys").json())


def test_each_key_is_stored_separately(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    client.put("/api/settings/keys/hifly", json={"key": "hifly-key-9999"})
    client.put("/api/settings/keys/fish", json={"key": "fish-key-8888"})
    body = client.get("/api/settings/keys").json()
    assert body["hifly"]["hint"] == "尾号 9999"
    assert body["fish"]["hint"] == "尾号 8888"
    assert body["vision"]["configured"] is False
    stored = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert "hifly-key-9999" in stored and "fish-key-8888" in stored


def test_empty_clear_and_unknown_group(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    client.put("/api/settings/keys/hifly", json={"key": "hifly-key-9999"})
    cleared = client.put("/api/settings/keys/hifly", json={"key": ""})
    assert cleared.json()["configured"] is False
    assert client.put("/api/settings/keys/nope", json={"key": "x"}).status_code == 404


def test_legacy_vision_endpoint_still_works(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    saved = client.put("/api/settings/vision", json={"key": "vision-key-7777"})
    assert saved.status_code == 200
    assert saved.json()["hint"] == "尾号 7777"
    assert client.get("/api/settings/vision").json()["configured"] is True
