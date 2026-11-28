"""数字人成片的业务编排：音色列表、音频草稿、提交飞影、轮询下载。

这里不碰现有空镜/字幕/渲染；只负责"数字人原片"这一段。
路由只做参数校验，真正的流程都在这个 service 里，方便单测。
"""

import os
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException

from ..infra.digital_human import fish as fish_mod
from ..infra.digital_human import hifly as hifly_mod
from .digital_human_cover import capture_avatar_cover, cover_path
from ..infra.digital_human.store import (
    DigitalHumanTaskStore,
    TaskBusyError,
    TaskNotFoundError,
    TaskQueueFullError,
    TaskStoreError,
)
from ..infra.media.probe import ProbeError, probe
from .digital_human_inputs import (
    MAX_AUDIO_SEC,
    MIN_AUDIO_SEC,
    FishVoiceMixin,
    UploadMixin,
    write_bytes,
)

AIGC_FLAG = 2  # 用户明确不要 AI 标识；飞影文档里 2 = 关闭


class DigitalHumanError(RuntimeError):
    """数字人流程失败；消息直接给人看。"""


class DigitalHumanService(FishVoiceMixin, UploadMixin):
    def __init__(self, root: Path, config_provider, probe_media=probe) -> None:
        self.root = Path(root)
        self.store = DigitalHumanTaskStore(self.root)
        self._config = config_provider
        self._probe = probe_media

    # ---------- 形象 ----------

    def list_avatars(self) -> list[dict]:
        client = hifly_mod.HiFlyClient(self._config().hifly_api_key)
        items = [item.to_dict() for item in client.list_own_avatars()]
        for item in items:
            if cover_path(self.root, item["avatar"]):
                item["cover_url"] = (f"/api/digital-human/avatars/"
                                     f"{quote(item['avatar'], safe='')}/cover")
        return items

    def list_hifly_voices(self) -> list[dict]:
        client = hifly_mod.HiFlyClient(self._config().hifly_api_key)
        return [item.to_dict() for item in client.list_own_voices()]

    def cover_file(self, avatar_id: str) -> Path:
        path = cover_path(self.root, avatar_id)
        if path is None:
            raise DigitalHumanError("这个形象还没有封面，生成一条成片后会自动截")
        return path

    # ---------- 音频草稿 ----------

    def generate_audio(self, task_id: str, speed: float, volume: float) -> dict:
        task = self._require_task(task_id)
        if task.get("voice_source") != "fish":
            raise DigitalHumanError("只有 Fish 音色才需要先生成音频")
        voice_id = str(task.get("fish_voice_id") or "")
        if not voice_id:
            raise DigitalHumanError("还没选 Fish 音色")
        client = fish_mod.FishClient(self._config().fish_api_key,
                                     proxy=os.environ.get("FISH_PROXY", ""))
        try:
            data = client.synthesize(str(task.get("text") or ""), voice_id,
                                     speed=speed, volume=volume)
        except fish_mod.FishError as exc:
            raise DigitalHumanError(str(exc)) from exc
        target = self.task_dir(task_id) / "audio.mp3"
        write_bytes(target, data)
        try:
            duration = float(self._probe(target).duration_sec)
        except (ProbeError, OSError) as exc:
            target.unlink(missing_ok=True)
            raise DigitalHumanError(f"音频生成后读不出时长：{exc}") from exc
        if duration < MIN_AUDIO_SEC or duration > MAX_AUDIO_SEC:
            target.unlink(missing_ok=True)
            raise DigitalHumanError(
                f"音频时长 {duration:.1f} 秒，必须在 {MIN_AUDIO_SEC:g}–{MAX_AUDIO_SEC:g} 秒之间")
        self._clear_breath_artifacts(task_id)
        return self.store.update(
            task_id, audio_status="ready", audio_path=str(target),
            audio_duration_sec=round(duration, 3),
            audio_params={"speed": float(speed), "volume": float(volume)},
            audio_original_path="", breath_status="none", breath_mode="normal",
            breath_analysis_path="", breath_original_sec=0,
            breath_processed_sec=0, breath_saved_sec=0, breath_cut_count=0,
            breath_audio_hash="", breath_applied_at="")

    def _clear_breath_artifacts(self, task_id: str) -> None:
        for name in ("audio_original.mp3", "audio_breath.mp3",
                     "audio_breath_preview.mp3", "breath_analysis.json"):
            (self.task_dir(task_id) / name).unlink(missing_ok=True)

    def approve_audio(self, task_id: str) -> dict:
        task = self._require_task(task_id)
        if task.get("audio_status") != "ready":
            raise DigitalHumanError("音频还没生成好，先试听确认")
        return self.store.update(task_id, audio_status="approved")

    # ---------- 飞影生成 ----------

    def generate_video(self, task_id: str) -> dict:
        task = self._require_task(task_id)
        if task.get("status") in ("generating", "queued"):
            return self._with_cover(task)
        mode = self._generation_mode(task)
        status, _position = self.store.queue_generation(task_id)
        task = self._require_task(task_id)
        if status == "queued":
            return self._with_cover(task)
        return self._with_cover(self._start_task(task, mode))

    def _generation_mode(self, task: dict) -> str:
        """提交前校验，返回真正要走的模式；校验失败不占排队位。"""
        if not str(task.get("avatar_id") or ""):
            raise DigitalHumanError("还没选数字人形象")
        if task.get("mode") == "import":
            raise DigitalHumanError("导入的视频不需要再提交飞影")
        if task.get("voice_source") == "fish" and task.get("fish_voice_state") in (
                "missing", "removed_from_cut"):
            raise DigitalHumanError("这条任务的 Fish 音色已失效，先重新选音色并生成音频")
        if task.get("mode") == "audio":
            if task.get("audio_status") != "approved":
                raise DigitalHumanError("音频还没确认，先试听并点“音频没问题”")
            if not Path(str(task.get("audio_path") or "")).is_file():
                raise DigitalHumanError("本地音频文件不见了，重新生成一次音频")
            return "audio"
        if task.get("voice_source") == "hifly":
            if not str(task.get("text") or "").strip():
                raise DigitalHumanError("文案是空的")
            if not str(task.get("hifly_voice_id") or ""):
                raise DigitalHumanError("还没选飞影音色")
            return "tts"
        if task.get("audio_status") != "approved":
            raise DigitalHumanError("音频还没确认，先试听并点“音频没问题”")
        if not Path(str(task.get("audio_path") or "")).is_file():
            raise DigitalHumanError("本地音频文件不见了，重新生成一次音频")
        return "audio"

    def _start_task(self, task: dict, mode: str) -> dict:
        """真正提交飞影；失败不拖死后面的队列，自动尝试下一条。"""
        task_id = str(task["id"])
        try:
            if mode == "tts":
                hifly_id = self._submit_tts(task)
            else:
                hifly_id = self._submit_audio(task)
        except Exception as exc:
            self.store.release_generation(task_id)
            self.store.update(task_id, status="failed", error=str(exc))
            self._start_next()
            raise DigitalHumanError(str(exc)) from exc
        return self.store.update(task_id, status="generating",
                                 hifly_task_id=hifly_id, error="", queue_position=0)

    def _submit_audio(self, task: dict) -> str:
        client = hifly_mod.HiFlyClient(self._config().hifly_api_key)
        file_id = client.upload_file(Path(str(task["audio_path"])))
        return client.create_by_audio(
            file_id, str(task["avatar_id"]), str(task.get("title") or "数字人成片"),
            aigc_flag=AIGC_FLAG)

    def _submit_tts(self, task: dict) -> str:
        client = hifly_mod.HiFlyClient(self._config().hifly_api_key)
        return client.create_by_tts(
            str(task["text"]), str(task["avatar_id"]),
            str(task["hifly_voice_id"]),
            str(task.get("title") or "数字人成片"), aigc_flag=AIGC_FLAG)

    def _start_next(self) -> None:
        """生成位空出来后，自动提交排队最久的一条。"""
        try:
            task = self.store.next_queued()
        except Exception:  # noqa: BLE001 —— 队列推进失败不影响当前请求返回
            return
        if task is None:
            return
        try:
            mode = self._generation_mode(task)
        except Exception as exc:  # noqa: BLE001 —— 旧任务配置失效：标记失败，继续下一条
            self.store.release_generation(str(task["id"]))
            self.store.update(str(task["id"]), status="failed", error=str(exc))
            self._start_next()
            return
        try:
            self._start_task(task, mode)
        except DigitalHumanError:
            # _start_task 已经把失败写下并继续推进下一条，这里不再往上抛。
            return

    def _resume_queue(self) -> None:
        """进程重启后：当前没有生成位但有排队任务时，自动开始下一条。"""
        if self.store.active_task_id() is not None:
            return
        self._start_next()

    def poll_video(self, task_id: str) -> dict:
        task = self._require_task(task_id)
        if task.get("status") == "queued":
            raise DigitalHumanError("这条任务还在排队，前面完成后会自动提交飞影")
        hifly_id = str(task.get("hifly_task_id") or "")
        if not hifly_id:
            raise DigitalHumanError("这条任务还没提交飞影")
        client = hifly_mod.HiFlyClient(self._config().hifly_api_key)
        state = client.get_task(hifly_id)
        if state.status in (hifly_mod.STATUS_WAITING, hifly_mod.STATUS_PROCESSING):
            return task
        if state.status == hifly_mod.STATUS_FAILED:
            self.store.release_generation(task_id)
            failed = self.store.update(task_id, status="failed",
                                       error=state.message or "飞影生成失败")
            self._start_next()
            return failed
        target = self.task_dir(task_id) / "source.mp4"
        try:
            client.download_video(state.video_url, target)
        except Exception as exc:
            return self.store.update(task_id, status="generating",
                                     error=f"成片下载失败，稍后重试：{exc}")
        capture_avatar_cover(self.root, {**task, "video_path": str(target)})
        self.store.release_generation(task_id)
        ready = self.store.update(task_id, status="ready", video_path=str(target),
                                  duration_sec=state.duration, error="")
        self._start_next()
        return ready

    # ---------- 任务 ----------

    def create_task(self, title: str, mode: str, **fields) -> dict:
        return self.store.create(title, mode, **fields)

    def rename_task(self, task_id: str, title: str) -> dict:
        text = str(title or "").strip()
        if not text:
            raise DigitalHumanError("任务名不能为空")
        return self.store.update(task_id, title=text[:20])

    def update_script(self, task_id: str, text: str, fish_voice_id: str,
                      fish_voice_title: str) -> dict:
        task = self._require_task(task_id)
        if task.get("status") not in ("draft", "failed"):
            raise DigitalHumanError("成片已生成或正在生成，改文案请重新创作")
        script = str(text or "").strip()
        if not script:
            raise DigitalHumanError("文案不能为空")
        self._clear_breath_artifacts(task_id)
        return self.store.update(
            task_id, text=script, fish_voice_id=str(fish_voice_id or ""),
            fish_voice_title=str(fish_voice_title or ""),
            audio_path="", audio_status="none", audio_duration_sec=0,
            audio_params={}, breath_status="none", breath_mode="normal",
            breath_analysis_path="", breath_original_sec=0,
            breath_processed_sec=0, breath_saved_sec=0, breath_cut_count=0,
            breath_audio_hash="", breath_applied_at="", audio_original_path="")

    def duplicate_task(self, task_id: str) -> dict:
        """重新创作：复制文案/形象/音色，但音频、封面任务号都重新来。"""
        old = self._require_task(task_id)
        title = (str(old.get("title") or "数字人成片") + " 副本")[:20]
        copied = {key: old.get(key) for key in (
            "avatar_id", "avatar_title", "voice_source", "hifly_voice_id",
            "hifly_voice_title", "fish_voice_id", "fish_voice_title", "text")}
        return self.store.create(title, str(old.get("mode") or "text"), **copied)

    def list_tasks(self) -> list[dict]:
        self._resume_queue()
        return [self._with_cover(task) for task in self.store.list_tasks()]

    def get_task(self, task_id: str) -> dict:
        return self._with_cover(self._require_task(task_id))

    def _with_cover(self, task: dict) -> dict:
        """任务卡也要显示形象封面；只加到响应里，不写回 task.json。"""
        cover = cover_path(self.root, str(task.get("avatar_id") or ""))
        if cover is not None:
            task = {**task, "avatar_cover_url": (
                f"/api/digital-human/avatars/"
                f"{quote(str(task['avatar_id']), safe='')}/cover")}
        return task

    def delete_task(self, task_id: str) -> None:
        task = self.store.get(task_id)
        if not self.store.delete(task_id):
            raise TaskNotFoundError("这条数字人任务不存在")
        if task is not None and task.get("status") in ("generating", "queued"):
            self._start_next()

    def task_dir(self, task_id: str) -> Path:
        return self.root / str(task_id)

    def video_file(self, task_id: str) -> Path:
        task = self._require_task(task_id)
        target = Path(str(task.get("video_path") or ""))
        if not target.is_file():
            raise DigitalHumanError("成片还没下载好")
        return target

    def audio_file(self, task_id: str) -> Path:
        task = self._require_task(task_id)
        target = Path(str(task.get("audio_path") or ""))
        if not target.is_file():
            raise DigitalHumanError("音频还没生成好")
        return target

    def _require_task(self, task_id: str) -> dict:
        task = self.store.get(task_id)
        if task is None:
            raise TaskNotFoundError("这条数字人任务不存在")
        return task

    def _fail(self, message: str) -> Exception:
        """混入（Fish 音色/文件上传）用的错误工厂：统一转成 DigitalHumanError。"""
        return DigitalHumanError(message)


def to_http_error(exc: Exception) -> HTTPException:
    """把 service 的异常翻成路由状态码；消息原样给人看。"""
    if isinstance(exc, TaskNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, TaskQueueFullError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TaskBusyError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (hifly_mod.HiFlyError, fish_mod.FishError)):
        return HTTPException(status_code=502, detail=str(exc))
    if isinstance(exc, (TaskStoreError, DigitalHumanError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"数字人流程出错：{exc}")
