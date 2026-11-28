"""音频链：原声、BGM、闪避、混音。

和画面链分开是有意的：这边全是音频的坑（atrim 的参数名、amix 的 normalize、
sidechaincompress 的输入个数），跟画面那边完全不是一回事。

几个必须记住的坑（都实测过，见 docs/ENV_VERIFIED.md）：
  · amix 必须加 normalize=0，不然音量会被莫名其妙压低。
  · atrim 只有 start（秒）和 duration，没有 start_frame（那是 trim 的）。
  · sidechaincompress 要两个输入：前面是要被压的 BGM，后面是原声那份触发源。
    少了触发源，ffmpeg 会报 "Filter 'asplit' has output 1 unconnected"。
"""

from ...domain.render.models import BgmSpec, RenderPlan, seconds
from ...domain.timeline.timecode import frame_to_sec
from .errors import GraphError

NORMALIZE_OFF = "normalize=0"


def build_audio_chain(plan: RenderPlan, steps: list[str],
                      base_skip_sec: float | None = None) -> str | None:
    """有音源就拼音频链，没有就返回 None（无声源片也得能出片）。

    原声可能不存在（无声源片），这时候就只有 BGM。
    闪避需要原声做触发源，没原声就用不了闪避。

    `base_skip_sec` 是输入侧 `-ss` 快进时传进来的"原声已经跳过了多少秒"：
    None = 老路径（滤镜串逐字节不变）；0 = 跳过整段起点（不用再裁起点）；
    >0 = seek 点比旧起点早，补裁这点残差，保持和旧路径一样的音画相对关系。
    """
    if not plan.base.has_audio and not plan.bgms:
        return None

    split = bool(_ducking_bgms(plan))
    mixed: list[str] = []

    if plan.base.has_audio:
        _voice_chain(plan, steps, with_split=split, base_skip_sec=base_skip_sec)
        mixed.append("voice")

    for index, bgm in enumerate(plan.bgms):
        if not _wants_bgm(plan, bgm):
            continue
        steps.append(_bgm_chain(plan, bgm, index, with_duck_src=split))
        mixed.append(f"bgm{index}")

    return _mix_step(steps, mixed)


def _ducking_bgms(plan: RenderPlan) -> list[BgmSpec]:
    """要闪避、而且有触发源的 BGM。

    没开闪避的 BGM 不能给原声加 asplit —— 分出来的 [duck_src] 没人接，
    ffmpeg 会直接报 "Filter 'asplit' has output 1 unconnected" 罢工。
    """
    if not plan.base.has_audio:
        return []
    return [bgm for bgm in plan.bgms if bgm.ducking]


def _wants_bgm(plan: RenderPlan, bgm: BgmSpec) -> bool:
    """这条 BGM 要不要真的混进去。它自己那一段没长度就跳过。

    BGM 比原声长没关系，amix 的 duration=first 会把它裁掉。
    start_frame > 0 是允许的：段渲染可能从 BGM 中间开始，用 adelay 放回位置。
    """
    return (bgm.end_frame > max(bgm.start_frame, 0)
            and bgm.start_frame < plan.base.frame_count)


def _mix_step(steps: list[str], mixed: list[str]) -> str:
    """把几条音轨混成一条。

    标签必须来自真正加进 steps 的链路 —— 给没生成的链路贴标签，
    ffmpeg 要么报错，要么静默把整个音频链丢掉。
    """
    if not mixed:
        raise GraphError("没有任何音轨可以处理")

    steps.append(
        f"[{']['.join(mixed)}]amix=inputs={len(mixed)}"
        f":duration=first:{NORMALIZE_OFF}:dropout_transition=0,"
        f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[aout]"
    )
    return "aout"


def _voice_chain(plan: RenderPlan, steps: list[str], with_split: bool,
                 base_skip_sec: float | None = None) -> None:
    """原声：裁掉开头不要的、统一响度。有 BGM 要闪避时，复制一份当触发源。

    约定：parts 里只放滤镜本身，输出标签在最后统一贴。
    标签一旦进了 parts，join 时会被塞进逗号中间，FFmpeg 会当成空滤镜名。
    有剪辑切点时走分段裁剪+concat（见 _clipped_voice_chain）。
    """
    if plan.base.clips and base_skip_sec is None:
        _clipped_voice_chain(plan, steps, with_split)
        return

    base = plan.base
    parts: list[str] = []
    length = seconds(base.frame_count, plan.fps)

    # 原声和视频必须裁成同样长：只裁起点会让音轨跑到源片 EOF，容器时长按音轨算，
    # "125 帧片段"就变成"125 帧画面 + 多余声音"，违反总时长不变。
    parts.append(_trim_start_part(base, plan, length, base_skip_sec))
    parts.append("asetpts=PTS-STARTPTS")

    parts.append(f"loudnorm=I={base.loudness_target}:TP={base.loudness_peak}:LRA=11")

    if with_split:
        parts.append("asplit=2[voice][duck_src]")
        steps.append(f"[{base.source_index}:a]" + ",".join(parts))
        return

    steps.append(f"[{base.source_index}:a]" + ",".join(parts) + "[voice]")


