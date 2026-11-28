"""预览用的后台烘焙子进程：`python effect_bake_worker.py <payload.json>`。

为什么要另起进程：预览烘焙是纯 CPU 的 numpy，放在服务进程的线程里会抢 GIL，
用户一旦在编辑器里选中动画，整个预览（JASSUB + 视频）就开始卡。
子进程算完写同一个缓存目录，父进程下次轮询直接命中。

只处理"纯字幕"行；花字+特效的行仍走父进程线程（花字工厂初始化太重，暂不搬）。
"""

import json
import sys
from fractions import Fraction
from pathlib import Path

REPO_APPS = Path(__file__).resolve().parents[3]
if str(REPO_APPS) not in sys.path:
    sys.path.insert(0, str(REPO_APPS))

from server.domain.render.effect_models import RowEffectSpec  # noqa: E402
from server.domain.subtitle import SubtitleStyle  # noqa: E402
from server.infra.render.effect_assets import EffectAssets  # noqa: E402
from server.infra.render.effect_bake import RowEffectBaker  # noqa: E402
from server.infra.render.effect_chars import EffectTextLayers  # noqa: E402
from server.infra.render.effect_params import load_effect_catalog  # noqa: E402
from server.infra.render.effect_text import EffectTextRenderer  # noqa: E402


def main(payload_path: str) -> int:
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    catalog = load_effect_catalog(payload["catalog_path"])
    assets = EffectAssets(payload.get("texture_root") or None,
                          payload.get("bundled_root") or None)
    renderer = EffectTextRenderer(payload.get("fonts_dir") or None,
                                  ffmpeg=payload.get("ffmpeg") or None)
    layers = EffectTextLayers(renderer)
    baker = RowEffectBaker(catalog, layers, assets, payload["cache_dir"],
                           ffmpeg=payload.get("ffmpeg") or None)
    style = SubtitleStyle(**payload["style"])
    progress = payload.get("preview_progress") or None
    spec = RowEffectSpec(
        id=payload["id"], effect_id=payload["effect_id"], text=payload["text"],
        start_frame=payload["start_frame"], end_frame=payload["end_frame"],
        anim_frames=payload["anim_frames"], canvas_w=payload["canvas_w"],
        canvas_h=payload["canvas_h"], style=style, x=payload["x"],
        y=payload["y"], ink_height=payload["ink_height"],
        highlight=tuple(payload.get("highlight") or ()),
        preview_progress=tuple(progress) if progress else None)
    fps = Fraction(payload["fps_num"], payload["fps_den"])
    return 0 if baker.bake(spec, fps) is not None else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
