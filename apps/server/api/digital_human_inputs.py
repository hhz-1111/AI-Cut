"""数字人创作输入：Fish 音色列表/试听 + 上传的音频/视频文件。

拆出来是因为 `digital_human_service.py` 撞了 AGENTS 的 400 行硬上限；这里的逻辑和
错误消息与拆分前逐字一致。

两个混入都只依赖宿主（`DigitalHumanService`）提供的东西：
`self.root` / `self._config` / `self._probe` / `self.store` / `self.task_dir(...)` /
`self._fail(...)`。**不 import service**，避免循环依赖。
"""

import hashlib
import os
from pathlib import Path

from ..infra.digital_human import fish as fish_mod
from ..infra.media.probe import ProbeError
from ..infra.project.json_io import read_json_or, write_json_atomic

VOICES_FILE = "fish_voices.json"
SAMPLE_DIR = "fish_samples"
MIN_AUDIO_SEC = 5.0
MAX_AUDIO_SEC = 120.0

#: 飞影 create_by_audio 文档口径：mp3/m4a/wav、≤100MB、5 秒–30 分钟；产品上再限 2 分钟。
AUDIO_UPLOAD_SUFFIXES = (".mp3", ".m4a", ".wav")
MAX_AUDIO_BYTES = 100 * 1024 * 1024
VIDEO_UPLOAD_SUFFIXES = (".mp4", ".mov", ".m4v")


