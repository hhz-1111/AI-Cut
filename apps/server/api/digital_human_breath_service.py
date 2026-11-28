"""数字人成片的气口模块：Silero VAD 分析、试听、应用、恢复。

和智能换空镜完全分开：只读写数字人任务的音频和字段。
"""

import hashlib
import logging
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..domain.digital_human.breath import (
    BreathCut,
    DEFAULT_MODE,
    SpeechSpan,
    mode_config,
    plan_breath,
)
from ..infra.digital_human.audio_edit import (
    AudioEditError,
    duration_sec,
    render_cuts,
    waveform,
)
from ..infra.digital_human.store import DigitalHumanTaskStore, TaskNotFoundError
from ..infra.digital_human.vad import SileroVad, VadError
from ..infra.project.json_io import read_json_or, write_json_atomic

LOGGER = logging.getLogger(__name__)

ANALYSIS_NAME = "breath_analysis.json"
PREVIEW_NAME = "audio_breath_preview.mp3"
PROCESSED_NAME = "audio_breath.mp3"
ORIGINAL_NAME = "audio_original.mp3"
EDITABLE_STATUSES = ("draft", "failed")
#: 全局只允许一条气口分析在跑；已经有重活时最多等这么久，然后明确拒绝。
HEAVY_WAIT_SEC = 3.0


class BreathError(RuntimeError):
    """气口模块的失败；消息直接给人看。"""


