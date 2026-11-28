"""动画花字 Phase 3 验证的 fixture 导出：真起后端（TestClient）拿真实预览数据。

走完整预览链路：`POST /api/subtitles/preview.ass?gl=1`（草稿字幕行挂花字 + 入场动画）→
轮询到 2D 烘焙帧和 GL 材料都就绪 → 按**真实接口路径**落盘（这样 headless 页面里的
`huaziGlRenderer` 不用改 URL 就能 fetch 到 motions/字图）：

  payload.json                         用例/几何/帧文件清单（node 拼 harness 用）
  api/subtitles/huazi/gl/<key>/motions.json
  api/subtitles/huazi/char/<name>.png  逐字小图
  cases/<name>/baked_<i>.png           2D 烘焙帧（对比基准）

两个用例：`fade_in`（只有 alpha，不缩放/不旋转 → 应该逐像素级一致作对照）和
`shrink_in`（1.5→1 缩放 + alpha → 采样口径的真实考验）。

用法：python scripts/bench/gl_preview_huazi_fixtures.py [--force]
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))

from fastapi.testclient import TestClient  # noqa: E402

from server.api import create_app  # noqa: E402

OUT = ROOT / "workspace/reports/gl_preview/huazi"
TIMEOUT_SEC = 300.0
VIEW = (540, 960)
CASES = (
    {"name": "fade", "style": "yellow", "preset": "fade_in", "text": "花字测试"},
    {"name": "shrink", "style": "blue_red", "preset": "shrink_in", "text": "花字测试"},
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="已有产物也重导")
    parser.add_argument("--out", type=Path, default=OUT, help="输出目录")
    args = parser.parse_args()
    target = args.out
    if (target / "payload.json").is_file() and not args.force:
        print(f"复用现有产物：{target}（--force 重导）")
        return 0
    target.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)  # create_app 的默认配置按当前目录找 config/、workspace/
    client = TestClient(create_app())
    cases = [_export_case(client, target, case) for case in CASES]
    _write_json(target / "payload.json",
                {"canvas": [1080, 1920], "view": list(VIEW), "cases": cases,
                 "flagBody": {"subtitles": {}, "canvas": {"w": 1080, "h": 1920},
                              "fps": "30"}})
    print(f"fixture 已写到 {target}")
    return 0


def _export_case(client, target: Path, case: dict) -> dict:
    item = _wait_ready(client, case)
    key = item["gl"]["key"]
    _download(client, item["gl"]["motions_url"], target / _path_of(item["gl"]["motions_url"]))
    motions = client.get(item["gl"]["motions_url"]).json()
    for sprite in motions["sprites"]:
        for layer in sprite["layers"]:
            url = f"/api/subtitles/huazi/char/{layer['name']}"
            _download(client, url, target / _path_of(url))
    frames = []
    for index in range(int(item["anim"]["frame_count"])):
        name = f"cases/{case['name']}/baked_{index}.png"
        _download(client, item["anim"]["frame_url"].replace("{index}", str(index)),
                  target / name)
        frames.append(name)
    _write_bad_motions(client, target, motions, f"bad_sprite_{case['name']}", "sprite")
    _write_bad_motions(client, target, motions, f"bad_size_{case['name']}", "size")
    return {"name": case["name"], "style": case["style"], "preset": case["preset"],
            "item": item, "frames": frames,
            "badSpriteMotionsUrl": _motions_url(f"bad_sprite_{case['name']}"),
            "badSizeMotionsUrl": _motions_url(f"bad_size_{case['name']}")}


def _wait_ready(client, case: dict) -> dict:
    """等这一行的 2D 烘焙帧 + GL 材料都就绪；返回带 gl 块的 huazi item。"""
    body = {
        "subtitles": {"enabled": True, "style": {"font": "特黑体", "size_pct": 4.375},
                      "lines": [{"id": "h1", "start_frame": 0, "end_frame": 90,
                                 "text": case["text"],
                                 "huazi": {"style": case["style"]},
                                 "animation": {"preset": case["preset"],
                                               "frames": 15}}]},
        "canvas": {"w": 1080, "h": 1920}, "fps": "30"}
    deadline = time.monotonic() + TIMEOUT_SEC
    while time.monotonic() < deadline:
        response = client.post("/api/subtitles/preview.ass?gl=1", json=body)
        if response.status_code != 200:
            raise SystemExit(f"预览接口返回 {response.status_code}：{response.text[:300]}")
        items = (response.json().get("huazi") or [])
        if items and items[0].get("anim") and items[0].get("gl"):
            return items[0]
        time.sleep(0.4)
    raise SystemExit(f"等花字动画/GL 材料超时（{TIMEOUT_SEC:.0f}s，case={case['name']}）")


def _write_bad_motions(client, target: Path, motions: dict, key: str,
                       kind: str) -> None:
    """造两份坏材料：字图名不存在 / 字图尺寸对不上；给页面测回退用。"""
    data = json.loads(json.dumps(motions))
    layer = data["sprites"][0]["layers"][0]
    if kind == "sprite":
        layer["name"] = "0000000000000000-l0.png"
    else:
        layer["w"] = int(layer["w"]) + 7
    folder = target / "api/subtitles/huazi/gl" / key
    folder.mkdir(parents=True, exist_ok=True)
    _write_json(folder / "motions.json", data)


def _motions_url(key: str) -> str:
    return f"/api/subtitles/huazi/gl/{key}/motions.json"


def _path_of(url: str) -> Path:
    """接口地址 → 落盘相对路径（页面按同样的绝对路径 fetch）。"""
    return Path(url.split("?", 1)[0].lstrip("/"))


def _download(client, url: str, path: Path) -> None:
    response = client.get(url)
    if response.status_code != 200:
        raise SystemExit(f"下载失败 {url}：HTTP {response.status_code}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(response.content)


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
