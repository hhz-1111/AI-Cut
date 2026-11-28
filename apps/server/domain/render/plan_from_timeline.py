"""时间轴 → 施工单。

这是阶段 1 的核心：编辑状态（Timeline）和渲染引擎之间的那道桥。

副作用都在这里，而且是**明确受控**的副作用：
  · 查素材库拿路径（走 AssetResolver 接口）
  · 探测素材拿宽高帧数（走 MediaProbe 接口）
  · 生成字幕 .ass 文件（写到工作目录里）
为什么这几件事都走接口：转换规则是业务，探测和找文件是基础设施。
接口一隔，这里就能用假探测单独测，不用真跑 ffmpeg。
"""

from pathlib import Path

from ..subtitle.style_template import StyleTemplate
from ..timeline import coverage as coverage_check
from ..timeline.clips import ClipError, clips_of, frames_of, has_cuts
from ..timeline.models import Timeline
from ..timeline.timecode import parse_fps
from .assets import (
    MEDIA_AUDIO,
    MEDIA_VIDEO,
    AssetNotFound,
    AssetResolver,
    AssetWrongKind,
    FontProvider,
    MediaProbe,
    asset_id_of,
)
from .models import (
    COVER_CROP,
    FIT_MODES,
    AssSpec,
    BaseSpec,
    BrollSpec,
    Canvas,
    Material,
    OverlaySpec,
    RenderPlan,
    material_key,
)
from .plan_result import PlanResult, plan_warning_text
from .probe_prefetch import prefetch_details
from .rules import PlanWarning, TimelineToPlanError, check_unsupported
from .plan_bgm import bgm_specs
from .subtitle_overlays import overlays_of
from .subtitle_track import subtitle_spec

DEFAULT_CANVAS = (1080, 1920)


def plan_from_timeline(timeline: Timeline, resolver: AssetResolver, probe: MediaProbe,
                       workdir, announce: bool = True, fonts: FontProvider | None = None,
                       style_template: StyleTemplate | None = None,
                       overlay_ids: list[str] | None = None,
                       animation_catalog=None, huazi_catalog=None,
                       effects_usable: bool = False,
                       effect_skip: frozenset | None = None,
                       blocks=None) -> PlanResult:
    """把时间轴翻成施工单。

    返回施工单 + `{素材 id: 文件路径}` + 没生效的设置提醒：
      · 路径表的键有三类 —— 空镜用**施工单素材键**（`asset_id@入点`，同一素材
        不同入点各一条）、源片用 asset_id、BGM 用**音轨 id**，因为渲染器就是
        那么找的（BgmSpec.id 是音轨 id）
      · announce=True 时会顺手打印一段人话提醒（命令行直接看得到）
      · fonts 不给的话，字幕会退回系统字体，出来的字跟剪映不一样
      · style_template 不给就用实测的那套默认样式
      · overlay_ids 是这次导出要叠的角标 id（logo / warning_*），空表示不加
      · animation_catalog 是字幕动画预设表，不给 = 不加动画（老行为）
      · huazi_catalog 是花字样式表，不给 = 不加花字（老行为）
      · effects_usable = 这台机器能烘焙整行特效（金粉/冰雪）；不然退回老动画
      · effect_skip = 烘焙失败的行（`(start_frame, text)`），这些行退回 ASS，
        否则文字会凭空消失
      · blocks = 原片空镜块（不传就读 `timeline.meta["broll_blocks"]`），
        只用来做覆盖检查、只提醒不拦
    """
    builder = _PlanBuilder(timeline, resolver, probe, Path(workdir), fonts,
                           style_template, overlay_ids, animation_catalog,
                           huazi_catalog, effects_usable, effect_skip, blocks)
    plan = builder.build()

    text = builder.warning_text()
    if announce and text:
        print(text)

    return PlanResult(plan=plan, asset_paths=builder.asset_paths(),
                      warnings=builder.warnings)


