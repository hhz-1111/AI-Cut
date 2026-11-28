"""把角标/警示语 PNG 叠到成片上的滤镜链。

单独一块是因为它和空镜叠加的语义不同：
  · 空镜是**逐段换画面**，每段素材长度不同、还要循环补足
  · 角标是**一张透明静帧**，位置已经排好（1080×1920 整画布），
    只要在「被替换的区间」里显示，别的帧完全不出现

坑（都和 docs/HANDOFF.md 第六节同源）：
  · `eof_action` 必须是 `repeat`：单帧 PNG 播完就 EOF，不 repeat 会截断主视频
  · 不要给 PNG 加 `-loop 1`：无限流会让输出时长变成看谁先结束
  · 必须 `format=rgba`：丢了 alpha 透明区会变成黑块
  · 每段链结尾要贴标签，否则 FFmpeg 静默把它当独立输出流
"""

from ...domain.render.models import RenderPlan
from .errors import GraphError


def broll_expression(plan: RenderPlan) -> str:
    """被替换区间的并集，写成 overlay 的 enable 表达式。

    空镜是半开区间，所以结束帧要减一；用帧号 `n` 判定，
    不受浮点时间影响（秒数相减会有差一帧的风险）。
    """
    return "+".join(f"between(n,{broll.start_frame},{broll.end_frame - 1})"
                    for broll in plan.sorted_brolls())


def overlay_steps(plan: RenderPlan, steps: list[str], video_label: str) -> str:
    """按计划里的 overlays 生成缩放 + 叠加步骤，返回新的画面标签。

    只在空镜区间显示：没被替换的地方原片自己还有角标，再叠一遍就是重影。
    """
    if not plan.overlays:
        return video_label

    within = broll_expression(plan)
    if not within:
        return video_label

    canvas = plan.canvas
    current = video_label
    for index, overlay in enumerate(plan.overlays):
        steps.append(
            f"[{overlay.source_index}:v]"
            f"scale={canvas.width}:{canvas.height}:flags=lanczos,"
            f"format=rgba,setsar=1[ov{index}]")
        steps.append(
            f"[{current}][ov{index}]overlay=0:0"
            f":enable='{within}'"
            f":eof_action=repeat"
            f"[vo{index}]")
        current = f"vo{index}"
    return current


def huazi_steps(plan: RenderPlan, steps: list[str], video_label: str,
                indices: dict[str, int]) -> str:
    """花字 PNG 叠层：整画布透明图或逐字烘焙的静止尾帧，各显示各的帧区间。

    坑和角标那套一样（eof_action=repeat、别加 -loop 1、必须 format=rgba）。
    """
    current = video_label
    for index, overlay in enumerate(plan.huazi_overlays):
        source = indices.get(overlay.id)
        if source is None:
            continue
        left = getattr(overlay, "left", 0)
        top = getattr(overlay, "top", 0)
        steps.append(f"[{source}:v]format=rgba,setsar=1[hz{index}]")
        within = f"between(n,{overlay.start_frame},{overlay.end_frame - 1})"
        steps.append(f"[{current}][hz{index}]overlay={left}:{top}"
                     f":enable='{within}'"
                     f":eof_action=repeat[hzo{index}]")
        current = f"hzo{index}"
    return current


def huazi_frame_steps(plan: RenderPlan, steps: list[str], video_label: str,
                      indices: dict[str, int]) -> str:
    """带动画的花字行：把烘焙好的帧序列（带 alpha 的视频）按时间叠上去。"""
    current = video_label
    for index, overlay in enumerate(plan.huazi_frames):
        source = indices.get(overlay.id)
        if source is None:
            continue
        start = overlay.start_frame / float(plan.fps)
        end = overlay.end_frame / float(plan.fps)
        steps.append(f"[{source}:v]format=rgba,setsar=1,"
                     f"setpts=PTS-STARTPTS+{start}/TB[hf{index}]")
        steps.append(f"[{current}][hf{index}]overlay={overlay.left}:{overlay.top}"
                     f":enable='between(t,{start},{end})'"
                     f":eof_action=pass[hfo{index}]")
        current = f"hfo{index}"
    return current


