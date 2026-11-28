"""时间轴 → FFmpeg 滤镜图（装配）。

这是个纯函数模块：只生成滤镜字符串，不执行任何东西。
好处是能单独测，也能直接把结果打印出来给人看。

滤镜图长这样：
    [0:v] 源视频 → 缩放到画布 → [v0]
    [1:v] 空镜素材 → 裁到区间长度 → 适配画布 → [b0]
    [v0][b0] overlay 覆盖 → [v1]
    [v1] 加字幕 → [vout]

音频链在 audio.py —— 那块自己就够大，而且坑完全不一样。

几个必须记住的坑（都实测过）：
  · overlay 的 eof_action 必须写 repeat。写 endall 会把主视频砍短，整条片子废掉。
  · 空镜链必须统一帧率，否则会时序漂移，越到后面越偏。
  · 每段链结尾必须贴输出标签，忘了贴 FFmpeg 不报错，overlay 会静默退化。
"""

from dataclasses import dataclass, field

from ...domain.render.models import (
    BLUR_BG,
    COVER_CROP,
    CONTAIN_LETTERBOX,
    MAX_LOOP_TIMES,
    SOLID_BG,
    BrollSpec,
    Material,
    RenderPlan,
    loop_times,
    seconds,
)
# NORMALIZE_OFF 一起转出来：它原来就在这个模块里，外面可能还在按旧地址拿
from . import fast_seek
from .audio import build_audio_chain
from .errors import GraphError
from .overlays import (collect_inputs, huazi_frame_steps, huazi_steps,
                       overlay_steps, row_effect_steps)


@dataclass
class FilterGraph:
    """生成结果。inputs 是"滤镜里引用的输入顺序"，不是命令行顺序。"""

    filter_complex: str
    video_label: str
    audio_label: str | None
    inputs: list[str] = field(default_factory=list)
    workdir: str | None = None
    #: 成片精确时长（秒）。输出加 -t，保证视频/音频/容器都按 frame_count 收尾。
    duration_sec: float | None = None
    #: 输入侧快进：>0 时命令行在 base 那个 `-i` 前插 `-ss`（只对 base 一路生效）。
    seek_sec: float = 0.0
    #: 要加 `-ss` 的输入下标；其它输入（空镜/BGM/贴图）一律不加。
    seek_input: int | None = None
    #: 快进那次渲染失败时退回的旧式图（开快进才生成；关快进是 None）。
    fallback: "FilterGraph | None" = None

    def command_args(self, filter_script: str | None = None) -> list[str]:
        """命令行参数；filter_script 给了就把滤镜图放文件里（长片会超 Windows 上限）。"""
        args: list[str] = []
        for index, path in enumerate(self.inputs):
            if index == self.seek_input and self.seek_sec > 0:
                args.extend(["-ss", f"{self.seek_sec:.6f}"])
            args.extend(["-i", path])
        if filter_script:
            args.extend(["-/filter_complex", filter_script])
        else:
            args.extend(["-filter_complex", self.filter_complex])
        args.extend(["-map", f"[{self.video_label}]"])
        if self.audio_label:
            args.extend(["-map", f"[{self.audio_label}]"])
        if self.duration_sec and self.duration_sec > 0:
            args.extend(["-t", f"{self.duration_sec:.6f}"])
        return args

    def readable(self) -> str:
        """把滤镜图排成一行一句，方便人看和排查。"""
        return "\n".join(
            part.strip() for part in self.filter_complex.split(";") if part.strip()
        )


def build_graph(plan: RenderPlan, base_path: str, material_paths: dict[str, str],
                seek=fast_seek.AUTO) -> FilterGraph:
    """把渲染计划翻译成滤镜图。

    `seek` 默认 AUTO：按 `CUT_FAST_SEEK` 自动判断；测试可以显式传 None（强制旧路径）
    或一个 SeekPlan（强制快进）。开快进时同时拼一张旧式图挂在 `fallback` 上，
    渲染失败（runner 抛 RenderFailed 时）可以原地退回旧路径，只多拼一次字符串、不做 IO。
    """
    resolved = fast_seek.plan_for(plan) if seek is fast_seek.AUTO else seek
    graph = _assemble(plan, base_path, material_paths, resolved)
    if resolved is not None:
        graph.fallback = _assemble(plan, base_path, material_paths, None)
    return graph