class _PlanBuilder:
    """边转换边收集：素材、输入下标、提醒。

    做成一个类是因为这几样要一路传下去，塞进参数列表反而看不清。
    """

    def __init__(self, timeline: Timeline, resolver: AssetResolver,
                 probe: MediaProbe, workdir: Path,
                 fonts: FontProvider | None = None,
                 style_template: StyleTemplate | None = None,
                 overlay_ids: list[str] | None = None,
                 animation_catalog=None,
                 huazi_catalog=None,
                 effects_usable: bool = False,
                 effect_skip: frozenset | None = None,
                 blocks=None) -> None:
        self.timeline = timeline
        self.resolver = resolver
        self.probe = probe
        self.workdir = workdir
        self.fonts = fonts
        self.style_template = style_template
        self.overlay_ids = list(overlay_ids or [])
        self.animation_catalog = animation_catalog
        self.huazi_catalog = huazi_catalog
        self.effects_usable = effects_usable
        self.effect_skip = effect_skip or frozenset()
        self.blocks = _coverage_blocks(timeline, blocks)
        self.warnings: list[PlanWarning] = []
        self.materials: dict[str, Material] = {}
        self._source_ids: list[str] = []
        self._paths: dict[str, str] = {}

    def build(self) -> RenderPlan:
        check_unsupported(self.timeline, self.warnings)
        prefetch_details(self.timeline, self.resolver, self.probe)
        overlays = self._overlays()
        plan = RenderPlan(
            canvas=self._canvas(),
            fps=self.timeline.fps,
            base=self._base_spec(),
            materials=self.materials,
            brolls=self._broll_specs(),
            bgms=bgm_specs(self.timeline, self.index_of,
                            lambda asset_id: self.details_of(asset_id, MEDIA_AUDIO)),
            subtitles=self._subtitle_spec(),
            # 角标放最后取下标：输入顺序固定成 源片 → 空镜 → BGM → 角标，
            # 和 graph.py 里 _collect_inputs 的期望一致。
            overlays=self._overlay_specs(),
            texture_overlays=overlays["texture"],
            huazi_overlays=overlays["huazi"],
            row_effects=overlays["row_effect"],
        )
        self._check_coverage(plan)
        return plan

    def _check_coverage(self, plan: RenderPlan) -> None:
        """空镜覆盖问题只提醒、不拦：老工程手动保留原片画面是合法的。"""
        issues = coverage_check.check_brolls(plan.brolls, plan.base.frame_count)
        if self.blocks:
            issues += coverage_check.check_coverage(self.blocks, plan.brolls)
        self.warnings += [PlanWarning(issue.code, issue.message) for issue in issues]

    def warning_text(self) -> str:
        return plan_warning_text(self.warnings)

    def asset_paths(self) -> dict[str, str]:
        """{查找用的 id: 绝对路径}。

        键有三套：空镜是**施工单素材键**（`asset_id@入点`，同一素材不同入点
        各一条，都指向同一个文件）、源片是 asset_id、BGM 是**音轨 id** ——
        渲染器就是那么找的（BgmSpec.id 是音轨 id）。少一套渲染时就会报
        "没有给出文件路径"。
        """
        paths = dict(self._paths)
        for track in self.timeline.audio_tracks:
            if track.kind in ("bgm", "sfx") and track.asset_id in self._paths:
                paths[track.id] = self._paths[track.asset_id]
        return paths

    # ---------- 素材与输入下标 ----------

    def index_of(self, asset_id: str) -> int:
        """渲染器只认"第几个输入"，下标在这里定下来。同一个素材用两次只占一个输入。"""
        if asset_id not in self._source_ids:
            self._source_ids.append(asset_id)
        return self._source_ids.index(asset_id)

    def details_of(self, asset_id: str, kind: str):
        """查素材库 + 探测。两条路都可能报错，报错内容已经是人话了。"""
        label = self.resolver.name_of(asset_id)
        try:
            path = self.resolver.path_of(asset_id)
        except AssetNotFound as exc:
            raise TimelineToPlanError(str(exc)) from exc

        details = self.probe.details_of(path)
        self._paths[asset_id] = path
        self._check_kind(details, kind, label, path)
        return details

    def _check_kind(self, details, kind: str, label: str, path: str) -> None:
        """素材少了要用的那条流就拦住。

        注意：**带音轨的视频可以当 BGM 用**，真实素材库里音乐就常是 MP4。
        所以这里只拦"真的缺东西"：空镜要画面，BGM 要声音。
        拖到渲染才炸的话，用户已经等了几分钟，报错还看不懂。
        """
        missing = ((kind == MEDIA_VIDEO and not details.has_video)
                   or (kind == MEDIA_AUDIO and not details.has_audio))
        if not missing:
            return

        wanted = "视频" if kind == MEDIA_VIDEO else "音频"
        raise AssetWrongKind(f"素材 {label} 要用{wanted}，但这个文件里没有{wanted}：{path}")

    # ---------- 各部分转换 ----------

    def _canvas(self) -> Canvas:
        raw = self.timeline.canvas or {}
        output = self.timeline.output or {}
        width = int(raw.get("w") or output.get("w") or DEFAULT_CANVAS[0])
        height = int(raw.get("h") or output.get("h") or DEFAULT_CANVAS[1])
        return Canvas(width=width, height=height,
                      background=str(raw.get("bg") or output.get("bg") or "black"))

    def _base_spec(self) -> BaseSpec:
        raw = self.timeline.base or {}
        asset_id = str(raw.get("asset_id", ""))
        if not asset_id:
            raise TimelineToPlanError("这个工程没有口播原片，请先指定源视频")

        if raw.get("video_enabled") is False:
            raise TimelineToPlanError(
                "这个工程把源片画面关掉了（只要它的声音），渲染器还不支持这种用法"
            )

        details = self.details_of(asset_id, MEDIA_VIDEO)
        start_frame, frame_count, clips = _source_range(
            raw, self.timeline.duration_frames)
        loudnorm = (raw.get("audio") or {}).get("loudnorm") or {}

        return BaseSpec(
            source_index=self.index_of(asset_id),
            width=details.width,
            height=details.height,
            frame_count=frame_count,
            start_frame=start_frame,
            # 前端写了 audio_muted=true 就是"原声关掉"（BGM/音效照混）：
            # has_audio=False 时音频链只拼 BGM，正好是想要的效果
            has_audio=details.has_audio and not raw.get("audio_muted"),
            loudness_target=float(loudnorm.get("i", -14.0)),
            loudness_peak=float(loudnorm.get("tp", -1.5)),
            # 旧工程没有 source_fps → 0 → graph 按"和工程帧率一样"处理，行为不变
            source_fps=_source_fps_of(raw),
            clips=clips,
        )

    def _broll_specs(self) -> list[BrollSpec]:
        return [self._broll_spec(broll, index)
                for index, broll in enumerate(self.timeline.brolls_sorted())]

    def _broll_spec(self, broll, index: int) -> BrollSpec:
        asset_id = asset_id_of(broll)
        if not asset_id:
            raise TimelineToPlanError(
                f"第 {index + 1} 个空镜（{broll.id}）还没选素材，请先给它指定一段画面"
            )

        src_in_frame = int(broll.asset.get("src_in_frame", 0) or 0)
        details = self.details_of(asset_id, MEDIA_VIDEO)
        key = material_key(asset_id, src_in_frame)
        self._paths[key] = self._paths[asset_id]
        self.materials[key] = Material(
            id=key,
            source_index=self.index_of(key),
            available_frames=details.frame_count,
            width=details.width,
            height=details.height,
            start_frame=src_in_frame,
            fps=_material_fps(details),
        )

        return BrollSpec(
            id=broll.id,
            material_id=key,
            start_frame=broll.start_frame,
            end_frame=broll.end_frame,
            fit_mode=self._fit_mode(broll, index),
            background=str((broll.fit or {}).get("bg") or "black"),
        )

    def _fit_mode(self, broll, index: int) -> str:
        mode = str((broll.fit or {}).get("mode") or COVER_CROP)
        if mode not in FIT_MODES:
            raise TimelineToPlanError(
                f"第 {index + 1} 个空镜（{broll.id}）的画面适配方式「{mode}」渲染器不认，"
                f"支持的是：{'、'.join(FIT_MODES)}"
            )
        return mode

    # ---------- 字幕 ----------

    def _overlay_specs(self) -> list[OverlaySpec]:
        """这次导出要叠的角标。文件路径由 api 层放进路径表。

        没有替换区间时角标不会出现（它只盖在被空镜换掉的画面上），
        所以这种情况直接在提醒里说清楚，免得用户以为开关坏了。
        """
        if not self.overlay_ids:
            return []
        if not self.timeline.brolls:
            self.warnings.append(PlanWarning(
                "OVERLAY_NO_BROLL", "这次没有替换任何空镜，角标和警示语不会出现"))
            return []
        return [OverlaySpec(id=overlay_id, source_index=self.index_of(overlay_id))
                for overlay_id in self.overlay_ids]

    def _subtitle_spec(self) -> AssSpec | None:
        """字幕文件（含工程级样式）。生成细节在 subtitle_track，这里只负责给上下文。

        样式优先用工程里存的 spec；没有就回退全局模板 —— 老工程画面不能变。
        """
        return subtitle_spec(self.timeline, self.workdir, self._canvas_size(),
                             self.timeline.fps, self.fonts, self.style_template,
                             self.warnings, catalog=self.animation_catalog,
                             huazi_catalog=self.huazi_catalog,
                             effects_usable=self.effects_usable,
                             effect_skip=self.effect_skip)

    def _overlays(self) -> dict:
        """字幕的叠加件：贴图 / 花字 / 整行特效（一次算完，共用同一份字幕行）。"""
        return overlays_of(self.timeline, self._canvas_size(), self.style_template,
                           self.animation_catalog, self.huazi_catalog,
                           effects_usable=self.effects_usable,
                           effect_skip=self.effect_skip,
                           advance_of=getattr(self.fonts, 'advance_of', None))

    def _canvas_size(self) -> tuple[int, int]:
        canvas = self._canvas()
        return (canvas.width, canvas.height)


