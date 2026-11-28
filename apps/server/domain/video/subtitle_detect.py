"""按成片帧区间从源片文案里取字幕行（只算，不写时间轴）。

「识别当前空镜段字幕」和「整片重建字幕」共用同一套块边界规则
（`subtitle_plan.subtitle_lines`）：开头被切的整句照烧、结尾超出太多的整句不烧、
块内最后一条完整句拉满块尾。这里只多做两件事：收边 + 去掉 id ——
id 由前端字幕草稿发，避免和工程里已有的 `se_N` 撞号（前端拿 id 当 key）。
"""

from .script import VideoScript
from .subtitle_plan import subtitle_lines


def lines_in_range(script: VideoScript, start_frame: int, end_frame: int,
                   fps: float = 30.0) -> list[dict]:
    """取 `[start_frame, end_frame)` 覆盖的上屏行，返回 `{start_frame,end_frame,text}`。

    `script` 必须是**工程帧**口径（调用方先用 `script_at_fps` 换好）；
    `fps` 也是工程帧率，和 `subtitle_lines` 的口径一致。
    """
    rows = subtitle_lines(script, [(int(start_frame), int(end_frame))], fps)
    return [{"start_frame": int(row["start_frame"]),
             "end_frame": int(row["end_frame"]),
             "text": str(row["text"])} for row in rows]
