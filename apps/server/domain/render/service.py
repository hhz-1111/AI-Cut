"""出片：时间轴 + 素材库 → 一个成片文件。

这是"一次调用就出片"的编排。放 domain 是因为它是业务步骤，
而且**只认接口**：素材库怎么建、ffmpeg 怎么跑，都是外面传进来的。

为什么不放 api：api 只做参数校验和转发（AGENTS.md §2.4）。
放 infra 也不行：infra 不该知道"出片要经过转换、拼图、渲染"这种业务流程。

副作用都通过传进来的两个工厂发生，所以这里能用假的单独测，
不用真造素材、不用真跑 ffmpeg。
"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Protocol

from .assets import AssetResolver, FontProvider, MediaProbe, collect_asset_ids
from .plan_from_timeline import plan_from_timeline
from . import service_effects
from .plan_result import PlanResult
from .rules import PlanWarning, TimelineToPlanError
from ..timeline.timecode import parse_fps
# 成片文件名。一个工程固定一个，重渲就覆盖
OUTPUT_NAME = "output.mp4"
ASS_DIR_NAME = "work"


class RenderFailed(RuntimeError):
    """渲染失败。消息要说人话，并带上能排查的信息。"""


class LibraryFactory(Protocol):
    """按一批素材 id 建一个素材库。

    一次要拿全所有 id，因为扫文件夹是批发活，一个一个查太慢。
    """

    def __call__(self, asset_ids: list[str]) -> AssetResolver: ...


class Renderer(Protocol):
    """把施工单渲染成文件。"""

    def __call__(self, plan, paths: dict[str, str], output: Path) -> "RenderOutcome": ...


@dataclass(frozen=True)
class RenderOutcome:
    elapsed_sec: float
    size_bytes: int


@dataclass(frozen=True)
class RenderResult:
    output: Path
    frames: int
    canvas: tuple[int, int]
    elapsed_sec: float
    size_bytes: int
    warnings: list[str]
    #: 成片的输出帧率（"25" / "30000/1001"）。默认就是工程帧率。
    fps: str = ""

    def to_dict(self) -> dict:
        return {
            "output": str(self.output),
            "filename": self.output.name,
            "frames": self.frames,
            "canvas": {"w": self.canvas[0], "h": self.canvas[1]},
            "elapsed_sec": round(self.elapsed_sec, 2),
            "size_bytes": self.size_bytes,
            "warnings": self.warnings,
            "fps": self.fps,
        }


def fps_text(fps) -> str:
    """Fraction 帧率 → 全项目统一的字符串（"25" / "30000/1001"）。

    29.97 必须写成 `30000/1001` 这种分数：写成十进制 float 会漂。
    """
    value = Fraction(fps)
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def fps_of_text(raw) -> Fraction | None:
    """成片帧率字符串 → Fraction；空/看不懂返回 None（调用方按工程帧率处理）。

    "29.97" 走 `parse_fps` 归一成 30000/1001 —— 剪辑说的 29.97 永远指 NTSC，
    不能当精确的 2997/100。
    """
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return parse_fps(str(raw).strip())
    except (ValueError, ZeroDivisionError):
        return None


def output_frame_count(frame_count: int, plan_fps, output_fps) -> int:
    """换输出帧率后成片一共多少帧：只改帧数，时长不变。"""
    rate = fps_of_text(output_fps) if isinstance(output_fps, str) else output_fps
    if rate is None or Fraction(rate) == Fraction(plan_fps):
        return int(frame_count)
    return max(1, int(round(Fraction(int(frame_count)) * Fraction(rate)
                             / Fraction(plan_fps))))


def render_project(timeline, output_dir, library_factory: LibraryFactory,
                   probe: MediaProbe, build_graph, renderer: Renderer,
                   on_status: Callable[[str], None] | None = None,
                   fonts: FontProvider | None = None,
                   style_template=None,
                   overlay_ids: list[str] | None = None,
                   overlay_files: dict[str, str] | None = None,
                   animation_catalog=None,
                   texture_factory=None,
                   huazi_catalog=None,
                   huazi_factory=None,
                   huazi_bake_factory=None,
                   effect_baker=None,
                   output_fps=None) -> RenderResult:
    """把一份时间轴出成片子。

    步骤：收集素材 → 建库 → 转成施工单 → 拼滤镜图 → 渲染。
    出片路径固定是 output_dir/output.mp4，重渲覆盖，不留一堆中间产物。
    fonts 不给的话字幕退回系统字体；style_template 不给就用实测的默认样式。
    overlay_ids/overlay_files 是这次导出要叠的角标 id 和它们的图片路径；
    不给就一个都不叠（老接口的行为，不能变）。
    animation_catalog 是字幕动画预设表；不给就按老行为（不加动画）。
    huazi_catalog / huazi_factory 是花字；栅格器不可用就当没配花字，
    那几行照常烧成普通字幕（不能因为花字把整片搞挂）。
    effect_baker 是整行特效（金粉/冰雪）的烘焙器；不可用或烘焙失败都退回旧链路，
    文字不会凭空消失（见 service_effects 的说明）。
    output_fps 是导出选的成片帧率（Fraction）；不给 = 工程帧率。它只换输出端
    帧率（`-r`），时间轴/字幕/ASS/音轨/逐帧特效一秒都不重算，所以帧数变了、
    时长不变。同时也必须让 renderer 用同一个值出片（路由层把两者一起给）。
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    asset_ids = collect_asset_ids(timeline)
    if not asset_ids:
        raise TimelineToPlanError("这个工程还没有任何素材，没法出片")

    huazi_enabled = huazi_catalog if _huazi_usable(huazi_factory) else None
    effects_usable = service_effects.usable(effect_baker)
    _notify(on_status, "rendering")
    resolver = library_factory(asset_ids)

    def plan(effect_skip=None):
        return _plan(timeline, resolver, probe, output_dir,
                     fonts, style_template, overlay_ids, animation_catalog,
                     huazi_enabled, effects_usable=effects_usable,
                     effect_skip=effect_skip)

    planned = plan()
    paths = _paths_of(planned, timeline, overlay_files)
    planned = service_effects.bake_or_replan(
        planned, paths, effect_baker, effects_usable, animation_catalog, plan,
        project=timeline)
    _prepare_textures(planned, paths, texture_factory)
    baker = (huazi_bake_factory(planned.plan.fps)
             if huazi_enabled and huazi_bake_factory else None)
    _prepare_huazi(planned, paths, huazi_factory if huazi_enabled else None,
                   baker, animation_catalog)
    graph = build_graph(planned.plan, paths[str(timeline.base.get("asset_id", ""))],
                        paths)

    export_fps = _effective_output_fps(output_fps, planned.plan.fps)
    output = output_dir / OUTPUT_NAME
    outcome = _run(renderer, planned.plan, graph, output, export_fps)
    _notify(on_status, "done")

    return RenderResult(
        output=output,
        frames=output_frame_count(planned.plan.base.frame_count,
                                  planned.plan.fps, export_fps or planned.plan.fps),
        canvas=(planned.plan.canvas.width, planned.plan.canvas.height),
        elapsed_sec=outcome.elapsed_sec,
        size_bytes=outcome.size_bytes,
        warnings=planned.warning_messages(),
        fps=fps_text(export_fps or planned.plan.fps),
    )


