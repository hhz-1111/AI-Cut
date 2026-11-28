"""一键出片的后台任务：写方案 → 重建字幕 → 渲染。

以前自动出片是三个同步 HTTP（apply-plan / subtitles/rebuild / render），
冷启动时前端只能干等：写入卡 7~12 秒、渲染卡 16 秒，没有进度也不能取消。
现在走 `JobManager`（和配镜共用单线程队列），前端轮询 `/jobs/{id}` 就能看到
"写入方案 → 重建字幕 → 渲染 x/y 帧"。

三个步骤调的还是同一套编排（apply_flow / routes_render._run_export），
所以出片结果和以前逐字节一致；这里只多了进度上报。
"""

from ..domain.project import STATUS_DONE, STATUS_FAILED, STATUS_RENDERING
from . import apply_flow, apply_support
from .routes_render import _run_export
from .schemas_export import RenderExportRequest

#: 进度分段：写方案 1~30，重建字幕 30~45，渲染 45~98（100 由任务管理器给）。
RENDER_BASE = 45
RENDER_SPAN = 53


def run_export_job(state, project_id: str, body, progress) -> dict:
    """跑完整套出片。异常原样往上抛，任务层写进 job.error。

    body.apply_plan / body.rebuild_subtitles 是 False 时跳过对应步骤：
    自动出片两个都跑；手动导出只渲染（时间轴和字幕已经编辑好了）。
    """
    progress(2, "准备方案…")
    state.repository.set_status(project_id, STATUS_RENDERING)
    try:
        applied = _apply(state, project_id, body, progress)
        rebuilt, rebuild_failure = _rebuild_step(state, project_id, body, progress)

        record = state.repository.get(project_id)
        progress(RENDER_BASE, "准备渲染…")
        # 手动导出弹窗选的画面设置（尺寸/帧率）要一并带过去；这里重建请求时漏一个
        # 就等于界面上选了也不生效。
        render_body = RenderExportRequest(
            filename=body.filename, folder=body.folder, logo=body.logo,
            logo_key=getattr(body, "logo_key", ""),
            warning=body.warning, version=record.version,
            canvas_w=body.canvas_w, canvas_h=body.canvas_h, fps=body.fps)
        rendered = _run_export(state, record, render_body,
                               frame_progress=_frame_progress(progress))
        if rebuild_failure:
            _note_rebuild_failure(state, project_id, rendered, rebuild_failure)
    except Exception:
        state.repository.set_status(project_id, STATUS_FAILED)
        raise

    state.repository.set_status(project_id, STATUS_DONE)
    return {"apply": applied, "rebuild": rebuilt, "render": rendered.model_dump()}


def _apply(state, project_id: str, body, progress) -> dict | None:
    if not body.apply_plan:
        return None
    plan = _plan_of(state, project_id, body.job_id)
    progress(6, "写入空镜和字幕…")
    return apply_flow.apply_plan_to_timeline(
        state, project_id, plan, version=body.version,
        overrides={}, skips=[], merges=[], subtitles_mode="keep")


def _rebuild_step(state, project_id: str, body, progress) -> tuple[dict | None, str]:
    """返回 (重建结果, 失败原因)。没开重建就是 (None, "")。"""
    if not body.rebuild_subtitles:
        return None, ""
    record = state.repository.get(project_id)
    progress(30, "重建字幕…")
    return _rebuild(state, project_id, record.version)


def _rebuild(state, project_id: str, version: int) -> tuple[dict, str]:
    """重建字幕。**失败了不能拖垮出片** —— 但失败原因必须带出去给人看。

    静默沿用旧字幕，正是"同一句出现两次"一直没被发现的直接原因。
    """
    try:
        result = apply_flow.rebuild_subtitles_to_timeline(state, project_id, version)
        return result, ""
    except Exception as exc:  # noqa: BLE001 —— 文案没读到/量样式失败都只是"字幕先沿用旧的"
        note = (f"字幕没重建成功：{exc}；成片会用旧字幕行。"
                f"请到手动精修页点「按原片重建字幕」补一次。")
        return {"version": version, "lines": [], "warnings": [note]}, note


def _note_rebuild_failure(state, project_id: str, rendered, note: str) -> None:
    """把重建失败写进任务结果的 render.warnings，以及工程里存着的成片提醒。

    前端只展示 warnings 列表，所以两处都要追加；不中断渲染是刻意的（老行为）。
    """
    rendered.warnings.append(note)
    record = state.repository.get(project_id)
    output = dict(record.output or {})
    output["warnings"] = list(output.get("warnings") or []) + [note]
    state.repository.set_output(project_id, output)


def _frame_progress(progress):
    def report(item) -> None:
        percent = RENDER_BASE + int(RENDER_SPAN * float(item.ratio))
        progress(percent, f"渲染中 {item.frame}/{item.total_frames} 帧")
    return report


def _plan_of(state, project_id: str, job_id: str) -> dict:
    """拿这次要套用的方案：内存任务结果 > 磁盘上最近一次配好的方案。"""
    job = state.jobs.get(job_id) if job_id else None
    if (job is not None and job.status == "done"
            and isinstance(job.result, dict)
            and job.meta.get("project_id") == project_id):
        return job.result
    remembered = apply_support.merged_last_plan(state, project_id)
    if remembered is None:
        raise RuntimeError("这个配镜任务不在了（服务重启过？）请重新拆分，会命中缓存")
    return remembered