def _clipped_voice_chain(plan: RenderPlan, steps: list[str],
                         with_split: bool) -> None:
    """有切点：每段按源片位置裁一段声音，concat 接起来，再对整条做一次响度统一。

    loudnorm 必须在 concat 之后做一次：逐段做会让每段音量各自归一化，
    段与段之间忽大忽小（用户一定听得出来）。
    """
    base = plan.base
    labels = []
    for index, clip in enumerate(base.clips):
        length = seconds(clip.frame_count, plan.fps)
        if clip.source_in > 0:
            trim = (f"atrim=start={seconds(clip.source_in, plan.fps)}"
                    f":duration={length}")
        else:
            trim = f"atrim=duration={length}"
        steps.append(f"[{base.source_index}:a]{trim},asetpts=PTS-STARTPTS[ac{index}]")
        labels.append(f"[ac{index}]")

    steps.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[ac]")
    loud = f"loudnorm=I={base.loudness_target}:TP={base.loudness_peak}:LRA=11"
    if with_split:
        steps.append(f"[ac]{loud},asplit=2[voice][duck_src]")
        return
    steps.append(f"[ac]{loud}[voice]")


def _trim_start_part(base, plan: RenderPlan, length: float,
                     base_skip_sec: float | None) -> str:
    """原声起点裁剪这一句。

    老路径（base_skip_sec=None）必须和以前逐字节一样；快进路径只补 seek 残差。
    """
    if base_skip_sec is None:
        if base.start_frame > 0:
            # 注意：atrim 没有 start_frame（那是 video 的 trim 才有），要用 start=<秒>
            return (f"atrim=start={seconds(base.start_frame, plan.fps)}"
                    f":duration={length}")
        return f"atrim=duration={length}"
    if base_skip_sec > 1e-6:
        return f"atrim=start={base_skip_sec:.6f}:duration={length}"
    return f"atrim=duration={length}"


def _bgm_chain(plan: RenderPlan, bgm: BgmSpec, index: int, with_duck_src: bool) -> str:
    """BGM：裁到区间长度、淡入淡出、调音量，需要时挂闪避。

    with_duck_src 是"原声那份触发源在不在"，跟这条 BGM 开不开闪避是两码事。
    """
    frame_count = bgm.end_frame - bgm.start_frame
    length = seconds(frame_count, plan.fps)
    parts: list[str] = []

    # 段渲染从 BGM 中间开始时，先从素材里裁到对应位置；整片渲染 trim_start=0，行为不变。
    if bgm.trim_start_frame > 0:
        parts.append(f"atrim=start={seconds(bgm.trim_start_frame, plan.fps)}:duration={length}")
    else:
        # atrim 没有 end_frame，要用 duration=<秒>
        parts.append(f"atrim=duration={length}")
    parts.append("asetpts=PTS-STARTPTS")

    if bgm.fade_in_frames > 0:
        parts.append(f"afade=t=in:st=0:d={seconds(bgm.fade_in_frames, plan.fps)}")
    if bgm.fade_out_frames > 0:
        start = seconds(frame_count - bgm.fade_out_frames, plan.fps)
        parts.append(f"afade=t=out:st={start}:d={seconds(bgm.fade_out_frames, plan.fps)}")

    parts.append(f"volume={bgm.gain_db}dB")

    # 整片渲染 start=0；段渲染里 BGM 可能从片段中间才开始，不能丢掉。
    if bgm.start_frame > 0:
        delay_ms = round(float(frame_to_sec(bgm.start_frame, plan.fps)) * 1000)
        parts.append(f"adelay=delays={delay_ms}:all=1")

    if bgm.ducking and with_duck_src:
        # sidechaincompress 要两个输入：前面是 BGM，后面是原声那份触发源。
        # 少了 [duck_src] 这个前缀，ffmpeg 会报 "Filter 'asplit' has output 1 unconnected"。
        parts.append(f"[duck_src]sidechaincompress=threshold={bgm.duck_threshold}"
                     f":ratio={bgm.duck_ratio}"
                     f":attack={bgm.duck_attack_ms}"
                     f":release={bgm.duck_release_ms}")

    return f"[{bgm.source_index}:a]" + ",".join(parts) + f"[bgm{index}]"