def render_segment(timeline, output_dir, start_frame: int, end_frame: int,
                   **kwargs) -> RenderResult:
    """只渲 [start_frame, end_frame) 这一段。

    先把时间轴裁成段内坐标（字幕/花字/BGM 全部重基），再走和整片完全相同的
    `render_project`；这样片段里的字幕、空镜、音频不会因为“直接 -ss”错位。
    """
    from ..timeline.segment import crop_timeline

    return render_project(crop_timeline(timeline, start_frame, end_frame),
                          output_dir, **kwargs)


def _plan(timeline, resolver, probe, output_dir: Path, fonts, style_template,
          overlay_ids, animation_catalog=None, huazi_catalog=None,
          effects_usable: bool = False, effect_skip=None) -> PlanResult:
    # announce=False：提醒要随接口返回给前端，打印到服务端日志里没用
    return plan_from_timeline(timeline, resolver, probe, output_dir / ASS_DIR_NAME,
                              announce=False, fonts=fonts,
                              style_template=style_template,
                              overlay_ids=overlay_ids,
                              animation_catalog=animation_catalog,
                              huazi_catalog=huazi_catalog,
                              effects_usable=effects_usable,
                              effect_skip=effect_skip)


def _paths_of(planned, timeline, overlay_files) -> dict[str, str]:
    """路径表：素材/BGM 由转换器给，角标 PNG 由调用方补（它们不是素材库里的东西）。"""
    paths = dict(planned.asset_paths)
    paths.update(overlay_files or {})
    return paths


def _prepare_textures(planned, paths: dict[str, str], factory) -> None:
    """把金粉/冰雪的序列帧转成 overlay 视频；缺素材就退回纯 ASS 并提醒。"""
    overlays = planned.plan.texture_overlays
    if factory is None or not overlays:
        planned.plan.texture_overlays = []
        return
    kept = []
    for overlay in overlays:
        path = factory(overlay, float(planned.plan.fps))
        if not path:
            planned.warnings.append(PlanWarning(
                "TEXTURE_MISSING",
                f"第「{overlay.id}」行的粒子贴图没找到（素材只在本机导入过剪映粒子时可用），"
                f"这一行只有文字揭开效果"))
            continue
        paths[overlay.id] = str(path)
        kept.append(overlay)
    planned.plan.texture_overlays = kept


def _huazi_usable(factory) -> bool:
    """花字栅格器能不能用。不能用就当没配花字，别让整片出不来。"""
    if factory is None:
        return False
    try:
        return bool(factory.available())
    except Exception:  # noqa: BLE001 —— 探测失败等于不可用
        return False


