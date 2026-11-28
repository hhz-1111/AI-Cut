"""01031 黄金帧的渲染层：文字层标定、CPU/GPU 逐帧出图、三个采样循环。

为什么单独成文件：`golden_01031_gold.py` 只该做编排（先算什么、后算什么），
"一帧怎么画、跑哪几帧、往哪落盘"全在这里，入口文件才不会破 400 行。
"""

import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps"))

from server.api import create_app  # noqa: E402
from server.domain.subtitle.metrics import REFERENCE_HEIGHT  # noqa: E402
from server.domain.subtitle.style import SubtitleStyle  # noqa: E402
from server.infra.render import gold_effect  # noqa: E402
from server.infra.render import gpu_gold  # noqa: E402

import golden_01031_metrics as met  # noqa: E402
import golden_01031_ref as refmod  # noqa: E402

#: 参考片上那行字（参考片就是剪映默认文本，别改）
TEXT = "默认文本"

#: 口径 A 用哪套字体：仓库默认字体（= 剪映"特黑体"的真身，思源黑体 Heavy）
OUR_FONT = "特黑体"

#: 仓库里登记过的字体，报告里的"文字层差"表逐套给 IoU
FONT_CANDIDATES = ("特黑体", "思源黑体", "OPPO Sans H")

#: 剪映导出对字做了横向加宽：原片实测每字进距/墨迹高反推 1.084
#: （`domain/subtitle/metrics.py` 的 JIANYING_WIDTH_SCALE），参考片文字框 654/604 也正好 1.083。
WIDTH_SCALE = 1.08


def build_pipeline():
    """装配金粉参数表 + 序列素材 + 文字层栅格器（和出片同一套装配）。"""
    app = create_app()
    preset = app.state.effect_catalog.get("gold")
    if preset is None:
        raise RuntimeError("没有 gold 参数表：先确认 config/text_effects.json 存在")
    assets = app.state.effect_assets
    missing = assets.missing(preset)
    if missing:
        raise RuntimeError(f"金粉序列素材没导入：{'、'.join(missing)}")
    return preset, assets, app.state.effect_text


def calibrate_style(engine, canvas, target_box, font: str = OUR_FONT):
    """把我们的文字层对到参考片墨迹框上：字号按高度比例迭代、中心对齐。

    为什么不写死字号：libass 的"字号 → 墨迹高"由字体度量决定，换字体就变；
    直接量出来最稳（参考片文字框是实测的 654×154、中心 959.5/539）。
    """
    target_h = target_box[3] - target_box[1]
    center_x = (target_box[0] + target_box[2]) / 2.0
    center_y = (target_box[1] + target_box[3]) / 2.0
    # SubtitleStyle 的数值以 1080×1920 基准画布定义，先换算到实际画布高度
    factor = canvas[1] / REFERENCE_HEIGHT
    size, x, y = target_h / factor, center_x / factor, center_y / factor
    for _ in range(3):
        style = SubtitleStyle(font=font, size=size, x=x, y=y,
                              width_scale=WIDTH_SCALE)
        image = engine.whole_line(TEXT, style, canvas)
        box = None if image is None else met.ink_box(image[:, :, 3], 0.5)
        if box is None:
            raise RuntimeError(f"字体「{font}」画不出「{TEXT}」，看看 fonts 目录")
        size *= target_h / (box[3] - box[1])
        x += (center_x - (box[0] + box[2]) / 2.0) / factor
        y += (center_y - (box[1] + box[3]) / 2.0) / factor
    style = SubtitleStyle(font=font, size=size, x=x, y=y, width_scale=WIDTH_SCALE)
    return style, engine.whole_line(TEXT, style, canvas)


def cpu_frame(preset, assets, text: np.ndarray, progress: float) -> np.ndarray:
    """CPU（numpy）一帧，直通 alpha RGBA。progress 显式传，别依赖帧号默认值。"""
    return gold_effect.render_gold(preset, assets, text, 0, 1, progress)


def gpu_frames(preset, assets, text: np.ndarray, progresses: dict[int, float]) -> dict:
    """GPU 原型（libplacebo）出帧；只跑抽样帧，返回 帧号 → RGBA。

    GPU 单帧要 4 次全画布 libplacebo pass（约 8s/1080p），所以默认只抽 12 帧。
    """
    output = {}
    with tempfile.TemporaryDirectory(prefix="golden-gpu-") as folder:
        root = Path(folder)
        for frame, progress in progresses.items():
            try:
                output[frame] = gpu_gold.render_frame(preset, assets, text, progress, root)
            except (RuntimeError, OSError) as exc:
                raise RuntimeError(
                    f"GPU 原型在第 {frame} 帧失败（{exc}）；"
                    f"只想看 CPU 就加 --skip-gpu") from exc
    return output


def particle_frames(preset, assets, box, canvas, progresses) -> list[np.ndarray]:
    """只算粒子层（预乘 RGBA）。绿幕片专门验粒子，不需要算遮罩和辉光。"""
    width, height = canvas
    return [gold_effect.particles(preset, assets, box, width, height, progress)
            for progress in progresses]


def effect_box(text_rgba: np.ndarray):
    """引擎的"行框"：墨迹框按横竖两个实测比例放大（gold_effect 里那套）。

    粒子 quad 的尺寸只认这个框；直接喂墨迹框会让粒子云缩到 72%（实测绿幕）。
    """
    box = gold_effect.effect_box(text_rgba)
    if box is None:
        raise RuntimeError("文字层是空的，算不出金粉的行框")
    return box