def _assemble(plan: RenderPlan, base_path: str, material_paths: dict[str, str],
              seek: "fast_seek.SeekPlan | None") -> FilterGraph:
    (inputs, texture_indices, huazi_indices, huazi_frame_indices,
     effect_indices) = collect_inputs(plan, base_path, material_paths)
    steps: list[str] = []

    base_video = _base_video_chain(plan, steps, seek)
    video_label = _broll_chains(plan, steps, base_video)
    # 粒子贴图先叠、字幕后叠：贴图压不住白字，字始终保持清楚（和剪映观感一致）
    video_label = _texture_steps(plan, steps, video_label, texture_indices)
    video_label = _subtitle_step(plan, steps, video_label)
    # 花字行已经不在 ASS 里了，这里把它们的 PNG 叠上去（和字幕同一层高度）
    video_label = huazi_steps(plan, steps, video_label, huazi_indices)
    # 带动画的花字行：入场动画段是烘焙好的帧序列，静止段已经在前一步当 PNG 叠了
    video_label = huazi_frame_steps(plan, steps, video_label, huazi_frame_indices)
    # 整行特效（金粉/冰雪）：这些行的字不烧 ASS，整行由烘焙帧负责
    video_label = row_effect_steps(plan, steps, video_label, effect_indices)
    video_label = _overlay_steps(plan, steps, video_label)
    audio_label = build_audio_chain(
        plan, steps, None if seek is None else seek.audio_skip_sec)

    return FilterGraph(
        filter_complex=";\n".join(steps),
        video_label=video_label,
        audio_label=audio_label,
        inputs=inputs,
        workdir=plan.workdir(),
        duration_sec=float(plan.base.frame_count) / float(plan.fps),
        seek_sec=0.0 if seek is None else seek.offset_sec,
        seek_input=None if seek is None else seek.base_input,
    )


def _texture_steps(plan: RenderPlan, steps: list[str], video_label: str,
                   texture_indices: dict[str, int]) -> str:
    """把每行金粉/冰雪的序列 overlay 叠到画面上，只在它那一段时间显示。"""
    current = video_label
    for index, overlay in enumerate(plan.texture_overlays):
        source = texture_indices.get(overlay.id)
        if source is None:
            continue
        start = seconds(overlay.start_frame, plan.fps)
        end = seconds(overlay.end_frame, plan.fps)
        steps.append(f"[{source}:v]format=rgba,"
                     f"setpts=PTS-STARTPTS+{start}/TB[vt{index}]")
        steps.append(
            f"[{current}][vt{index}]overlay={overlay.x}:{overlay.y}:"
            f"eof_action=pass:enable='between(t,{start},{end})'[vtex{index}]")
        current = f"vtex{index}"
    return current


def _subtitle_step(plan: RenderPlan, steps: list[str], video_label: str) -> str:
    """烧字幕。描边、阴影、定位都是 libass 原生能力，drawtext 做不好这些。

    fontsdir 必须是相对目录名（见 domain/render/models.py 的 AssSpec 说明），
    字体文件由 fonts.py 提前拷进工作目录。
    """
    if plan.subtitles is None:
        return video_label

    options = f"ass={plan.subtitles.filename}"
    if plan.subtitles.fontsdir:
        options = f"{options}:fontsdir={plan.subtitles.fontsdir}"

    steps.append(f"[{video_label}]{options}[vsub]")
    return "vsub"


def _base_video_chain(plan: RenderPlan, steps: list[str],
                      seek: "fast_seek.SeekPlan | None" = None) -> str:
    """源视频裁掉开头不要的部分，再缩放到画布。

    用 pad 不用 crop —— 绝不裁掉主播的头。

    2026-11-13 起工程 fps 和源片 fps 解耦：trim 帧号要先换回**源帧**；
    trim 之后插 `fps=<工程fps>` 归一化速率、再按工程帧数截断。
    源片 fps == 工程 fps（旧工程）时这些 pass 一个都不插，滤镜串和以前逐字节一样。

    快进（seek 非 None）时输入已经用 `-ss` 定位到起点帧，所以这里只按"保留多少源帧"
    截断，不再写 `trim=start_frame` —— 两处都裁会少截一段。

    有剪辑切点时走 trim+concat（见 _clipped_video_chain），fast_seek 会先退回旧路，
    所以这里 seek 一定是 None。
    """
    if plan.base.clips:
        return _clipped_video_chain(plan, steps)

    base = plan.base
    parts: list[str] = []
    if seek is None:
        start, end = fast_seek.base_trim_frames(plan)
        # 源片两头都要裁：起点是 in_frame，终点是 in_frame + 成片帧数。
        # 只裁起点会让 base.out_frame 之后的画面继续渲进来，分段渲染/总时长不变都会被破坏。
        if start > 0:
            parts.append(f"trim=start_frame={start}:end_frame={end}")
        else:
            parts.append(f"trim=end_frame={end}")
    else:
        parts.append(f"trim=end_frame={seek.count_src_frames}")
    parts.append("setpts=PTS-STARTPTS")
    parts.extend(_rate_parts(plan, base.frame_count))
    parts.extend(_base_canvas_parts(plan))

    steps.append(f"[{base.source_index}:v]" + ",".join(parts) + "[v_base]")
    return "v_base"


