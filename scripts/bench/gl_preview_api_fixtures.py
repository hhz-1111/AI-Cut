"""GL 预览 Phase 2 验证的 fixture 导出：真起后端（TestClient）拿真实预览数据。

为什么要真起后端：验收要看「真实预览数据下 GL 和 2D 烘焙帧差多少」。自己造 JSON
等于拿预期当基准，所以这里走完整链路：
`POST /api/subtitles/preview.ass?gl=1` → 轮询到 2D 烘焙和 GL 材料都就绪 →
从后端路由下载文字层图、烘焙帧、每帧标量。

产物（`workspace/reports/gl_preview/api/`，gitignore）：
  payload.json    画布 / 行 / 动画 / 帧文件清单（node 侧拼 harness 用）
  scalars.json    GL 材质每帧标量（`SnowParams` 数组）
  gl_text_N.png   GL 文字层图（ROI 裁剪、直通 alpha）
  particle_N.png  GL 雪花粒子层（整画布、直通 alpha；和出片同一次 `snow_sprites`）
  baked_N.png     2D 烘焙帧（生产链路；PNG 用截断量化，只作参考）
  cpu_full_N.png  CPU 整帧基准（生产 `render_snow` 同一调用 + 四舍五入量化，门禁基准）

用法：python scripts/bench/gl_preview_api_fixtures.py [--force]
"""

import argparse
import json
import os
import sys
import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "apps"))
sys.path.insert(0, str(BENCH))

from fastapi.testclient import TestClient  # noqa: E402

import gl_fixtures  # noqa: E402
from server.api import create_app  # noqa: E402
from server.domain.render.subtitle_animation import animation_of  # noqa: E402
from server.domain.render.subtitle_huazi import huazi_of  # noqa: E402
from server.domain.render.subtitle_overlays import row_effect_specs_of  # noqa: E402
from server.domain.render.subtitle_track import subtitle_lines_of, subtitle_style  # noqa: E402
from server.infra.render import snow_effect as se  # noqa: E402
from server.infra.render.effect_cpu import _params_for, _snow_rest_box  # noqa: E402

OUT = ROOT / "workspace/reports/gl_preview/api"
TIMEOUT_SEC = 300.0
VIEW = (540, 960)
BODY = {
    "subtitles": {"enabled": True, "lines": [
        {"id": "gl_s1", "start_frame": 0, "end_frame": 90, "text": "冰雪测试",
         "animation": {"preset": "snow_in", "frames": 15}}]},
    "canvas": {"w": 1080, "h": 1920}, "fps": "30",
}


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
    effect, gl = _wait_ready(client)
    _export(client, target, effect, gl)
    print(f"fixture 已写到 {target}")
    return 0


def _wait_ready(client):
    """等 2D 烘焙 + GL 材料都就绪；返回 (2D 特效条目, gl 块)。"""
    deadline = time.monotonic() + TIMEOUT_SEC
    while time.monotonic() < deadline:
        response = client.post("/api/subtitles/preview.ass?gl=1", json=BODY)
        if response.status_code != 200:
            raise SystemExit(f"预览接口返回 {response.status_code}：{response.text[:300]}")
        data = response.json()
        effects = data.get("effects") or []
        if effects and effects[0].get("gl"):
            return effects[0], effects[0]["gl"]
        time.sleep(0.4)
    raise SystemExit(f"等 GL 材料超时（{TIMEOUT_SEC:.0f}s）")


