"""切镜头：把一段视频按画面变化切成若干镜头。

切镜头是为了让"判主播在做什么"变成**逐镜头判断**，而不是在整条时间轴上
到处找点 —— 后者难得多，而且剪出来的边界会歪。

为什么这个文件在 infra：PySceneDetect 是外部库，会换 API、会停更，
必须包一层（AGENTS.md §3.2）。domain 只认"给我一串镜头"这个约定。
"""

import os

from scenedetect import ContentDetector, SceneManager, open_video

from ...domain.video import Shot

# 阈值越低切得越碎。32 是 9 条样片试出来的：能切到真正的硬切，
# 不会把主播晃一下也当切镜
THRESHOLD = 32.0

# 比这个短的镜头并进前一个。半秒（15 帧）：一闪而过的多半是检测噪声，
# 而且 8 帧的门槛实测会切出 0-0、34-35 这种碎片
MIN_SHOT_FRAMES = 15

# 长空镜内部二次细切用的低阈值。**只在已经判成空镜的那个镜头自己的区间里用**，
# 不拿它切全片 —— 全片用 5 会把主播晃一下也切碎，逐镜头分类会跟着稀释。
# 5.0 是椅子动作这种"同一个景、人换了姿势"能切出来的档位。
FINE_THRESHOLD = 5.0

# 细切的最短段。8 帧（约 0.27 秒）比粗切的 15 帧短：动作之间的停顿本来就短，
# 门槛高了会把一个动作和下一动作粘成一段，细切就白做了。
FINE_MIN_SHOT_FRAMES = 8


class PySceneShotDetector:
    """按内容变化切镜头。"""

    def __init__(self, threshold: float = THRESHOLD,
                 min_frames: int = MIN_SHOT_FRAMES) -> None:
        self.threshold = threshold
        self.min_frames = min_frames
        # 同一实例、同一个文件只解码一次。细切会对每个长空镜各调一次，
        # 不缓存的话一条片子里有 10 个长空镜就要整片解码 10 遍。
        self._scene_cache: dict[tuple, list[tuple[int, int]]] = {}

    def __call__(self, video: str, start_frame: int, end_frame: int, fps) -> list[Shot]:
        """切 [start_frame, end_frame) 这一段（检测从第 0 帧开始，整条都切）。

        """
        scenes = self._detect(video, start_frame, end_frame, float(fps))
        return [Shot(start_frame=a, end_frame=b) for a, b in _merge_tiny(scenes, self.min_frames)]

    def _detect(self, video: str, start_frame: int, end_frame: int,
                fps: float) -> list[tuple[int, int]]:
        """用 PySceneDetect 切，再把结果裁到我们要的范围内。"""
        windows = self._scene_cache.get(_cache_key(video, fps, self.threshold))
        if windows is None:
            manager = SceneManager()
            manager.add_detector(ContentDetector(threshold=self.threshold))
            manager.detect_scenes(open_video(str(video)))
            windows = [(start.frame_num, end.frame_num)
                       for start, end in manager.get_scene_list()]
            self._scene_cache[_cache_key(video, fps, self.threshold)] = windows
        return _clip_to_range(windows, start_frame, end_frame)


def _cache_key(video: str, fps: float, threshold: float) -> tuple:
    """文件换了（mtime/大小）或阈值变了，缓存自动作废。"""
    try:
        stat = os.stat(video)
        return (str(video), stat.st_mtime_ns, stat.st_size, fps, threshold)
    except OSError:
        return (str(video), 0, 0, fps, threshold)


def _clip_to_range(windows: list[tuple[int, int]], start: int,
                   end: int) -> list[tuple[int, int]]:
    """把整条片子的镜头表裁到 [start, end)，并且首尾对齐到范围边界。

    不对齐的话会漏掉开头一小段（第一个镜头可能从 0 开始）或者多出范围外的。
    """
    clipped: list[tuple[int, int]] = []

    for window_start, window_end in windows:
        if window_end <= start or window_start >= end:
            continue
        clipped.append((max(window_start, start), min(window_end, end)))

    if not clipped:
        return [(start, end)]

    # 补上开头和结尾的空隙（PySceneDetect 的第一段可能从 0 开始）
    if clipped[0][0] > start:
        clipped.insert(0, (start, clipped[0][0]))
    if clipped[-1][1] < end:
        clipped.append((clipped[-1][1], end))
    return clipped


def _merge_tiny(windows: list[tuple[int, int]], min_frames: int) -> list[tuple[int, int]]:
    """把过短的段丢给前一段（延长前一段的结尾，保持接力关系不断）。

    注意别用"并进前一段再判断长度"的写法 —— 并过之后前一段变长了，
    后面的短段就再也触发不了合并，等于没合并（踩过一次）。
    """
    if not windows:
        return []

    merged = [list(windows[0])]
    for start, end in windows[1:]:
        if end - start < min_frames:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