def _clipped_video_chain(plan: RenderPlan, steps: list[str]) -> str:
    """有切点：每段先 trim 到源片对应位置，再用 concat 接起来。

    每段都按"换源帧 → 归一化帧率 → 按这段成片帧数截断"处理，和整段渲染同一个口径，
    所以每段帧数精确等于 timeline_end - timeline_start，总帧数不会因换算漂一帧。
    concat 出来的标签仍叫 v_base，后面的空镜/字幕链一行都不用改。
    """
    labels = []
    for index, clip in enumerate(plan.base.clips):
        parts = [_trim_parts(plan, clip)]
        parts.append("setpts=PTS-STARTPTS")
        parts.extend(_rate_parts(plan, clip.frame_count))
        steps.append(f"[{plan.base.source_index}:v]" + ",".join(parts)
                     + f"[vc{index}]")
        labels.append(f"[vc{index}]")

    steps.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[vc]")
    steps.append("[vc]" + ",".join(_base_canvas_parts(plan)) + "[v_base]")
    return "v_base"


def _trim_parts(plan: RenderPlan, clip) -> str:
    """这一段在源片里的 trim。源片开头那段只写终点，和整段渲染的写法一致。"""
    start, end = fast_seek.source_trim_frames(plan, clip.source_in, clip.source_out)
    if start > 0:
        return f"trim=start_frame={start}:end_frame={end}"
    return f"trim=end_frame={end}"


def _rate_parts(plan: RenderPlan, frame_count: int) -> list[str]:
    """帧率不一致时的归一化：转成工程 fps，再按需要的工程帧数截断（round 可能差一帧）。"""
    source_fps = plan.base.source_fps or float(plan.fps)
    if abs(source_fps - float(plan.fps)) <= 1e-6:
        return []
    return [f"fps={plan.fps}", "setpts=PTS-STARTPTS",
            f"trim=end_frame={frame_count}", "setpts=PTS-STARTPTS"]


def _base_canvas_parts(plan: RenderPlan) -> list[str]:
    """把源片塞进画布：等比缩小 + 补边，不裁头。

    用 force_original_aspect_ratio 而不是按探测尺寸写死宽高：
    带旋转元数据/SAR 的素材（手机竖拍常见）ffmpeg 会先自动旋转，
    探测到的宽高和真实画面可能对不上，写死宽高会把画面拉扁（用户报的"空镜变形"）。
    """
    canvas = plan.canvas
    return [
        f"scale={canvas.width}:{canvas.height}:force_original_aspect_ratio=decrease",
        f"pad={canvas.width}:{canvas.height}:(ow-iw)/2:(oh-ih)/2:color={canvas.background}",
        "setsar=1",
    ]


def _broll_chains(plan: RenderPlan, steps: list[str], base_label: str) -> str:
    """一段一段往上盖。每段产出唯一标签，方便出错时定位。"""
    current = base_label

    for index, broll in enumerate(plan.sorted_brolls()):
        material = plan.material_of(broll)
        _validate_broll(plan, broll, material, index)

        steps.append(_material_chain(plan, broll, material, index))
        steps.append(_overlay_step(plan, broll, current, index))
        current = f"v{index + 1}"

    return current


def _available_frames(plan: RenderPlan, material: Material) -> int:
    """素材按成片帧率换算后有多少帧可用（先转帧率，再数帧）。"""
    frames = max(1, material.available_frames - material.start_frame)
    if material.fps > 0 and plan.fps > 0 and abs(material.fps - float(plan.fps)) > 1e-6:
        frames = max(1, round(frames * float(plan.fps) / material.fps))
    return frames


def _validate_broll(plan: RenderPlan, broll: BrollSpec, material: Material, index: int) -> None:
    label = f"第 {index + 1} 个空镜（{broll.id}）"

    if broll.frame_count <= 0:
        raise GraphError(f"{label}的起止时间反了")
    if broll.end_frame > plan.base.frame_count:
        raise GraphError(
            f"{label}超出了视频长度（视频共 {plan.base.frame_count} 帧，"
            f"这段要到第 {broll.end_frame} 帧）"
        )

    available = _available_frames(plan, material)
    times = loop_times(broll.frame_count, available)
    if times > MAX_LOOP_TIMES:
        raise GraphError(
            f"{label}要盖 {broll.frame_count} 帧，但素材只有 {available} 帧，"
            f"得循环 {times} 次，画面会明显重复。请换一个长一点的素材"
        )