def _export(client, target: Path, effect: dict, gl: dict) -> None:
    """把标量、文字层图、2D 烘焙帧、材质基准都下载/算好。"""
    response = client.get(gl["scalars_url"])
    if response.status_code != 200:
        raise SystemExit(f"标量下载失败：HTTP {response.status_code}")
    (target / "scalars.json").write_bytes(response.content)
    frames = []
    total = int(gl["frame_count"])
    mats = _material_frames(client.app.state, target, gl, total)
    fulls = _full_frames(client.app.state, target, gl, total)
    if not gl.get("particle_url"):
        raise SystemExit("GL 材料没带粒子层（后端还是旧版本？）")
    for index in range(total):
        text_name = f"gl_text_{index}.png"
        particle_name = f"particle_{index}.png"
        baked_name = f"baked_{index}.png"
        cpu_name = f"cpu_full_{index}.png"
        _download(client, gl["frame_url"].replace("{index}", str(index)),
                  target / text_name)
        _download(client, gl["particle_url"].replace("{index}", str(index)),
                  target / particle_name)
        _download(client, effect["anim"]["frame_url"].replace("{index}", str(index)),
                  target / baked_name)
        frames.append({"text": text_name, "particle": particle_name,
                       "baked": baked_name, "cpu": cpu_name, "mat": mats[index]})
    payload = {
        "canvas": [BODY["canvas"]["w"], BODY["canvas"]["h"]],
        "view": list(VIEW),
        "effect": {"effect": effect["effect"], "text": effect["text"],
                   "start_sec": effect["start_sec"], "end_sec": effect["end_sec"],
                   "w": effect["w"], "h": effect["h"], "anim": effect["anim"]},
        "gl": {"key": gl["key"], "canvas": gl["canvas"], "roi": gl["roi"],
               "frame_count": gl["frame_count"],
               "frame_url": "gl_text_{index}.png", "scalars_url": "scalars.json",
               # 本地相对模板：页面按文件路径取脚本自己落的粒子帧
               "particle_url": "particle_{index}.png"},
        "frames": frames,
    }
    (target / "payload.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _material_frames(state, target: Path, gl: dict, total: int) -> list[str]:
    """CPU 材质基准（生产路径减粒子，Phase 1 口径）：GL 的 MAE/IoU 门禁对它比。

    为什么减粒子：Phase 2 只搬材质段，粒子还在 2D 烘焙帧里；拿含粒子帧当 IoU 基准
    等于拿范围不同的两样东西比（数据上看差 ~0.07）。完整烘焙帧只作参考数字。
    """
    fps = Fraction(30, 1)
    small = (int(gl["canvas"][0]), int(gl["canvas"][1]))
    timeline = SimpleNamespace(subtitles=BODY["subtitles"],
                               canvas={"w": small[0], "h": small[1]}, fps=fps)
    warnings: list = []
    style = subtitle_style(timeline, small, getattr(state, "style_template", None), warnings)
    resolver = animation_of(timeline.subtitles, state.animation_catalog, fps, warnings,
                            effects_usable=True)
    lines = subtitle_lines_of(timeline, style, small, warnings,
                              animation_resolver=resolver,
                              huazi_resolver=huazi_of(None, warnings))
    specs = row_effect_specs_of(lines, style, small)
    if not specs:
        raise SystemExit("材质基准：这一行没解析出整行特效")
    spec = specs[0]
    preset = state.effect_catalog.get(spec.effect_id)
    layers = state.effect_baker.text_layers
    params = _params_for(preset, spec)
    rest_box = _snow_rest_box(layers, spec, params)
    if rest_box is None:
        raise SystemExit("材质基准：文字层是空的")
    roi = se.expand_box(rest_box, se.GLOW_MARGIN, small[0], small[1])
    local_box = (rest_box[0] - roi[0], rest_box[1] - roi[1],
                 rest_box[2] - roi[0], rest_box[3] - roi[1])
    names = []
    for index in range(total):
        progress = (float(spec.preview_progress[index]) if spec.preview_progress
                    else index / float(spec.anim_frames))
        text = layers.snow_text(spec, params, progress)
        straight = gl_fixtures._material_frame(preset, text, roi, local_box, progress)
        name = f"mat_{index}.png"
        gl_fixtures._write_png(target / name, straight)
        names.append(name)
    return names


def _full_frames(state, target: Path, gl: dict, total: int) -> list[str]:
    """CPU 整帧基准：生产 `render_snow`（材质+粒子，和出片同一次调用）+ 四舍五入量化。

    为什么不用 2D 烘焙帧当门禁：生产烘焙 PNG 用**截断**量化（`effect_text.write_png`），
    alpha=8/9 的边界会整体挪一格；C++/numpy 同一份 float 结果截断后和四舍五入比，
    alpha>8 IoU 上限只有 ~0.92（CPU 对 CPU 也过不了 0.98），只能当参考数字。
    门禁基准和 Phase 1/2 材质基准同口径（四舍五入），和 GL 的 RGBA8 取整一致。
    """
    fps = Fraction(30, 1)
    small = (int(gl["canvas"][0]), int(gl["canvas"][1]))
    timeline = SimpleNamespace(subtitles=BODY["subtitles"],
                               canvas={"w": small[0], "h": small[1]}, fps=fps)
    warnings: list = []
    style = subtitle_style(timeline, small, getattr(state, "style_template", None), warnings)
    resolver = animation_of(timeline.subtitles, state.animation_catalog, fps, warnings,
                            effects_usable=True)
    lines = subtitle_lines_of(timeline, style, small, warnings,
                              animation_resolver=resolver,
                              huazi_resolver=huazi_of(None, warnings))
    specs = row_effect_specs_of(lines, style, small)
    if not specs:
        raise SystemExit("CPU 整帧基准：这一行没解析出整行特效")
    spec = specs[0]
    preset = state.effect_catalog.get(spec.effect_id)
    layers = state.effect_baker.text_layers
    assets = state.effect_baker.assets
    params = _params_for(preset, spec)
    rest_box = _snow_rest_box(layers, spec, params)
    if rest_box is None:
        raise SystemExit("CPU 整帧基准：文字层是空的")
    names = []
    for index in range(total):
        progress = (float(spec.preview_progress[index]) if spec.preview_progress
                    else index / float(spec.anim_frames))
        text = layers.snow_text(spec, params, progress)
        full = se.render_snow(preset, assets, text, index, total, rest_box, progress)
        name = f"cpu_full_{index}.png"
        gl_fixtures._write_png(target / name, full)
        names.append(name)
    return names


def _download(client, url: str, path: Path) -> None:
    response = client.get(url)
    if response.status_code != 200:
        raise SystemExit(f"下载失败 {url}：HTTP {response.status_code}")
    path.write_bytes(response.content)


if __name__ == "__main__":
    raise SystemExit(main())
