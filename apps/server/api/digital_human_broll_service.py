"""数字人成片的 P2 排空镜：读文案、只读素材库，生成独立方案。"""

from datetime import datetime, timezone
from pathlib import Path
import shutil

from ..domain.digital_human.placement import material_candidates, plan_placement
from ..domain.digital_human.plan_prompt import build_prompt, decisions_ok, parse_decisions
from ..domain.digital_human.transcript import default_style, subtitles_of, timed_clauses
from ..domain.project import ProjectNotFound
from ..domain.project.models import KIND_DIGITAL_HUMAN
from ..domain.render.sources import apply_source
from ..domain.timeline import Timeline
from ..domain.timeline.models import Broll
from ..domain.timeline.timecode import DEFAULT_FPS
from ..infra.digital_human.store import DigitalHumanTaskStore, TaskNotFoundError
from ..infra.digital_human.vad import SileroVad, VadError
from ..infra.project.json_io import read_json_or, write_json_atomic
from ..infra.video.vision import VisionUnavailable, ask_json

PLAN_NAME = "broll_plan.json"
#: 字幕/空镜时间算法版本。老工程没有它，重新应用时会补一次对齐后的字幕。
#: vad-2：边界离停顿超过 1.5s 就不硬吸（vad-1 会把远处的停顿也吸过来）。
TIMING_VAD = "vad-2"
TIMING_TEXT = "text-1"
PROJECT_WORDS = {
    "瑜伽": ("瑜伽", "经络", "五行", "示例老师乙"),
    "普拉提": ("普拉提", "塑形", "美体", "示例老师甲"),
}


class BrollError(RuntimeError):
    """P2 排空镜失败；消息直接给人看。"""


