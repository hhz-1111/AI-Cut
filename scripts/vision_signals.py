"""从画面里算信号：这段镜头是"人在说话"还是"空镜"。

为什么放 scripts 不放 apps：这是**实验工具**，用来验证信号到底有没有用。
等结论稳定了，再把有用的部分搬进 apps/server（蓝图 EPIC-8 的 BrollDetector）。

三路信号（对应 PRD §F2.2 的四路，第①路"镜头切分"在 detect_shots.py 已经做了）：

  ① 人脸：这段里有多少比例的采样帧能检出人脸，脸占画面多大
     口播段脸大且稳定；空镜常常没有正脸（或脸很小很远）
  ② 嘴动：下半脸区域相邻帧的平均像素变化
     讲话时嘴一直在动，这是 PRD 说的"最强信号"
  ③ 背景变化：画面四周（脸通常不在那儿）的变化量
     空镜常是移动镜头或多镜头剪辑，背景变化大；口播背景是静止的

注意：这三样都是"便宜"的经典方法，**不是 AI**。
先用它们，是为了知道"不花钱能到什么程度"，再决定要不要上多模态。
"""

import cv2
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = ROOT / "workspace" / "models" / "face_detection_yunet_2023mar.onnx"

# 人脸检测用 YuNet：OpenCV 5 去掉了 Haar 的 CascadeClassifier，
# 换成了这个很小的深度学习模型（227KB，见 scripts/fetch_models.py）。
# 置信度 0.7：低于这个的多半是误检，会把背景的花纹当成脸。
FACE_SCORE = 0.7

# 取脸的哪一块当"嘴部区域"：下半部分。数值是相对脸框高度的比例
MOUTH_TOP = 0.55

# 背景区域：画面顶部 25%（主播的头一般不占满这里）
BACKGROUND_BOTTOM_RATIO = 0.25


def analyze_shot(video, start_frame: int, end_frame: int, fps: float,
                 sample_step: int = 3) -> dict:
    """算这一段镜头的信号。

    sample_step=3：每 3 帧采一次（30fps 下就是每秒 10 次）。
    全采太慢，而且相邻帧几乎一样，多采不多得。
    """
    cap = cv2.VideoCapture(str(video))
    collected = _scan(cap, start_frame, end_frame, sample_step)
    cap.release()
    return _summarize(*collected)


def _scan(cap, start_frame: int, end_frame: int, sample_step: int) -> tuple:
    """逐帧扫一遍，把原始量收集起来。汇总交给 _summarize。"""
    faces: list[float] = []
    mouth_diffs: list[float] = []
    background_diffs: list[float] = []
    sampled = 0
    previous_gray = None
    previous_mouth = None

    for frame_index in range(start_frame, end_frame, sample_step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
        ok, frame = cap.read()
        if not ok:
            break
        sampled += 1

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        face = _largest_face(gray, frame.shape)

        if face is not None:
            faces.append(_face_area_ratio(face, frame.shape))
            mouth = _mouth_region(gray, face)
        else:
            mouth = None

        if previous_gray is not None:
            background_diffs.append(_background_diff(previous_gray, gray))
        if previous_mouth is not None and mouth is not None:
            mouth_diffs.append(_mean_abs_diff(previous_mouth, mouth))

        previous_gray = gray
        previous_mouth = mouth

    return (len(faces), sampled, faces, mouth_diffs, background_diffs)


def _largest_face(gray, shape):
    """画面里最大的一张脸。返回 (x, y, w, h)，没有就 None。

    YuNet 要在同一张图上先告诉它尺寸；我们的分辨率全程一致（720x1280），
    所以每次重设一次图个稳妥（换素材不用改代码）。
    """
    height, width = shape[:2]
    detector = _detector(width, height)
    _, faces = detector.detect(gray)

    if faces is None or len(faces) == 0:
        return None
    return max((_as_box(row) for row in faces), key=lambda box: box[2] * box[3])


def _as_box(row) -> tuple[int, int, int, int]:
    """YuNet 一行是 [x, y, 宽, 高, 五个关键点(10个), 置信度]。"""
    x, y, width, height = (int(value) for value in row[:4])
    return (x, y, width, height)


def _detector(width: int, height: int):
    """按尺寸缓存检测器 —— 每帧新建一个太慢。"""
    cached = _DETECTORS.get((width, height))
    if cached is not None:
        return cached

    if not MODEL.is_file():
        raise FileNotFoundError(
            f"没有人脸模型：{MODEL}。先跑 scripts/fetch_models.py"
        )

    detector = cv2.FaceDetectorYN.create(str(MODEL), "", (width, height), FACE_SCORE)
    _DETECTORS[(width, height)] = detector
    return detector


_DETECTORS: dict[tuple[int, int], object] = {}


def _face_area_ratio(face, shape) -> float:
    height, width = shape[:2]
    _, _, face_w, face_h = face
    return (face_w * face_h) / (width * height)


def _mouth_region(gray, face):
    x, y, width, height = face
    top = y + int(height * MOUTH_TOP)
    bottom = y + height
    return gray[top:bottom, x:x + width]


def _background_diff(previous, current) -> float:
    """画面顶部那一条的变化量 —— 背景动没动。"""
    height = current.shape[0]
    bottom = int(height * BACKGROUND_BOTTOM_RATIO)
    strip_previous = previous[:bottom, :]
    strip_current = current[:bottom, :]
    if strip_previous.shape != strip_current.shape:
        return 0.0
    return _mean_abs_diff(strip_previous, strip_current)


def _mean_abs_diff(left, right) -> float:
    if left.size == 0 or left.shape != right.shape:
        return 0.0
    return float(np.mean(cv2.absdiff(left, right)))


def _summarize(face_hits: int, sampled: int, face_areas: list[float],
               mouth_diffs: list[float], background_diffs: list[float]) -> dict:
    """把逐帧的原始量汇总成一段镜头的几个数。

    face_ratio 是"采样帧里有多少比例检出了人脸"，不是"有没有脸"：
    主播低头、侧脸、出画的瞬间都会检不到，按比例看才稳。
    """
    return {
        "face_ratio": round(face_hits / sampled, 3) if sampled else 0.0,
        "face_area": round(_mean(face_areas), 4),
        "mouth_motion": round(_mean(mouth_diffs), 3),
        "background_motion": round(_mean(background_diffs), 3),
        "sampled": sampled,
    }


def _mean(values: list[float]) -> float:
    return float(np.mean(values)) if values else 0.0