class DigitalHumanBreathService:
    def __init__(self, root: Path, store: DigitalHumanTaskStore,
                 vad: SileroVad | None = None,
                 heavy_wait_sec: float = HEAVY_WAIT_SEC) -> None:
        self.root = Path(root)
        self.store = store
        self.vad = vad or SileroVad()
        self._heavy_wait_sec = heavy_wait_sec
        #: 同一条任务的写操作单飞；全进程的重活（VAD/ffmpeg）同一时刻只跑一条。
        self._task_locks: dict[str, threading.Lock] = {}
        self._lock_guard = threading.Lock()
        self._heavy = threading.BoundedSemaphore(1)

    def view(self, task_id: str) -> dict:
        task = self._task(task_id)
        analysis = self._read_analysis(task_id)
        return self._view_of(task, analysis)

    def analyze(self, task_id: str, mode: str = DEFAULT_MODE) -> dict:
        with self._task_guard(task_id, "检查气口"):
            return self._analyze(task_id, mode)

    def _analyze(self, task_id: str, mode: str) -> dict:
        started = time.monotonic()
        task = self._task(task_id)
        self._ensure_editable(task)
        if task.get("breath_status") == "applied":
            raise BreathError("已经应用过气口，先恢复原始再重新检查")
        audio = self._active_audio(task)
        mode = mode if mode in ("light", "normal", "strong") else DEFAULT_MODE
        cuts: tuple[BreathCut, ...] = ()
        analysis: dict = {}
        self._acquire_heavy(task_id)
        try:
            spans, total_ms = self.vad.detect(audio)
            plan = plan_breath(spans, total_ms, mode)
            cuts = plan.cuts
            target = self._task_dir(task_id) / PREVIEW_NAME
            render_cuts(audio, cuts, target)
            analysis = self._analysis_payload(audio, target, mode, total_ms, spans, cuts)
            self._write_analysis(task_id, analysis)
        except (VadError, AudioEditError) as exc:
            self._fail(task_id, exc, started)
            raise BreathError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 —— 气口出什么错都不能让进程/任务卡死
            self._fail(task_id, exc, started)
            raise BreathError(f"气口检查出错（{type(exc).__name__}），稍后重试") from exc
        finally:
            self._heavy.release()
        return self._mark_ready(task_id, mode, audio, total_ms, cuts, analysis, started)

    def _mark_ready(self, task_id: str, mode: str, audio: Path, total_ms: int,
                    cuts: tuple[BreathCut, ...], analysis: dict, started: float) -> dict:
        original_sec = total_ms / 1000
        processed_sec = max(0.0, original_sec - sum(c.length_ms for c in cuts) / 1000)
        task = self.store.update(
            task_id, breath_status="ready", breath_mode=mode,
            breath_analysis_path=str(self._analysis_path(task_id)),
            breath_original_sec=round(original_sec, 3),
            breath_processed_sec=round(processed_sec, 3),
            breath_saved_sec=round(original_sec - processed_sec, 3),
            breath_cut_count=len(cuts),
            breath_audio_hash=self._hash(audio),
            breath_applied_at="",
        )
        LOGGER.info("气口检查完成 task=%s mode=%s 原音频=%.2fs 用时=%.2fs 线程=%s",
                    task_id, mode, original_sec, time.monotonic() - started,
                    threading.current_thread().name)
        return self._view_of(task, analysis)

    def _acquire_heavy(self, task_id: str) -> None:
        """全进程只允许一条气口分析在跑；热重活叠起来会吃满 CPU/内存、拖住请求。"""
        if not self._heavy.acquire(timeout=self._heavy_wait_sec):
            LOGGER.warning("气口检查被拒绝（已有重活在跑）task=%s", task_id)
            raise BreathError("当前已有气口检查在跑，等它跑完再试")

    @contextmanager
    def _task_guard(self, task_id: str, label: str):
        """同一条任务同一时刻只允许一个写操作（连点/超时重试不叠加 VAD/ffmpeg）。"""
        lock = self._lock_of(task_id)
        if not lock.acquire(blocking=False):
            LOGGER.warning("气口操作被拒绝 task=%s 操作=%s（已有请求在跑）", task_id, label)
            raise BreathError("这条任务正在处理气口，等它跑完再试")
        try:
            yield
        finally:
            lock.release()

    def _lock_of(self, task_id: str) -> threading.Lock:
        with self._lock_guard:
            return self._task_locks.setdefault(str(task_id), threading.Lock())

    def _fail(self, task_id: str, exc: Exception, started: float) -> None:
        """记一次失败：只写状态 + 日志，不能再抛（别盖住原始错误）。"""
        LOGGER.warning("气口检查失败 task=%s 异常=%s 用时=%.2fs 线程=%s",
                       task_id, type(exc).__name__, time.monotonic() - started,
                       threading.current_thread().name)
        try:
            self.store.update(task_id, breath_status="failed")
        except Exception:  # noqa: BLE001 —— 状态写不进去也要保留原始错误
            LOGGER.exception("气口失败状态写回失败 task=%s", task_id)

    def apply(self, task_id: str, mode: str = "") -> dict:
        with self._task_guard(task_id, "应用气口"):
            return self._apply(task_id, mode)

    def _apply(self, task_id: str, mode: str = "") -> dict:
        task = self._task(task_id)
        self._ensure_editable(task)
        analysis = self._read_analysis(task_id)
        if not analysis:
            raise BreathError("还没检查气口，先点「检查气口」")
        audio = self._active_audio(task)
        if analysis.get("audio_hash") != self._hash(audio):
            raise BreathError("音频已经变了，旧的气口结果作废，请重新检查")
        mode = mode or str(analysis.get("mode") or DEFAULT_MODE)
        cuts = _cuts_of(analysis)
        original = self._original_audio(task)
        source = original if original.is_file() else audio
        if not original.is_file():
            shutil.copyfile(audio, original)
        target = self._task_dir(task_id) / PROCESSED_NAME
        try:
            render_cuts(source, cuts, target)
            processed_sec = duration_sec(target)
        except AudioEditError as exc:
            raise BreathError(str(exc)) from exc
        task = self.store.update(
            task_id, audio_path=str(target), audio_original_path=str(original),
            audio_duration_sec=round(processed_sec, 3), audio_status="approved",
            breath_status="applied", breath_mode=mode,
            breath_processed_sec=round(processed_sec, 3),
            breath_saved_sec=round(max(0.0, float(task.get("breath_original_sec") or 0)
                                         - processed_sec), 3),
            breath_applied_at=_now(),
        )
        return self._view_of(task, analysis)

    def reset(self, task_id: str) -> dict:
        with self._task_guard(task_id, "恢复原始音频"):
            return self._reset(task_id)

    def _reset(self, task_id: str) -> dict:
        task = self._task(task_id)
        self._ensure_editable(task)
        original = self._original_audio(task)
        if not original.is_file():
            raise BreathError("还没有应用过气口，不需要恢复")
        task = self.store.update(
            task_id, audio_path=str(original),
            audio_duration_sec=round(float(task.get("breath_original_sec") or 0), 3),
            audio_status="ready", breath_status="none", breath_applied_at="",
            breath_processed_sec=0, breath_saved_sec=0, breath_cut_count=0,
        )
        return self._view_of(task, self._read_analysis(task_id))

    def audio_path(self, task_id: str, variant: str = "active") -> Path:
        task = self._task(task_id)
        if variant == "original":
            path = self._original_audio(task)
            if not path.is_file():
                path = self._active_audio(task)
        elif variant == "breath":
            path = self._task_dir(task_id) / PREVIEW_NAME
            if not path.is_file():
                path = self._task_dir(task_id) / PROCESSED_NAME
        else:
            path = self._active_audio(task)
        if not path.is_file():
            raise BreathError("这个音频还没有生成")
        return path

    def _task(self, task_id: str) -> dict:
        task = self.store.get(task_id)
        if task is None:
            raise TaskNotFoundError("这条数字人任务不存在")
        return task

    def _ensure_editable(self, task: dict) -> None:
        if task.get("status") not in EDITABLE_STATUSES:
            raise BreathError("成片已经生成或正在生成，改气口会导致音画不一致；要改请重新创作")
        if task.get("mode") == "import" or not str(task.get("audio_path") or ""):
            raise BreathError("这条任务没有可处理的 Fish 音频")
        if not Path(str(task["audio_path"])).is_file():
            raise BreathError("本地音频文件不见了，先重新生成音频")

    def _active_audio(self, task: dict) -> Path:
        return Path(str(task["audio_path"]))

    def _original_audio(self, task: dict) -> Path:
        raw = str(task.get("audio_original_path") or "").strip()
        return Path(raw) if raw else self._task_dir(str(task["id"])) / ORIGINAL_NAME

    def _task_dir(self, task_id: str) -> Path:
        return self.root / str(task_id)

    def _analysis_path(self, task_id: str) -> Path:
        return self._task_dir(task_id) / ANALYSIS_NAME

    def _read_analysis(self, task_id: str) -> dict:
        data = read_json_or(self._analysis_path(task_id), {})
        return data if isinstance(data, dict) else {}

    def _write_analysis(self, task_id: str, payload: dict) -> None:
        write_json_atomic(self._analysis_path(task_id), payload)

    def _analysis_payload(self, audio: Path, processed: Path, mode: str, total_ms: int,
                          spans: list[SpeechSpan], cuts: tuple[BreathCut, ...]) -> dict:
        config = mode_config(mode)
        return {
            "version": 1,
            "mode": mode,
            "config": config,
            "total_ms": total_ms,
            "audio_hash": self._hash(audio),
            "created_at": _now(),
            "waveform": waveform(audio),
            "processed_waveform": waveform(processed),
            "spans_ms": [{"start": s.start_ms, "end": s.end_ms} for s in spans],
            "cuts": [{"start_ms": c.start_ms, "end_ms": c.end_ms,
                      "original_gap_ms": c.original_gap_ms,
                      "keep_gap_ms": c.keep_gap_ms} for c in cuts],
        }

    def _view_of(self, task: dict, analysis: dict) -> dict:
        cuts = analysis.get("cuts") or []
        spans = analysis.get("spans_ms") or []
        return {
            "task_id": task["id"],
            "status": task.get("breath_status") or "none",
            "mode": task.get("breath_mode") or DEFAULT_MODE,
            "original_sec": float(task.get("breath_original_sec") or 0),
            "processed_sec": float(task.get("breath_processed_sec") or 0),
            "saved_sec": float(task.get("breath_saved_sec") or 0),
            "cut_count": int(task.get("breath_cut_count") or 0),
            "applied": task.get("breath_status") == "applied",
            "original_audio_url": f"/api/digital-human/tasks/{task['id']}/audio?variant=original",
            "preview_audio_url": f"/api/digital-human/tasks/{task['id']}/audio?variant=breath",
            "spans": [{"start_sec": s.get("start", 0) / 1000,
                       "end_sec": s.get("end", 0) / 1000}
                      for s in spans],
            "waveform": analysis.get("waveform") or [],
            "processed_waveform": analysis.get("processed_waveform") or [],
            "cuts": [{"start_sec": c.get("start_ms", 0) / 1000,
                      "end_sec": c.get("end_ms", 0) / 1000,
                      "gap_sec": c.get("original_gap_ms", 0) / 1000,
                      "new_gap_sec": c.get("keep_gap_ms", 0) / 1000}
                     for c in cuts],
        }

    def _hash(self, path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()


def _cuts_of(analysis: dict) -> list[BreathCut]:
    rows = analysis.get("cuts") or []
    return [BreathCut(int(row.get("start_ms") or 0), int(row.get("end_ms") or 0),
                      int(row.get("original_gap_ms") or 0),
                      int(row.get("keep_gap_ms") or 0)) for row in rows]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