class DigitalHumanBrollService:
    def __init__(self, root: Path, store: DigitalHumanTaskStore,
                 materials_provider, config_provider,
                 state_provider=None) -> None:
        self.root = Path(root)
        self.store = store
        self.materials = materials_provider
        self.config = config_provider
        self.state = state_provider

    def view(self, task_id: str) -> dict:
        task = self._task(task_id)
        data = read_json_or(self._plan_path(task_id), {})
        if not isinstance(data, dict) or not data:
            return {"task_id": task_id, "status": "none", "project_id": "",
                    "project_name": "", "original_sec": 0, "broll_sec": 0,
                    "face_ratio": 0, "broll_ratio": 0, "segments": [],
                    "warnings": []}
        return {"task_id": task_id, "status": "ready", **data}

    def plan(self, task_id: str) -> dict:
        task = self._task(task_id)
        if task.get("status") != "ready":
            raise BrollError("数字人原片还没生成好，先等生成成功")
        text, catalog, project_id, rows, duration = self._plan_inputs(task)
        spans = _speech_spans(task)
        clauses = timed_clauses(text, duration, speech_spans=spans or None)
        decisions, warnings, planner = self._decisions_of(project_id, clauses, rows,
                                                          catalog)
        plan = plan_placement(text, duration, project_id, rows,
                              decisions=decisions or None, clauses=clauses,
                              catalog=catalog, planner=planner)
        plan["warnings"] = warnings + plan["warnings"]
        payload = {**plan, "project_name": _project_name(catalog, project_id),
                   "generated_at": _now(), "speech_spans": _spans_payload(spans),
                   "timing": TIMING_VAD if spans else TIMING_TEXT}
        write_json_atomic(self._plan_path(task_id), payload)
        self.store.update(
            task_id, broll_status="ready", broll_project=project_id,
            broll_project_name=payload["project_name"],
            broll_plan_path=str(self._plan_path(task_id)),
            broll_original_sec=round(duration, 3),
            broll_sec=plan["broll_sec"], broll_face_ratio=plan["face_ratio"],
            broll_broll_ratio=plan["broll_ratio"],
            broll_segment_count=len(plan["segments"]),
            broll_generated_at=payload["generated_at"])
        return {"task_id": task_id, "status": "ready", **payload}

    def _plan_inputs(self, task: dict) -> tuple:
        """校验文案/项目/素材/时长，返回排空镜要用的输入。"""
        text = str(task.get("text") or "").strip()
        if not text:
            raise BrollError("这条任务没有文案，没法按文案排空镜")
        catalog = self.config().projects
        project_id = _project_of(text, catalog)
        if not project_id:
            raise BrollError("认不出文案属于瑜伽还是普拉提，先确认项目")
        rows = [row for row in self.materials()
                if str(row.get("project") or "") == project_id]
        if not rows:
            raise BrollError(f"素材库里没有「{project_id}」的空镜素材")
        duration = _duration_of(task)
        if duration <= 0:
            raise BrollError("数字人原片没有可用的视频时长")
        return text, catalog, project_id, rows, duration

    def _decisions_of(self, project_id: str, clauses: list[dict],
                      rows: list[dict], catalog) -> tuple:
        """有 MIMO key 就问模型；没 key / 没返回有效判断都走规则兜底。"""
        no_key = "没配 MIMO key，这次用规则版排空镜；配好 key 后可重新生成"
        if not self.config().has_vision_key():
            return None, [no_key], "rules"
        candidates = material_candidates(project_id, rows, catalog)
        prompt = build_prompt(catalog, project_id, clauses, candidates)
        try:
            data = ask_json([], prompt, check=decisions_ok,
                            key=self.config().vision_api_key, max_tokens=3000,
                            thinking="disabled")
        except VisionUnavailable:
            return None, ["MIMO 调用失败，这次用规则兜底"], "rules"
        if not data:
            return None, ["MIMO 没返回有效判断，这次用规则兜底"], "rules"
        decisions, warnings = parse_decisions(data, clauses, project_id, catalog,
                                              len(candidates))
        if not decisions:
            warnings.append("MIMO 没返回可用判断，这次用规则兜底")
            return None, warnings, "rules"
        return decisions, warnings, "mimo"

    def apply(self, task_id: str) -> dict:
        """把方案写成数字人工程；工程被删了就重建，方案/时间算法变了就刷新。"""
        task = self._task(task_id)
        data = read_json_or(self._plan_path(task_id), {})
        if not data:
            raise BrollError("还没生成空镜方案，先生成方案")
        state = self.state() if self.state else None
        if state is None:
            raise BrollError("工程服务没准备好")
        spans = _spans_of_plan(data) or _speech_spans(task)
        timing = TIMING_VAD if spans else TIMING_TEXT
        record = self._project_of_task(task, state)
        if record is None:
            return self._create_project(task, data, state, spans, timing)
        same_plan = _digital_plan_at(record) == _plan_at_of(data)
        if same_plan and _digital_timing(record) == timing:
            return _editor_of(record.id)
        if same_plan:
            return self._refresh_subtitles(task, data, record, state, spans, timing)
        return self._refresh_project(task, data, record, state, spans, timing)

    def _project_of_task(self, task: dict, state):
        """任务指向的工程。工程被删了就清掉旧指向，下次按新工程重建。"""
        project_id = str(task.get("broll_project_id") or "")
        if not project_id:
            return None
        try:
            return state.repository.get(project_id)
        except ProjectNotFound:
            self.store.update(task["id"], broll_project_id="")
            return None

    def _create_project(self, task: dict, data: dict, state, spans, timing) -> dict:
        task_id = str(task["id"])
        video = Path(str(task.get("video_path") or ""))
        if not video.is_file():
            raise BrollError("这条任务的数字人原片文件不见了，没法建工程")
        asset_id = _register_video(state, video, task_id)
        timeline = Timeline(project_id="pending", fps=DEFAULT_FPS,
                            duration_frames=0)
        timeline = apply_source(timeline, asset_id,
                                state.library_factory([asset_id]), state.probe)
        timeline.meta = {"digital_task_id": task_id, "digital_plan_at": _plan_at_of(data),
                         "digital_timing": timing}
        _fill_plan(timeline, data, task, spans)
        record = state.repository.create(str(task.get("title") or "数字人成片"),
                                         timeline.to_dict(),
                                         kind=KIND_DIGITAL_HUMAN)
        self.store.update(task_id, broll_project_id=record.id)
        return _editor_of(record.id)

    def _refresh_subtitles(self, task: dict, data: dict, record, state,
                           spans, timing) -> dict:
        """方案没变、只换了字幕时间算法：保留空镜，只重排字幕。"""
        timeline = Timeline.from_dict(record.timeline)
        _fill_subtitles(timeline, task, spans)
        timeline.meta = {**timeline.meta, "digital_timing": timing}
        saved = state.repository.save_timeline(record.id, timeline.to_dict(),
                                               record.version)
        return _editor_of(saved.id)

    def _refresh_project(self, task: dict, data: dict, record, state,
                         spans, timing) -> dict:
        """重新生成过方案：保留源片，覆盖空镜和字幕。"""
        timeline = Timeline.from_dict(record.timeline)
        _fill_plan(timeline, data, task, spans)
        timeline.meta = {**timeline.meta, "digital_plan_at": _plan_at_of(data),
                         "digital_timing": timing}
        saved = state.repository.save_timeline(record.id, timeline.to_dict(),
                                               record.version)
        return _editor_of(saved.id)

    def _task(self, task_id: str) -> dict:
        task = self.store.get(task_id)
        if task is None:
            raise TaskNotFoundError("这条数字人任务不存在")
        return task

    def _plan_path(self, task_id: str) -> Path:
        return self.root / str(task_id) / PLAN_NAME


