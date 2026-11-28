"""读「最近一次配好的分镜方案」。

为什么需要：前端只把方案放在 sessionStorage 里，一换标签页/重开浏览器就没了，
手动精修页会退化成"只能改字幕、不能动空镜"。后端其实一直留着最近一份计划快照
（服务重启后 apply-plan 也靠它兜底，见 `infra/video/plan_cache.remember_last`），
这个接口把它给前端当兜底读。
"""

from fastapi import APIRouter, HTTPException, Request

from .apply_support import merged_last_plan
from .deps import load_record

router = APIRouter()


@router.get("/projects/{project_id}/plan", tags=["match"])
def project_plan(request: Request, project_id: str) -> dict:
    """最近一次配镜的方案（只读）。没有就给 404，前端照常显示"去分析"。

    读的时候按当前剪辑规则合并过短的空镜段，保证页面看到的和套用的一致。
    """
    load_record(request, project_id)
    plan = merged_last_plan(request.app.state, project_id)
    if plan is None:
        raise HTTPException(status_code=404,
                            detail="这个工程还没有配过镜，先去分析页拆一次")
    # job_id 用 "disk"：apply-plan 拿不到任务时会自动读同一份磁盘快照，不需要真 job。
    return {"job_id": "disk", "plan": plan}
