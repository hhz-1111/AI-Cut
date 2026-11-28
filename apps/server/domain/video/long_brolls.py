"""把过长的空镜粗镜头切成几段细镜头。

从 detector.py 拆出来的原因：检测编排放进去会超过 300 行（AGENTS §2.2）；
这里只做"一个长镜头怎么切成几段"，不关心检测流程。

细切只对**要换的空镜**做：讲话镜头是原片保留的，切它没有意义。
细切后的段各自成为一个配镜单元，所以用户看到的是"每个动作一段"。

最长时长从 DetectionConfig.max_broll_sec 读（config/app.json 的 detection 段），
这里不许再写死 4.0 —— 用户抱怨过阈值"很僵硬"。

**2026-11-22（3.3）**：细切出来的每段要重新看一眼画面，不再原样继承父镜头那一份
scene —— 一个 6 秒粗镜头里"室内对手机练习"和"室外走路背影"拿同一个标签，配镜
就会永远按前半段的语义挑素材（doc-A B3：走路背影永远进不了候选池）。补标只对
"非讲话 + 超长 + 切出多段"的镜头做，并且全片有总量上限：每多问一次模型都是钱。
"""

from typing import Protocol

from ..timeline.timecode import parse_fps, sec_to_frame
from .brolls import DetectionConfig, Shot


class PieceDescriber(Protocol):
    """给细切出的一段重新看一眼画面，返回 (kind, scene, score)。

    实现在调用方（infra 的分类器 + domain 的裁决规则）；domain 这里只认这个约定，
    不 import 基础设施（AGENTS §2.4）。
    """

    def __call__(self, video: str, shot: Shot, fps) -> tuple[str, str, float]: ...


def split_long_brolls(video: str, fps, shots: list[Shot], kinds: list[str],
                      scenes: list[str], scores: list[float],
                      detect_fine_shots, keep_kinds: tuple,
                      settings: DetectionConfig,
                      describe_piece: PieceDescriber | None = None):
    """返回细切后的 (shots, kinds, scenes, scores)，四段一一对应。

    不给 describe_piece 时保持老行为：细切段继承父镜头的 kind/scene/score。
    给了就逐段重新判（scene 是"走路背影"能不能拿到自己标签的关键），
    每段一次调用、全片最多 `settings.max_relabel_shots` 次。
    """
    max_frames = sec_to_frame(settings.max_broll_sec, parse_fps(fps))
    rows: list[tuple[Shot, str, str, float]] = []
    budget = settings.max_relabel_shots

    for shot, kind, scene, score in zip(shots, kinds, scenes, scores):
        if kind in keep_kinds or shot.frames <= max_frames:
            rows.append((shot, kind, scene, score))
            continue
        pieces = _fine_pieces(video, fps, shot, detect_fine_shots, max_frames)
        new_rows, budget = _relabeled_rows(video, fps, pieces, kind, scene, score,
                                           describe_piece, budget)
        rows += new_rows

    return ([row[0] for row in rows], [row[1] for row in rows],
            [row[2] for row in rows], [row[3] for row in rows])


def _relabeled_rows(video: str, fps, pieces: list[Shot], kind: str, scene: str,
                    score: float, describe_piece: PieceDescriber | None,
                    budget: int) -> tuple[list[tuple[Shot, str, str, float]], int]:
    """逐段补标；没补标器/预算用完/调用失败都沿用父镜头的值（检测不能因此挂掉）。"""
    rows: list[tuple[Shot, str, str, float]] = []
    for piece in pieces:
        if describe_piece is None or budget <= 0:
            rows.append((piece, kind, scene, score))
            continue
        budget -= 1
        try:
            piece_kind, piece_scene, piece_score = describe_piece(video, piece, fps)
        except Exception:  # noqa: BLE001 —— 补标是锦上添花，失败退回继承值
            rows.append((piece, kind, scene, score))
            continue
        rows.append((piece, str(piece_kind), str(piece_scene), float(piece_score)))
    return rows, budget


def _fine_pieces(video: str, fps, shot: Shot, detect_fine_shots,
                 max_frames: int) -> list[Shot]:
    """在粗镜头自己的区间里找内部边界；找不到边界时就按最长时长均分兜底。"""
    edges = {shot.start_frame, shot.end_frame}
    edges |= {inner.start_frame
              for inner in detect_fine_shots(video, shot.start_frame, shot.end_frame, fps)
              if shot.start_frame < inner.start_frame < shot.end_frame}

    ordered = sorted(edges)
    pieces = [Shot(start_frame=a, end_frame=b) for a, b in zip(ordered, ordered[1:])]
    return [part for piece in pieces for part in _even_split(piece, max_frames)]


def _even_split(shot: Shot, max_frames: int) -> list[Shot]:
    """把一段均分成 ceil(帧数/上限) 段，每段都不超上限。

    均分而不是按上限硬切：硬切会留下一个只有几帧的尾巴，看着像闪了一下。
    """
    count = -(-shot.frames // max_frames)
    base, extra = divmod(shot.frames, count)
    pieces: list[Shot] = []
    cursor = shot.start_frame

    for index in range(count):
        end = cursor + base + (1 if index < extra else 0)
        pieces.append(Shot(start_frame=cursor, end_frame=end))
        cursor = end
    return pieces
