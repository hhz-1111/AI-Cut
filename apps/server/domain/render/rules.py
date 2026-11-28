"""转换时的报错和提醒，以及"哪些设置渲染器还不支持"的规则。

一条原则：**能悄悄做错的就报错拦住，只是暂时缺失的就提醒**。

  · 变速忽略掉 → 画面时长会错 → 必须拦（画面对不上声音，是最难查的那种错）
  · 字幕样式覆盖忽略掉 → 文字位置/颜色还是默认值 → 提醒就够

每条"不支持"都写在下面的函数里，别撒在各处 —— 以后渲染器支持了，
回来删一处就行。
"""

from dataclasses import dataclass


class TimelineToPlanError(ValueError):
    """这份时间轴转换不成施工单。消息要说人话，指出是哪一段的问题。"""


@dataclass(frozen=True)
class PlanWarning:
    """转换时丢了什么。渲染照样能出片，但用户该知道。"""

    code: str
    message: str
    ref_id: str = ""


def check_unsupported(timeline, warnings: list[PlanWarning]) -> None:
    """把渲染器不支持的设置扫一遍：该拦的拦，该提醒的提醒。

    每一条的形状不一样（有的在空镜上，有的在音轨上），所以拆成几个函数，
    主函数只负责叫它们。
    """
    for index, broll in enumerate(timeline.brolls_sorted()):
        check_broll(broll, index, warnings)
    check_tracks(timeline, warnings)
    check_subtitles(timeline, warnings)
    check_image_overlays(timeline, warnings)


def check_broll(broll, index: int, warnings: list[PlanWarning]) -> None:
    """单个空镜上的设置。label 每次现算，为的是报错能指到具体是哪一段。"""
    label = f"第 {index + 1} 个空镜（{broll.id}）"

    _check_speed(broll, label)
    _check_fit_extras(broll, label, warnings)
    _check_transitions(broll, label, warnings)
    _check_overlays(broll, label, warnings)


def _check_speed(broll, label: str) -> None:
    """变速必须拦住：忽略它就等于画面的时长不对，而且看起来"正常"。"""
    speed = float(broll.asset.get("speed", 1.0) or 1.0)
    if speed != 1.0:
        raise TimelineToPlanError(
            f"{label}设了 {speed} 倍速，渲染器还不支持变速。"
            f"请先把倍速改回 1.0，或者换一段长度合适的素材"
        )


def _check_fit_extras(broll, label: str, warnings: list[PlanWarning]) -> None:
    fit = broll.fit or {}

    offset = fit.get("offset") or {}
    if float(offset.get("x", 0.0) or 0.0) or float(offset.get("y", 0.0) or 0.0):
        warnings.append(PlanWarning(
            "FIT_OFFSET_IGNORED", f"{label}的取景微调暂时没生效，画面会居中铺满", broll.id
        ))

    if float(fit.get("scale", 1.0) or 1.0) != 1.0:
        warnings.append(PlanWarning(
            "FIT_SCALE_IGNORED", f"{label}的缩放暂时没生效，画面会按原始比例铺满", broll.id
        ))

    if (fit.get("ken_burns") or {}).get("enabled"):
        warnings.append(PlanWarning(
            "KEN_BURNS_IGNORED", f"{label}的缓慢推镜（Ken Burns）暂时没生效", broll.id
        ))


def _check_transitions(broll, label: str, warnings: list[PlanWarning]) -> None:
    pairs = ((broll.transition_in, "进入"), (broll.transition_out, "离开"))

    for transition, text in pairs:
        if str((transition or {}).get("type", "none")) != "none":
            warnings.append(PlanWarning(
                "TRANSITION_IGNORED", f"{label}的{text}转场暂时没生效，会是硬切", broll.id
            ))


def _check_overlays(broll, label: str, warnings: list[PlanWarning]) -> None:
    if broll.overlays:
        warnings.append(PlanWarning(
            "OVERLAY_IGNORED",
            f"{label}上面挂了 {len(broll.overlays)} 个贴图（价格牌之类），暂时不会出现",
            broll.id,
        ))


def check_tracks(timeline, warnings: list[PlanWarning]) -> None:
    """音轨上的设置。vo（单独配音）一期不做，直接拦。"""
    for track in timeline.audio_tracks:
        label = f"音轨 {track.id}"

        if track.kind == "vo":
            raise TimelineToPlanError(f"{label}是单独配音，一期还不支持，请先去掉这条音轨")
        if track.kind not in ("bgm", "sfx"):
            raise TimelineToPlanError(f"{label}的类型「{track.kind}」渲染器不认")

        _check_track_extras(track, label, warnings)


def _check_track_extras(track, label: str, warnings: list[PlanWarning]) -> None:
    if track.segments:
        warnings.append(PlanWarning(
            "SEGMENTS_IGNORED", f"{label}的分段音量暂时没生效，全段用一个音量", track.id
        ))

    target_gain = (track.ducking or {}).get("target_gain_db")
    if target_gain is not None:
        warnings.append(PlanWarning(
            "DUCK_TARGET_GAIN_IGNORED",
            f"{label}的闪避目标音量暂时没生效，闪避力度由阈值和压缩比决定",
            track.id,
        ))


def check_subtitles(timeline, warnings: list[PlanWarning]) -> None:
    """字幕样式模板系统还没做，覆盖设置会丢。"""
    subtitles = timeline.subtitles or {}
    if subtitles.get("style_override"):
        warnings.append(PlanWarning(
            "SUBTITLE_STYLE_IGNORED", "这个工程改过字幕样式，暂时会导出成默认样式"
        ))

    legacy = subtitles.get("legacy_cover") or {}
    if str(legacy.get("mode", "none")) not in ("none", ""):
        warnings.append(PlanWarning(
            "LEGACY_COVER_IGNORED", "旧字幕遮盖设置不需要了：空镜是完全替换，旧字幕被盖住"
        ))


def check_image_overlays(timeline, warnings: list[PlanWarning]) -> None:
    if timeline.image_overlays:
        warnings.append(PlanWarning(
            "IMAGE_OVERLAY_IGNORED",
            f"这个工程有 {len(timeline.image_overlays)} 个全局贴图（logo 之类），暂时不会出现",
        ))
