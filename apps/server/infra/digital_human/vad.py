"""Silero VAD：只给数字人气口模块用，不接智能换空镜。"""

import math
import threading
import wave
from pathlib import Path

import numpy as np

from ...domain.digital_human.breath import SpeechSpan
from .audio_edit import decode_to_wav

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 512
THRESHOLD = 0.5
MIN_SPEECH_MS = 250
MIN_SILENCE_MS = 100
SPEECH_PAD_MS = 0
# 注意：VAD 边界不再加 pad。气口计划会在每句话后保留 keep_gap_ms（默认 100ms），
# 再加 pad 会把真实停顿吞掉，表现为“检查不到气口”。
MODEL_PATH = Path(__file__).resolve().parent / "assets" / "silero_vad.onnx"


class VadError(RuntimeError):
    """VAD 不可用/音频读不了；消息直接给人看。"""


class SileroVad:
    def __init__(self, model_path: Path | None = None) -> None:
        self._model_path = Path(model_path or MODEL_PATH)
        self._session = None
        #: onnxruntime 原生会话只建一次；并发首次分析时别让两个线程同时加载。
        self._load_lock = threading.Lock()

    def detect(self, audio_path: Path) -> tuple[list[SpeechSpan], int]:
        if not self._model_path.is_file():
            raise VadError("气口分析不可用：Silero 模型文件没装")
        try:
            total_samples, probs = self._probabilities(Path(audio_path))
        except VadError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VadError(f"气口分析失败：{exc}") from exc
        total_ms = int(round(total_samples * 1000 / SAMPLE_RATE))
        spans = _spans_from_probs(probs)
        return spans, total_ms

    def _probabilities(self, audio_path: Path) -> tuple[int, list[float]]:
        with wave.open(str(_prepared(audio_path)), "rb") as reader:
            if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
                raise VadError("气口分析只支持 16k 单声道音频")
            samples = reader.readframes(reader.getnframes())
            rate = reader.getframerate()
        if rate != SAMPLE_RATE:
            raise VadError(f"气口分析需要 16k 音频，当前是 {rate}")
        audio = np.frombuffer(samples, dtype="<i2").astype(np.float32) / 32768.0
        session = self._load()
        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros(64, dtype=np.float32)
        probs: list[float] = []
        for start in range(0, len(audio), CHUNK_SAMPLES):
            chunk = audio[start:start + CHUNK_SAMPLES]
            if len(chunk) < CHUNK_SAMPLES:
                chunk = np.pad(chunk, (0, CHUNK_SAMPLES - len(chunk)))
            model_input = np.concatenate([context, chunk])
            output, state = session.run(None, {
                "input": model_input.reshape(1, -1),
                "state": state,
                "sr": np.array(SAMPLE_RATE, dtype=np.int64),
            })
            context = model_input[-64:]
            probs.append(float(output[0][0]))
        return len(audio), probs

    def _load(self):
        if self._session is not None:
            return self._session
        with self._load_lock:
            if self._session is None:
                self._session = _create_session(self._model_path)
            return self._session


def _create_session(model_path: Path):
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise VadError("气口分析不可用：缺少 onnxruntime，先安装依赖") from exc
    try:
        return ort.InferenceSession(
            str(model_path), providers=["CPUExecutionProvider"])
    except Exception as exc:  # noqa: BLE001
        raise VadError(f"Silero 模型加载失败：{exc}") from exc


def _prepared(audio_path: Path) -> Path:
    target = audio_path.with_name(f"{audio_path.stem}.vad.wav")
    if target.is_file() and target.stat().st_mtime >= audio_path.stat().st_mtime:
        return target
    return decode_to_wav(audio_path, target)


def _spans_from_probs(probs: list[float]) -> list[SpeechSpan]:
    if not probs:
        return []
    frame_ms = CHUNK_SAMPLES * 1000 / SAMPLE_RATE
    labels = [prob >= THRESHOLD for prob in probs]
    labels = _fill_short_gaps(labels)
    labels = _drop_short_speech(labels)
    return _runs_to_spans(labels, frame_ms)


def _fill_short_gaps(labels: list[bool]) -> list[bool]:
    min_frames = max(1, math.ceil(MIN_SILENCE_MS / (CHUNK_SAMPLES * 1000 / SAMPLE_RATE)))
    result = list(labels)
    start = 0
    while start < len(result):
        if result[start]:
            start += 1
            continue
        end = start
        while end < len(result) and not result[end]:
            end += 1
        if start > 0 and end < len(result) and end - start < min_frames:
            result[start:end] = [True] * (end - start)
        start = end
    return result


def _drop_short_speech(labels: list[bool]) -> list[bool]:
    min_frames = max(1, math.ceil(MIN_SPEECH_MS / (CHUNK_SAMPLES * 1000 / SAMPLE_RATE)))
    result = list(labels)
    start = 0
    while start < len(result):
        if not result[start]:
            start += 1
            continue
        end = start
        while end < len(result) and result[end]:
            end += 1
        if end - start < min_frames:
            result[start:end] = [False] * (end - start)
        start = end
    return result


def _runs_to_spans(labels: list[bool], frame_ms: float) -> list[SpeechSpan]:
    spans: list[SpeechSpan] = []
    start = None
    for index, active in enumerate(labels):
        if active and start is None:
            start = index
        elif not active and start is not None:
            spans.append(_span(start, index, frame_ms))
            start = None
    if start is not None:
        spans.append(_span(start, len(labels), frame_ms))
    return spans


def _span(start: int, end: int, frame_ms: float) -> SpeechSpan:
    pad = int(round(SPEECH_PAD_MS))
    return SpeechSpan(max(0, int(round(start * frame_ms)) - pad),
                      int(round(end * frame_ms)) + pad)