def _project_of(text: str, catalog) -> str:
    hits = [project.id for project in catalog.projects
            if any(word in text for word in
                   (*PROJECT_WORDS.get(project.id, ()), *project.keywords))]
    if len(set(hits)) == 1:
        return hits[0]
    return ""


def _project_name(catalog, project_id: str) -> str:
    project = catalog.by_id(project_id)
    return project.id if project is not None else project_id


def _duration_of(task: dict) -> float:
    for key in ("duration_sec", "audio_duration_sec"):
        try:
            value = float(task.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    return 0.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _plan_at_of(data: dict) -> str:
    return str(data.get("generated_at") or "")


def _digital_plan_at(record) -> str:
    meta = record.timeline.get("meta") or {}
    return str(meta.get("digital_plan_at") or "")


def _digital_timing(record) -> str:
    meta = record.timeline.get("meta") or {}
    return str(meta.get("digital_timing") or "")


def _editor_of(project_id: str) -> dict:
    return {"project_id": project_id, "editor_href": f"#/p/{project_id}/edit"}


def _fill_plan(timeline, data: dict, task: dict,
               spans: list[tuple[float, float]] | None) -> None:
    """把方案的空镜和整轨字幕写进时间轴。"""
    timeline.brolls = _brolls_of(data.get("segments") or [],
                                 timeline.duration_frames, float(timeline.fps))
    _fill_subtitles(timeline, task, spans)


def _fill_subtitles(timeline, task: dict,
                    spans: list[tuple[float, float]] | None) -> None:
    lines = subtitles_of(str(task.get("text") or ""), timeline.duration_frames,
                         timeline.fps, speech_spans=spans or None)
    timeline.subtitles = {"enabled": bool(lines), "lines": lines,
                          "style": default_style(),
                          "style_source": {"kind": "digital_human"}}


def _speech_spans(task: dict) -> list[tuple[float, float]]:
    """任务的真实语音段（VAD）。没有本地音频/VAD 不可用就返回空，退回字宽均摊。"""
    path = Path(str(task.get("audio_path") or ""))
    if not path.is_file():
        path = Path(str(task.get("video_path") or ""))
    if not path.is_file():
        return []
    try:
        spans, _total = SileroVad().detect(path)
    except (VadError, OSError, ValueError):
        return []
    return [(round(span.start_ms / 1000, 3), round(span.end_ms / 1000, 3))
            for span in spans]


def _spans_payload(spans: list[tuple[float, float]]) -> list[list[float]]:
    return [[start, end] for start, end in spans]


def _spans_of_plan(data: dict) -> list[tuple[float, float]]:
    rows = data.get("speech_spans")
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows:
        if isinstance(row, (list, tuple)) and len(row) == 2:
            start, end = float(row[0]), float(row[1])
            if end > start >= 0:
                result.append((start, end))
    return result


def _register_video(state, video: Path, task_id: str) -> str:
    """把数字人成片放进库里的隐藏源片目录；collect_rows 不会把它当空镜素材。"""
    root = Path(state.config.library_dir)
    folder = root / "_digital_human_src"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{task_id}.mp4"
    if not target.is_file():
        shutil.copyfile(video, target)
    library = state.library_factory([])
    for entry in library.entries():
        if entry.path.resolve() == target.resolve():
            return entry.asset_id
    raise BrollError("数字人原片登记到素材库失败")


def _brolls_of(segments: list[dict], duration_frames: int, fps: float) -> list[Broll]:
    brolls: list[Broll] = []
    for index, segment in enumerate(segments):
        start = max(0, min(int(round(float(segment.get("start_sec") or 0) * fps)),
                           duration_frames))
        end = max(start, min(int(round(float(segment.get("end_sec") or 0) * fps)),
                            duration_frames))
        asset_id = str(segment.get("asset_id") or "")
        if end <= start or not asset_id:
            continue
        brolls.append(Broll(
            id=f"br_{index:03d}", start_frame=start, end_frame=end,
            status="ai", confidence=0.8,
            semantics={"role": segment.get("role", ""), "reason": segment.get("reason", ""),
                       "category": segment.get("category", ""), "text": segment.get("text", "")},
            asset={"asset_id": asset_id},
            fit={"mode": "cover_crop"},
        ))
    return brolls