def now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def write_bytes(target: Path, data: bytes) -> None:
    """原子写二进制：先写 .part 再 replace，写一半断电不留半截文件。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".part")
    temp.write_bytes(data)
    temp.replace(target)


class FishVoiceMixin:
    """Fish 音色：列表/缓存/试听/忘记/失效标记。"""

    def list_fish_voices(self, refresh: bool = False) -> dict:
        cached = self._read_voices()
        if cached and not refresh:
            return cached
        client = fish_mod.FishClient(self._config().fish_api_key,
                                     proxy=os.environ.get("FISH_PROXY", ""))
        try:
            voices = [item.to_dict() for item in client.list_voices()]
        except fish_mod.FishError as exc:
            raise self._fail(str(exc)) from exc
        if cached:
            self._mark_missing({item["id"] for item in cached.get("voices", [])
                                if isinstance(item, dict)}
                               - {item["id"] for item in voices})
        hidden = {str(item) for item in cached.get("hidden_voice_ids", [])}
        voices = [item for item in voices if item["id"] not in hidden]
        payload = {"synced_at": now_iso(), "voices": voices,
                   "hidden_voice_ids": sorted(hidden)}
        write_json_atomic(self.root / VOICES_FILE, payload)
        return payload

    def _mark_missing(self, missing_ids: set[str]) -> None:
        """音色在官网被删：任务标记失效，但本地音频文件保留、不自动删。"""
        if not missing_ids:
            return
        for task in self.store.list_tasks():
            if task.get("fish_voice_id") in missing_ids:
                self.store.update(
                    task["id"], fish_voice_state="missing",
                    error="这个 Fish 音色已在官网删除；本地音频还保留，但不能再用它生成数字人")

    def forget_voice(self, voice_id: str) -> None:
        """从 Cut 的音色缓存里移除（不调 Fish 删除接口，不删本地音频）。

        记到 hidden_voice_ids，下一次刷新也不会再冒出来；想恢复只能手工删缓存。
        """
        target = str(voice_id or "")
        cached = self._read_voices()
        voices = [item for item in cached.get("voices", [])
                  if isinstance(item, dict) and item.get("id") != target]
        if len(voices) == len(cached.get("voices", [])):
            raise self._fail("这个音色不在 Cut 的音色列表里")
        hidden = sorted({str(item) for item in cached.get("hidden_voice_ids", [])} | {target})
        write_json_atomic(self.root / VOICES_FILE,
                          {"synced_at": cached.get("synced_at", now_iso()),
                           "voices": voices, "hidden_voice_ids": hidden})
        for task in self.store.list_tasks():
            if task.get("fish_voice_id") == target:
                self.store.update(task["id"], fish_voice_state="removed_from_cut")

    def fish_sample(self, voice_id: str) -> Path:
        voice = self._find_voice(voice_id)
        samples = voice.get("samples") or []
        url = str(voice.get("sample_url") or (samples[0] if samples else "") or "")
        if not url:
            raise self._fail("这个音色没有试听样本，换一个音色")
        digest = hashlib.sha256(str(voice_id).encode("utf-8")).hexdigest()[:16]
        target = self.root / SAMPLE_DIR / f"{digest}.mp3"
        if target.is_file() and target.stat().st_size > 0:
            return target
        client = fish_mod.FishClient(self._config().fish_api_key,
                                     proxy=os.environ.get("FISH_PROXY", ""))
        try:
            data = client.fetch_sample(url)
        except fish_mod.FishError as exc:
            raise self._fail(str(exc)) from exc
        write_bytes(target, data)
        return target

    def _read_voices(self) -> dict:
        path = self.root / VOICES_FILE
        data = read_json_or(path, {})
        if not isinstance(data, dict):
            return {}
        voices = data.get("voices")
        return data if isinstance(voices, list) else {}

    def _find_voice(self, voice_id: str) -> dict:
        target = str(voice_id or "")
        for voice in self._read_voices().get("voices", []):
            if isinstance(voice, dict) and voice.get("id") == target:
                return voice
        raise self._fail("这个音色不在已同步的列表里，先在音色弹窗点刷新")


class UploadMixin:
    """上传已有音频当驱动源；导入已有数字人视频。"""

    def upload_audio(self, task_id: str, data: bytes, filename: str) -> dict:
        """上传已有音频当驱动源（音频驱动任务）：本地 probe 真实时长，5–120 秒。

        只收飞影 create_by_audio 支持的 mp3/m4a/wav、≤100MB；上传后走
        approve → generate 的既有流程（generate 里走 _submit_audio → create_by_audio）。
        """
        task = self._require_task(task_id)
        if task.get("mode") != "audio":
            raise self._fail("只有「音频驱动」的任务能上传音频")
        if task.get("status") not in ("draft", "failed"):
            raise self._fail("成片已生成或正在生成，不能再换音频")
        suffix = Path(str(filename or "")).suffix.lower()
        if suffix not in AUDIO_UPLOAD_SUFFIXES:
            raise self._fail("音频只支持 mp3 / m4a / wav")
        if not data:
            raise self._fail("上传的音频是空的")
        if len(data) > MAX_AUDIO_BYTES:
            raise self._fail("音频超过 100MB，飞影不支持这么大的文件")
        target = self.task_dir(task_id) / f"audio{suffix}"
        write_bytes(target, data)
        try:
            duration = float(self._probe(target).duration_sec)
        except (ProbeError, OSError) as exc:
            target.unlink(missing_ok=True)
            raise self._fail(f"音频读不出来：{exc}") from exc
        if duration < MIN_AUDIO_SEC or duration > MAX_AUDIO_SEC:
            target.unlink(missing_ok=True)
            raise self._fail(
                f"音频时长 {duration:.1f} 秒，必须在 {MIN_AUDIO_SEC:g}–{MAX_AUDIO_SEC:g} 秒之间")
        self._clear_breath_artifacts(task_id)
        return self.store.update(
            task_id, audio_status="ready", audio_path=str(target),
            audio_duration_sec=round(duration, 3), audio_params={},
            audio_original_path="", breath_status="none", breath_mode="normal",
            breath_analysis_path="", breath_original_sec=0,
            breath_processed_sec=0, breath_saved_sec=0, breath_cut_count=0,
            breath_audio_hash="", breath_applied_at="")

    def import_video_task(self, data: bytes, filename: str, title: str) -> dict:
        suffix = Path(str(filename or "")).suffix.lower()
        if suffix not in VIDEO_UPLOAD_SUFFIXES:
            raise self._fail("视频只支持 mp4 / mov / m4v")
        if not data:
            raise self._fail("上传的视频是空的")
        task = self.store.create(title or "导入数字人视频", "import")
        target = self.task_dir(task["id"]) / f"source{suffix}"
        write_bytes(target, data)
        try:
            info = self._probe(target)
        except (ProbeError, OSError) as exc:
            self.store.delete(task["id"])
            raise self._fail(f"视频读不出来：{exc}") from exc
        return self.store.update(task["id"], status="ready", video_path=str(target),
                                 duration_sec=info.duration_sec,
                                 avatar_title="导入视频")