def collect_inputs(plan: RenderPlan, base_path: str,
                    material_paths: dict[str, str],
                    ) -> tuple[list[str], dict[str, int], dict[str, int],
                               dict[str, int], dict[str, int]]:
    """输入顺序由索引决定，必须是 0 开始连续的整数。

    返回 (按顺序的输入路径, 粒子贴图/花字/花字动画/整行特效 的 id → 输入下标)。
    """
    paths: dict[int, str] = {plan.base.source_index: base_path}

    for material in plan.materials.values():
        path = material_paths.get(material.id)
        if not path:
            raise GraphError(
                f"素材 {material.id} 没有给出文件路径，"
                f"请检查素材是否还在原来的位置"
            )
        paths[material.source_index] = path

    for bgm in plan.bgms:
        paths[bgm.source_index] = _require_path(material_paths, bgm.id, f"背景音乐 {bgm.id}")

    for overlay in plan.overlays:
        paths[overlay.source_index] = _require_path(
            material_paths, overlay.id, f"角标 {overlay.id}")

    texture_indices: dict[str, int] = {}
    for overlay in plan.texture_overlays:
        index = len(paths)
        paths[index] = _require_path(material_paths, overlay.id, f"粒子贴图 {overlay.id}")
        texture_indices[overlay.id] = index

    huazi_indices: dict[str, int] = {}
    for overlay in plan.huazi_overlays:
        index = len(paths)
        paths[index] = _require_path(material_paths, overlay.id, f"花字 {overlay.id}")
        huazi_indices[overlay.id] = index

    huazi_frame_indices: dict[str, int] = {}
    for overlay in plan.huazi_frames:
        index = len(paths)
        paths[index] = _require_path(material_paths, overlay.id,
                                     f"花字动画 {overlay.id}")
        huazi_frame_indices[overlay.id] = index

    effect_indices: dict[str, int] = {}
    for overlay in plan.row_effect_frames:
        index = len(paths)
        paths[index] = _require_path(material_paths, overlay.id,
                                     f"整行特效 {overlay.id}")
        effect_indices[overlay.id] = index

    expected = list(range(len(paths)))
    if sorted(paths) != expected:
        raise GraphError(f"输入索引必须是 0..{len(paths) - 1} 连续排列，实际是 {sorted(paths)}")
    return ([paths[index] for index in expected], texture_indices,
            huazi_indices, huazi_frame_indices, effect_indices)


def _require_path(paths: dict, key, label: str) -> str:
    """缺路径不能兜底成空字符串 —— ffmpeg 会把它当成当前目录，报一句看不懂的话。"""
    path = paths.get(key)
    if not path:
        raise GraphError(f"{label} 没有给出文件路径，请检查文件是否还在原来的位置")
    return path


def row_effect_steps(plan: RenderPlan, steps: list[str], video_label: str,
                     indices: dict[str, int]) -> str:
    """整行特效：动画段是带 alpha 的 mov，播完靠 `eof_action=repeat` 停在最后一帧。

    最后那一帧就是 progress=1 的定格态，所以不用再单独给一张静止图。
    """
    current = video_label
    num, den = plan.fps.numerator, plan.fps.denominator
    for index, overlay in enumerate(plan.row_effect_frames):
        source = indices.get(overlay.id)
        if source is None:
            continue
        # 用分数写时间，别用浮点秒：0.033333 之类的舍入会让首/尾多一帧
        start = f"{overlay.start_frame * den}/{num}"
        end = f"{(overlay.end_frame - 1) * den}/{num}"
        steps.append(f"[{source}:v]format=rgba,setsar=1,"
                     f"setpts=PTS-STARTPTS+({start})/TB[fx{index}]")
        steps.append(f"[{current}][fx{index}]overlay={overlay.left}:{overlay.top}"
                     f":enable='between(t,{start},{end})'"
                     f":eof_action=repeat[fxo{index}]")
        current = f"fxo{index}"
    return current