def font_table(engine, canvas, target_box, ref_alpha: np.ndarray) -> dict:
    """仓库里每套字体画同一行字，和参考片定格帧的墨迹掩码比 IoU。

    IoU 低不等于金粉画错了 —— 那是"字重/字形"这一层的差，报告里必须单列，
    否则会把它算到效果算法头上。
    """
    mask = ref_alpha > 0.5
    table = {}
    for font in FONT_CANDIDATES:
        try:
            _, image = calibrate_style(engine, canvas, target_box, font)
        except RuntimeError as exc:
            table[font] = str(exc)
            continue
        table[font] = round(met.best_shift_iou(image[:, :, 3], mask), 4)
    return table


def cook_cpu(preset, assets, text_a, text_b, reference, out, indexes) -> dict:
    """CPU 46 帧全跑：每帧渲两套口径、和参考片比、落盘、留对齐/联系表要的小图。"""
    count = reference["animation_frames"]
    rows, sheets = [], {}
    small = {"ref": [], "b": []}
    for index in range(count):
        progress = index / (count - 1)
        ref_rgb = refmod.read_frame(reference["paths"][index])
        ours_a = cpu_frame(preset, assets, text_a, progress)
        ours_b = cpu_frame(preset, assets, text_b, progress)
        rows.append({"ref": index, "progress": round(progress, 4),
                     "a": met.compare_to_ref(ref_rgb, ours_a),
                     "b": met.compare_to_ref(ref_rgb, ours_b)})
        refmod.write_rgba(out / "ours" / f"{index:04d}.png", ours_a)
        refmod.write_rgba(out / "ours_reftext" / f"{index:04d}.png", ours_b)
        small["ref"].append(met.downsample(ref_rgb))
        small["b"].append(met.downsample(met.composed_rgb(ours_b)))
        if index in indexes:
            sheets[index] = (ref_rgb, ours_a, ours_b)
    return {"rows": rows, "sheets": sheets, "small": small}


def cook_hold(reference, out) -> list[dict]:
    """定格段（46..89 帧）拿 progress=1.0 的帧比：验证"动画结束后画面不再变"。"""
    last = reference["animation_frames"] - 1
    ours_a = refmod.read_rgba(out / "ours" / f"{last:04d}.png")
    ours_b = refmod.read_rgba(out / "ours_reftext" / f"{last:04d}.png")
    rows = []
    for index in range(reference["animation_frames"], reference["frame_count"]):
        ref_rgb = refmod.read_frame(reference["paths"][index])
        rows.append({"ref": index, "a": met.compare_to_ref(ref_rgb, ours_a),
                     "b": met.compare_to_ref(ref_rgb, ours_b)})
    return rows


def cook_gpu(preset, assets, text_a, text_b, reference, out, indexes) -> list[dict]:
    """GPU 原型在抽样帧上出图，同时和参考片、和 CPU 各比一遍。"""
    steps = reference["animation_frames"] - 1
    progresses = {index: index / steps for index in indexes}
    gpu_a = gpu_frames(preset, assets, text_a, progresses)
    gpu_b = gpu_frames(preset, assets, text_b, progresses)
    ink_box = reference["box"]
    rows = []
    for index in indexes:
        ref_rgb = refmod.read_frame(reference["paths"][index])
        cpu_b = refmod.read_rgba(out / "ours_reftext" / f"{index:04d}.png")
        refmod.write_rgba(out / "gpu" / f"a_{index:04d}.png", gpu_a[index])
        refmod.write_rgba(out / "gpu" / f"b_{index:04d}.png", gpu_b[index])
        rows.append({"ref": index, "a": met.compare_to_ref(ref_rgb, gpu_a[index]),
                     "b": met.compare_to_ref(ref_rgb, gpu_b[index]),
                     "cpu_vs_gpu": met.compare_pair(cpu_b, gpu_b[index]),
                     "halo": {"ref": met.halo_profile(ref_rgb, ink_box),
                              "cpu": met.halo_profile(met.composed_rgb(cpu_b), ink_box),
                              "gpu": met.halo_profile(met.composed_rgb(gpu_b[index]), ink_box)}})
    return rows


def cook_green(preset, assets, reference, video) -> dict:
    """绿幕片单独验粒子层：粒子几何、粒子层的时间轴都只在这里能干净地量。

    注意：粒子层比整段动画**先停**（粒子滚出画面就没了，实测第 42 帧起不动，
    动画本身到 45 帧），所以绿幕片的定格点早于黑底片是正常的，不算错。
    """
    with tempfile.TemporaryDirectory(prefix="golden-green-") as folder:
        green = refmod.load_green(Path(video), Path(folder))
        count = reference["animation_frames"]
        progresses = [index / (count - 1) for index in range(count)]
        particles = particle_frames(preset, assets, effect_box(reference["text"]),
                                    reference["canvas"], progresses)
        records, ref_small, ours_small = [], [], []
        for index, progress in enumerate(progresses):
            ref_rgb = refmod.read_frame(green["paths"][index])
            result = met.green_compare(ref_rgb, particles[index])
            ours = met.screen_over(
                np.broadcast_to(met.GREEN_BG, ref_rgb.shape), particles[index])
            records.append({"ref": index, "progress": round(progress, 4), **result})
            ref_small.append(met.downsample(ref_rgb))
            ours_small.append(met.downsample(ours))
        moving = green["hold_start"] + 1
        return {"frames": records, "hold_start": green["hold_start"],
                "alignment": met.alignment(ref_small[:moving], ours_small[:moving])}