def _source_range(raw: dict, duration_frames: int):
    """成片第 0 帧从源片哪儿开始、成片多长、有没有切点。

    三种情况：
      · 有 clips 且有切点 → 按片段表渲染（graph 走 trim+concat）
      · 有 clips 但只有一段 → 和老的"起点+帧数"完全等价，走老路径
      · 老工程没有 clips → 老算法一个字都不动（滤镜串要逐字节不变）
    """
    try:
        clips = clips_of(raw, duration_frames)
    except ClipError as exc:
        raise TimelineToPlanError(str(exc)) from exc

    if has_cuts(clips):
        return 0, frames_of(clips), tuple(clips)
    if raw.get("clips"):
        return clips[0].source_in, clips[0].frame_count, ()
    in_frame = int(raw.get("in_frame", 0))
    out_frame = int(raw.get("out_frame") or (in_frame + duration_frames))
    return in_frame, out_frame - in_frame, ()


def _source_fps_of(raw: dict) -> float:
    """源片帧率（trim 换算用）；旧工程没有这个字段就返回 0 = 同工程帧率。"""
    value = raw.get("source_fps")
    if value in (None, ""):
        return 0.0
    try:
        return float(parse_fps(value))
    except (ValueError, ZeroDivisionError):
        return 0.0


def _material_fps(details) -> float:
    """素材帧率。探测给的是字符串，29.97/59.94 会是 "30000/1001"；
    直接 float() 会 ValueError（NTSC 素材整片出不了），所以先过 parse_fps。"""
    try:
        return float(parse_fps(details.fps))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _coverage_blocks(timeline, blocks) -> list[tuple[int, int]]:
    """原片空镜块：显式参数优先；否则读 apply 写回时存进 meta 的 broll_blocks。"""
    if blocks is not None:
        return coverage_check.parse_blocks(blocks)
    return coverage_check.parse_blocks((timeline.meta or {}).get("broll_blocks"))
