"""认出画面里的人是谁（不只是"有张脸"）。

为什么需要：素材里有两位老师 —— 示例老师乙（瑜伽）、示例老师甲（普拉提）。
给一条普拉提的片子配空镜，配进瑜伽老师示例老师乙的画面，就是用户说的"混用"。

两步，别搞混：
  · YuNet  —— **检测**：画面里哪块是人脸
  · SFace  —— **识别**：把脸转成一串特征，比两串特征像不像（余弦相似度）

**为什么不用多模态模型比脸**：那要一次发几十张图，而上一轮已经验过
"图一多发就会张冠李戴"。人脸识别在本地跑，快、免费、结果可复现、还能报分数。

为什么在 infra：opencv 和模型文件都是具体实现。domain 只认"这段素材是谁"。
"""

from dataclasses import dataclass
from pathlib import Path
import subprocess

import cv2
import numpy as np

from ..media import find_ffmpeg, probe

DETECT_MODEL = "face_detection_yunet_2023mar.onnx"
RECOGNIZE_MODEL = "face_recognition_sface_2021dec.onnx"

# SFace 的余弦相似度阈值。官方给的"同一个人"下限是 0.363。
#
# 我们定在 0.55，比官方严：实测**真老师**的素材是 0.45~0.95（多数 0.6 以上），
# 而素人最高只摸到 0.42（痛点里那条中年女演员像示例老师乙 0.40~0.42，拼图看过，她不是）。
# 0.55 正好卡在中间，把"像但不是"的灰区挡在外面。
#
# 注意：素材库的人物**只看文件夹**（只有 女老师动作/男老师动作 里是两位老师，
# 其他文件夹全是素人）—— 这个阈值只在**源片**上用来认"这是哪位老师的课"。
CONFIDENT = 0.55

# 脸小于这么多像素就别拿来判人 —— 小脸的特征不可靠，容易认错。
# ⚠️ 别按"90x90"这种想当然的数来定：这些素材是 720x1280 的全身竖屏镜头，
# 老师的脸实测只有 54x81 ≈ 4400 像素，门槛设 8100 会**一张脸都检不出来**
# （真踩过：参考脸"用 0 条素材平均出来"）。
MIN_FACE_AREA = 2500

# 一段素材/一条片子抽几帧找脸。老师通常占画面大头，抽中间几帧就够
SAMPLE_RATIOS = (0.2, 0.4, 0.6, 0.8)


class FaceUnavailable(RuntimeError):
    """人脸模型不在，或者画面里根本找不到可用的脸。消息要说人话。"""


@dataclass(frozen=True)
class FaceHit:
    """一帧里找到的那张最大的脸：位置 + 特征。"""

    box: tuple[int, int, int, int]
    feature: np.ndarray

    @property
    def pixels(self) -> int:
        return self.box[2] * self.box[3]


def require_models(models_dir) -> tuple[Path, Path]:
    """两个模型都得在。缺了要说清怎么补，别让上层去猜。"""
    folder = Path(models_dir)
    paths = (folder / DETECT_MODEL, folder / RECOGNIZE_MODEL)
    missing = [path.name for path in paths if not path.is_file()]
    if missing:
        raise FaceUnavailable(
            f"人脸模型没下全：缺 {'、'.join(missing)}。"
            f"先跑 scripts/fetch_models.py（会下到 {folder}）"
        )
    return paths


def largest_face(frame_bgr, model_dir) -> FaceHit | None:
    """这一帧里最大的那张脸。没有脸、或者脸太小 → None。"""
    detect_path, recognize_path = require_models(model_dir)
    height, width = frame_bgr.shape[:2]

    detector = cv2.FaceDetectorYN.create(str(detect_path), "", (width, height), 0.6)
    _, faces = detector.detect(frame_bgr)
    if faces is None or len(faces) == 0:
        return None

    row = max(faces, key=lambda item: item[2] * item[3])
    box = (int(row[0]), int(row[1]), int(row[2]), int(row[3]))
    if box[2] * box[3] < MIN_FACE_AREA:
        return None

    recognizer = cv2.FaceRecognizerSF.create(str(recognize_path), "")
    aligned = recognizer.alignCrop(frame_bgr, row)
    return FaceHit(box=box, feature=recognizer.feature(aligned))


def frame_at(video, index: int):
    """按**帧号**抽一帧（BGR）。时间会漂，帧号不会。"""
    command = [str(find_ffmpeg()), "-hide_banner", "-loglevel", "error",
               "-i", str(video), "-vf", f"select=eq(n\\,{index})",
               "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"]
    result = subprocess.run(command, capture_output=True)
    if result.returncode != 0 or not result.stdout:
        return None

    return cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)


def biggest_face_of(video, model_dir, start_frame: int = 0,
                    end_frame: int = 0) -> FaceHit | None:
    """一段里最大的那张脸。给素材/片子打人用。

    start/end 是**帧号**（半开区间）。只量一段时由调用方传范围，
    别把片头的演员脸当"这个片子的老师"。
    """
    info = probe(video)
    first = max(int(start_frame), 0)
    last = int(end_frame) or info.frame_count
    span = last - first
    if span <= 0:
        return None

    best: FaceHit | None = None
    for ratio in SAMPLE_RATIOS:
        frame = frame_at(video, first + int(span * ratio))
        if frame is None:
            continue
        hit = largest_face(frame, model_dir)
        if hit is not None and (best is None or hit.pixels > best.pixels):
            best = hit
    return best


def similarity(left: np.ndarray, right: np.ndarray) -> float:
    """两串特征的余弦相似度。SFace 官方就是用这个比。"""
    a = left.reshape(-1).astype(np.float64)
    b = right.reshape(-1).astype(np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denominator) if denominator else 0.0


def who_is(feature: np.ndarray, references: dict[str, np.ndarray],
           floor: float = CONFIDENT) -> tuple[str, float]:
    """这张脸最像谁。返回（名字, 分数）；都没到 floor 就是（"", 最高分）。"""
    scored = [(name, similarity(feature, ref)) for name, ref in references.items()]
    if not scored:
        return ("", 0.0)

    name, score = max(scored, key=lambda item: item[1])
    return (name, score) if score >= floor else ("", score)
