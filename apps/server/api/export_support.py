"""导出设置的解析、校验和落盘。

放 api 层是因为它要同时碰配置（infra）和字幕/渲染的领域函数（domain）——
按依赖方向，只有装配层能这么跨。纯计算的部分（开关 → 角标 id、render_key）
尽量做成小函数，方便单测。
"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from ..domain.render.overlay_check import OverlayBox, check_overlays
from ..domain.timeline import Timeline
from ..domain.timeline.timecode import parse_fps
from ..infra.media import ExportError, deliver, safe_filename
from ..infra.render.effect_bake import EFFECT_REVISION
from ..infra.render.huazi import HUAZI_REVISION
from .schemas_export import ExportResult

#: 界面上的警示语 key → 配置里的角标 key。顺序就是界面上的顺序。
WARNING_ASSETS = (("tencent", "warning_tencent"),
                  ("bytedance", "warning_bytedance"))

#: 导出页可选的 LOGO 样式；第一个是默认。全部按 1080×1920 整画布 PNG 渲染。
LOGO_ASSETS = ("logo", "logo_banner_red", "logo_banner_white")
DEFAULT_LOGO = LOGO_ASSETS[0]

DEFAULT_CANVAS = (1080, 1920)


class ExportSetupError(ValueError):
    """导出参数不成立。消息直接给用户看。"""


@dataclass(frozen=True)
class PreparedExport:
    """一次导出要用到的东西：叠哪几张图、文件在哪、复用指纹。"""

    ids: list[str]
    files: dict[str, str]
    render_key: str
    settings: dict


def overlay_ids(logo: bool, warning: str, logo_key: str = "") -> list[str]:
    """开关 → 角标 id 列表。警示语只认腾讯/字节两个值，别的值当没选。"""
    ids = [logo_key or DEFAULT_LOGO] if logo else []
    if warning:
        ids.append(dict(WARNING_ASSETS).get(warning, ""))
    return [item for item in ids if item]


#: 成片流水线版本。字幕量测/ASS 写法/角标逻辑有实质变化时 +1：
#: 旧成片的 render_key 不含新版本号，前端就不会拿它当"可复用"。
#: r10：两款横幅角标换位置+换尺寸（挪到参考样片的左下角），旧成片必须失效重渲。
RENDER_REVISION = "r10"


def render_key(logo: bool, warning: str, fps: str = "", logo_key: str = "") -> str:
    """成片复用指纹：开关组合/LOGO 样式/流水线版本/花字版本/成片帧率变了就不能复用旧片。"""
    logo_part = (logo_key or DEFAULT_LOGO) if logo else "none"
    return (f"rev={RENDER_REVISION};huazi={HUAZI_REVISION};"
            f"fx={EFFECT_REVISION};fps={fps or 'project'};"
            f"logo={logo_part};warning={warning or 'none'}")


def settings_dict(filename: str, folder: str, logo: bool, warning: str,
                  canvas: tuple[int, int] | None = None,
                  fps: str = "", logo_key: str = "") -> dict:
    data = {"filename": filename, "folder": folder,
            "logo": bool(logo), "logo_key": logo_key or DEFAULT_LOGO,
            "warning": warning or ""}
    if canvas:
        data["canvas"] = {"w": int(canvas[0]), "h": int(canvas[1])}
    if fps:
        data["fps"] = fps
    return data


def export_fps_of(timeline: Timeline, raw: str | None) -> Fraction:
    """这次出片的输出帧率：请求里没给就用工程帧率，看不懂给 422 人话。

    返回 Fraction（29.97 统一成 30000/1001）；写回设置/指纹时再用
    `domain.render.service.fps_text` 转成字符串。
    """
    if raw is None or str(raw).strip() == "":
        return Fraction(timeline.fps)
    try:
        fps = parse_fps(str(raw).strip())
    except (ValueError, ZeroDivisionError) as exc:
        raise ExportSetupError(f"帧率看不懂：{raw!r}，要像 25 / 30 / 60 / 30000/1001 这样") from exc
    if fps <= 0:
        raise ExportSetupError(f"帧率要大于 0，收到 {raw!r}")
    return fps


def apply_canvas(timeline: Timeline, width: int | None,
                 height: int | None) -> Timeline:
    """按导出页选的尺寸改画布；都不给就保持工程/源片画布（定案 #7）。

    画布只影响这一次渲染，不写回时间轴。宽高必须同时给。
    """
    if width is None and height is None:
        return timeline
    if width is None or height is None:
        raise ExportSetupError("导出尺寸要同时给宽和高")
    timeline.canvas = {**(timeline.canvas or {}), "w": int(width), "h": int(height)}
    return timeline


def prepare(config, logo: bool, warning: str, fps: str = "",
            logo_key: str = "") -> PreparedExport:
    """把界面开关翻成可渲染的角标列表，顺便确认图片都在。

    fps 是这次成片的输出帧率写法（`"60"` / `"30000/1001"`）；进成片指纹，
    换帧率后旧成片就不会被当"可复用"。logo_key 选三款内置 LOGO 之一。
    """
    assets = {asset.key: asset for asset in config.export_overlays}
    ids = overlay_ids(logo, warning, logo_key)
    files: dict[str, str] = {}
    for key in ids:
        asset = assets.get(key)
        if asset is None:
            raise ExportSetupError(f"配置里没有角标「{key}」，请检查 config/app.json")
        if asset.path is None or not Path(asset.path).is_file():
            raise ExportSetupError(
                f"角标图片不在了：{asset.path}。请把 PNG 放回 assets/overlays/，"
                f"或在 config/app.json 里改路径")
        files[key] = str(asset.path)
    return PreparedExport(ids=ids, files=files,
                          render_key=render_key(logo, warning, fps, logo_key),
                          settings=settings_dict("", "", logo, warning, fps=fps,
                                                 logo_key=logo_key))


def default_filename(record) -> str:
    """默认文件名：工程标题 + _成片（不含扩展名，后缀由界面固定显示）。"""
    title = safe_filename(f"{record.title or record.id}_成片")
    return Path(title).stem or "成片"


def default_folder(config, project_id: str) -> str:
    return str(Path(config.output_dir) / project_id)


def canvas_of(timeline: Timeline) -> tuple[int, int]:
    """和渲染施工单同一套取画布规则：timeline.canvas > timeline.output > 默认。"""
    raw = timeline.canvas or {}
    output = timeline.output or {}
    width = int(raw.get("w") or output.get("w") or DEFAULT_CANVAS[0])
    height = int(raw.get("h") or output.get("h") or DEFAULT_CANVAS[1])
    return width, height


def boxes_of(config, ids: list[str]) -> list[OverlayBox]:
    """启用角标的内容包围盒，给字幕重叠预检用。"""
    assets = {asset.key: asset for asset in config.export_overlays}
    boxes: list[OverlayBox] = []
    for key in ids:
        asset = assets.get(key)
        if asset is None:
            continue
        x0, y0, x1, y1 = asset.box
        boxes.append(OverlayBox(key=key, label=asset.label,
                                x0=x0, y0=y0, x1=x1, y1=y1))
    return boxes


def precheck(state, timeline: Timeline, ids: list[str]) -> tuple[list[str], list[str]]:
    """导出前算字幕会不会压角标；返回 (问题, 提醒)。

    样式走渲染同一条回退链（工程样式 > 全局模板），预检和成片才是同一套尺寸。
    """
    if not ids:
        return [], []
    boxes = boxes_of(state.config, ids)
    fallback = (state.style_template or None)
    style = fallback.to_style() if fallback is not None else None
    canvas = canvas_of(timeline)
    return check_overlays(timeline, canvas, boxes, style)


def deliver_export(output: Path, folder: str, filename: str) -> ExportResult:
    """把成片放到用户选的文件夹。重名自动加编号，不覆盖。"""
    try:
        data = deliver(Path(output), folder, filename)
    except ExportError as exc:
        raise ExportSetupError(str(exc)) from exc
    return ExportResult(**data)