def _prepare_huazi(planned, paths: dict[str, str], factory,
                   baker=None, animation_catalog=None) -> None:
    """花字行 → 路径表。带入场动画的行烘焙成帧序列 + 静止尾帧，其余走整行 PNG。"""
    from dataclasses import replace

    from .models import HuaziFrameOverlay

    overlays = planned.plan.huazi_overlays
    planned.plan.huazi_overlays = []
    planned.plan.huazi_frames = []
    if factory is None or not overlays:
        return
    warned: set[str] = set()
    for overlay in overlays:
        _warn_missing_textures(factory, overlay, planned.warnings, warned)
        baked = _baked_of(baker, overlay, animation_catalog, planned.warnings)
        if baked is not None:
            _add_baked(planned, paths, overlay, baked, replace, HuaziFrameOverlay,
                       factory)
            continue
        path = factory(overlay)
        if not path:
            planned.warnings.append(PlanWarning(
                "HUAZI_MISSING",
                f"「{overlay.text}」这一行的花字画不出来（字体或依赖缺失），"
                f"这一行这次没有文字显示"))
            continue
        paths[overlay.id] = str(path)
        planned.plan.huazi_overlays.append(overlay)


def _warn_missing_textures(factory, overlay, warnings, warned: set[str]) -> None:
    """花字贴图素材缺了要说一声：不会崩，但裂纹/光斑会静默消失。"""
    missing = factory.missing_textures(overlay)
    if not missing:
        return
    names = "、".join(f"`{name}`" for name in missing)
    message = (f"「{overlay.text}」的花字缺贴图素材（{names}），"
               f"这一行的裂纹/光泽会显示不出来。素材放回 workspace/assets/"
               f"jianying_textures 后重新出片即可")
    if message in warned:
        return
    warned.add(message)
    warnings.append(PlanWarning("HUAZI_TEXTURE_MISSING", message))


def _baked_of(baker, overlay, animation_catalog, warnings):
    """有动画且烘焙成功才返回；动画预设找不到/烘焙失败就提醒并退回整行图。"""
    if baker is None or not overlay.animation_preset or overlay.animation_frames <= 0:
        return None
    try:
        preset = animation_catalog.get(overlay.animation_preset)
    except (AttributeError, ValueError):
        return None
    baked = baker.bake(overlay, preset)
    if baked is None:
        warnings.append(PlanWarning(
            "HUAZI_ANIMATION_MISSING",
            f"「{overlay.text}」这一行的花字动画烘焙失败，这次只显示静态花字"))
    return baked


def _add_baked(planned, paths, overlay, baked, replace, frame_cls, factory) -> None:
    """动画段用帧序列；动画结束后换回**整行渲染图**（和没动画时逐像素一致）。"""
    anim_end = min(overlay.start_frame + overlay.animation_frames, overlay.end_frame)
    if anim_end > overlay.start_frame:
        sequence_id = f"{overlay.id}_anim"
        paths[sequence_id] = str(baked.video_path)
        planned.plan.huazi_frames.append(frame_cls(
            id=sequence_id, start_frame=overlay.start_frame,
            end_frame=anim_end, left=baked.left, top=baked.top))
    if anim_end >= overlay.end_frame:
        return
    still_id = f"{overlay.id}_still"
    line_path = factory(overlay) if factory is not None else None
    if line_path is not None:
        paths[still_id] = str(line_path)
        planned.plan.huazi_overlays.append(replace(
            overlay, id=still_id, start_frame=anim_end, left=0, top=0))
        return
    paths[still_id] = str(baked.still_path)
    planned.plan.huazi_overlays.append(replace(
        overlay, id=still_id, start_frame=anim_end,
        left=baked.left, top=baked.top))



def _effective_output_fps(output_fps, plan_fps) -> Fraction | None:
    """导出帧率和工程帧率一样就当没选（不插 `-r`，滤镜串/命令逐字节不变）。"""
    if output_fps is None:
        return None
    fps = Fraction(output_fps)
    if fps <= 0:
        raise TimelineToPlanError(f"导出帧率要大于 0，收到 {output_fps!r}")
    return None if fps == Fraction(plan_fps) else fps


def _run(renderer: Renderer, plan, graph, output: Path,
         output_fps: Fraction | None = None) -> RenderOutcome:
    """跑渲染器。只有真的换了帧率才把第 4 个参数传下去 ——
    老渲染器/测试替身是 3 参数签名，不能因为"没选帧率"就炸。"""
    try:
        if output_fps is None:
            return renderer(plan, graph, output)
        return renderer(plan, graph, output, fps_text(output_fps))
    except RenderFailed:
        raise
    except Exception as exc:  # noqa: BLE001 —— 渲染层的报错已经是人话了，原样传上去
        raise RenderFailed(str(exc)) from exc


def _notify(on_status, value: str) -> None:
    if on_status:
        on_status(value)