def _material_chain(plan: RenderPlan, broll: BrollSpec, material: Material, index: int) -> str:
    """把素材处理成"长度正好等于区间长度、尺寸正好等于画布"的一段。

    顺序很重要：**先转成成片帧率、再按成片帧数裁**。素材 30fps、成片 25fps 时，
    按素材帧数裁 36 帧只有 1.2 秒，而成片这 36 帧是 1.44 秒 —— 差出来的尾帧
    会冻在最后一帧（用户报的"一跳一跳"）。转完帧率再裁，帧数才是成片的帧数。
    """
    parts: list[str] = []

    if material.start_frame > 0:
        parts.append(f"trim=start_frame={material.start_frame}")
        parts.append("setpts=PTS-STARTPTS")

    parts.append(f"fps={plan.fps}")
    parts.append("setpts=PTS-STARTPTS")
    available = _available_frames(plan, material)
    times = loop_times(broll.frame_count, available)
    if times > 0:
        parts.append(f"loop=loop={times}:size={available - 1}:start=0")

    parts.append(f"trim=end_frame={broll.frame_count}")
    parts.append("setpts=PTS-STARTPTS")
    # 把素材整条推到空镜的起点。**这一步不能省**：overlay 的第二个输入是从时间轴
    # 第 0 帧就被一路消费的，不推的话等空镜真正出现时素材早就放完了，
    # eof_action=repeat 会让整段空镜定格在素材的最后一帧（画面是静的，不报错）。
    # 必须 round：秒数除不尽（1745/30=58.16666…），不加 round 会把 tick 数截断，
    # 素材整整错开一帧。ceil 也不行 —— 秒数本身是四舍五入过的，859 会舍、1745 会进，
    # 两个方向都得上取整就必然错一边。round 才能咬回那个整数 tick。
    parts.append(f"setpts=PTS+round({seconds(broll.start_frame, plan.fps)}/TB)")
    parts.append(_fit_filters(plan, broll, material, index))

    # 必须带上输出标签，否则这条链会被当成独立输出流，而 overlay 拿不到输入
    return f"[{material.source_index}:v]" + ",".join(parts) + f"[b{index}]"


def _fit_filters(plan: RenderPlan, broll: BrollSpec, material: Material, index: int) -> str:
    """按适配方式把素材铺到画布上。尺寸来自素材本身，不是假设。

    约定：只返回滤镜串，不带输出标签 —— 标签统一由 _material_chain 贴。
    """
    canvas = plan.canvas
    target = (canvas.width, canvas.height)

    if broll.fit_mode == COVER_CROP:
        # 不按探测尺寸写死宽高：force_original_aspect_ratio 会按**真实解码画面**
        # 保持比例放大再居中裁切。带旋转元数据/SAR 的素材不会再把脸拉扁。
        return (f"scale={canvas.width}:{canvas.height}"
                f":force_original_aspect_ratio=increase,"
                f"crop={canvas.width}:{canvas.height},setsar=1")

    if broll.fit_mode == BLUR_BG:
        # 底层放大模糊铺满，上层等比缩放居中叠上去
        return (f"split=2[b{index}fg][b{index}tmp];"
                f"[b{index}tmp]scale={canvas.width}:{canvas.height}"
                f":force_original_aspect_ratio=increase,"
                f"crop={canvas.width}:{canvas.height},gblur=sigma=32[b{index}bg];"
                f"[b{index}fg]scale={canvas.width}:{canvas.height}"
                f":force_original_aspect_ratio=decrease[b{index}fs];"
                f"[b{index}bg][b{index}fs]overlay=(W-w)/2:(H-h)/2,setsar=1")

    if broll.fit_mode in (CONTAIN_LETTERBOX, SOLID_BG):
        return (f"scale={canvas.width}:{canvas.height}"
                f":force_original_aspect_ratio=decrease,"
                f"pad={canvas.width}:{canvas.height}:(ow-iw)/2:(oh-ih)/2"
                f":color={broll.background},setsar=1")

    raise GraphError(f"不认识的画面适配方式：{broll.fit_mode}")


def _overlay_step(plan: RenderPlan, broll: BrollSpec, base_label: str, index: int) -> str:
    """盖上去。时间条件用帧号判定，不用秒 —— 避免浮点误差导致差一帧。"""
    within = f"between(n,{broll.start_frame},{broll.end_frame - 1})"
    return (f"[{base_label}][b{index}]overlay=0:0"
            f":enable='{within}'"
            f":eof_action=repeat"
            f"[v{index + 1}]")


def _overlay_steps(plan: RenderPlan, steps: list[str], video_label: str) -> str:
    """角标/警示语的叠加在 overlays.py；这里只留一行是为了让链路顺序一眼看完。"""
    return overlay_steps(plan, steps, video_label)
