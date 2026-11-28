"""两个采纳入口（apply-plan / broll-intervals）共用的落盘上下文。

它们要的是同一套东西：读工程、存时间轴、找源片文案、判断这条片子属于哪个项目、
把用过的素材记进跨片去重历史。差别只在"brolls 从哪来"，所以那部分留在各自的
routes 里，这里只放两边都要的。

为什么放在 api 层：这些都要碰仓库、素材库、磁盘缓存（infra 的具体实现），
而 domain 不许 import infra（AGENTS §2.4）。api 是装配层，允许。
"""

from pathlib import Path

from fastapi import HTTPException, status

from ..domain.limits import BROLL_MAX_SEC
from ..domain.project import ProjectNotFound, VersionConflict
from ..domain.render.assets import AssetNotFound
from ..domain.video.beats import SEGMENT_VERSION
from ..domain.video.match import MATCH_RULE_VERSION
from ..domain.video.plan_snapshot import is_fresh
from ..domain.video.script import VideoScript
from ..infra.video import reuse
from ..infra.video.materials import content_hash
from ..infra.video.plan_cache import file_hash, layout_fingerprint, load_last
from ..infra.video.script_reader import load_scripts

NO_SCRIPT_WARNING = "没读到这条片子的字幕，替换段会没有新字幕（先重新拆分一次再采纳）"


#: 测试可替换的缓存文件位置；None = 跟 config.workspace_dir 走（默认同旧行为）
SCRIPTS_CACHE: Path | None = None
REUSE_HISTORY: Path | None = None


def _workspace(state) -> Path:
    """工作目录跟配置走（默认就是仓库根的 workspace）。"""
    return state.config.workspace_dir


def _scripts_cache(state) -> Path:
    return SCRIPTS_CACHE or _workspace(state) / "video_scripts.json"


def _reuse_history(state) -> Path:
    return REUSE_HISTORY or _workspace(state) / reuse.CACHE_NAME


def project_record(state, project_id: str):
    """读工程记录；不存在就给 404 的人话。"""
    try:
        return state.repository.get(project_id)
    except ProjectNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def save_timeline(state, project_id: str, data: dict, version: int):
    """带乐观锁存时间轴；版本对不上给 409，响应里带服务端版本号。"""
    try:
        return state.repository.save_timeline(project_id, data, version)
    except VersionConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": str(exc), "server_version": exc.server_version},
        ) from exc


def library_layout(state) -> str:
    """当前素材库布局指纹；库读不到返回 missing，任何真实快照都不会命中。"""
    try:
        return layout_fingerprint(state.library_factory([]).keys())
    except AssetNotFound:
        return "missing"


def last_plan(state, project_id: str) -> dict | None:
    """这个工程最近一次配好的方案；布局变了旧快照不算数。"""
    return load_last(_workspace(state), project_id, library_layout(state))


def merged_last_plan(state, project_id: str) -> dict | None:
    """最近方案，但先按当前剪辑规则合并短空镜段。

    计划快照可能是旧版本（段切得太碎 / 旧规则切点 / 超长段），直接套会让成片还是
    "一秒一刀"或者造出超长空镜；读的时候先按规则版本和单条时长过一遍，
    不合格就当没有快照（让界面提示重新分析），不再让旧快照绕过新规则。
    """
    plan = last_plan(state, project_id)
    if plan is None:
        return None
    if not is_fresh(plan, segment_version=SEGMENT_VERSION,
                    match_rule_version=MATCH_RULE_VERSION,
                    max_broll_sec=getattr(state.config, "broll_max_sec", BROLL_MAX_SEC)):
        return None
    from ..domain.video.plan import merge_short_segments

    return merge_short_segments(plan, min_sec=state.config.broll_min_sec,
                                max_sec=state.config.broll_max_sec)


def film_project(state, timeline, project_id: str) -> str:
    """这条片子属于哪个项目：现有 broll 语义 > 最近一次配镜计划 > 源片在库里的位置。

    直接写区间时请求里没有项目字段（区间只带分类），但"素材不能串项目"必须校验，
    所以从这几处确定项目。都确定不了就返回空串（只校验它是不是空镜素材）。
    """
    for broll in timeline.brolls:
        project = str(broll.semantics.get("project", ""))
        if project:
            return project
    remembered = last_plan(state, project_id) or {}
    if remembered.get("project"):
        return str(remembered["project"])
    return _source_project(state, timeline)


def _source_project(state, timeline) -> str:
    """源片放在 `library/<项目>/...` 时位置就是项目；没登记的项目（比如「上传」）不算。"""
    asset_id = str(timeline.base.get("asset_id", ""))
    if not asset_id:
        return ""
    try:
        entry = state.library_factory([asset_id]).entry_of(asset_id)
    except AssetNotFound:
        return ""
    return entry.project if state.config.projects.by_id(entry.project) else ""


def source_digest(state, asset_id: str) -> str:
    """源片内容哈希。取不到路径就当没有（字幕查找会退到前缀兜底）。"""
    try:
        path = state.library_factory([asset_id]).path_of(asset_id)
    except AssetNotFound:
        return ""
    return file_hash(path)


def script_for(scripts: dict[str, VideoScript], asset_id: str,
               digest: str = "") -> VideoScript | None:
    """从字幕缓存里挑这条片子的文案。纯函数，方便单独测。"""
    if asset_id in scripts:
        return scripts[asset_id]
    if digest and f"{asset_id}@{digest}" in scripts:
        return scripts[f"{asset_id}@{digest}"]

    # 内容对不上（比如片子被重新剪过）：用同 asset_id 最新的一条，总比没有字幕强
    prefix = f"{asset_id}@"
    matches = [key for key in scripts if key.startswith(prefix)]
    return scripts[matches[-1]] if matches else None


def script_of_source(state, asset_id: str) -> VideoScript | None:
    """找源片的字幕：先按 asset_id，再按「asset_id@内容哈希」，最后按前缀兜底。

    文案缓存现在的 key 带内容指纹（`上传/sample_v03@<sha256>`）：同一个 asset_id
    换了文件，旧文案不能再用。但补字幕时手上只有 asset_id，所以要拿源片文件
    现算一次哈希，才能对上刚上传的片子 —— 不这样做新片子的字幕永远是空的。
    """
    if not asset_id:
        return None
    return script_for(load_scripts(_scripts_cache(state)), asset_id,
                      source_digest(state, asset_id))


def record_reuse(state, timeline, brolls: list[dict]) -> None:
    """采纳也是"用了这些素材"：记进使用历史，素材详情里的"被用过几次"靠它。

    **只算本片用到的几条**，不再把整个素材库重新哈希一遍（那要读 500MB+，
    每次出片白等半秒）。内容哈希直接用 media_index 里现成的（按 mtime+size 缓存）。
    跨片去重 2026-11-05 已按用户要求去掉，这里只留统计。
    """
    used = {str(item.get("asset", {}).get("asset_id", "")) for item in brolls}
    used.discard("")
    if not used:
        return
    library = state.library_factory([])
    hashes: set[str] = set()
    for asset_id in used:
        try:
            entry = library.entry_of(asset_id)
        except AssetNotFound:
            continue
        info = state.media_index.info_of(entry)
        digest = str((info or {}).get("content_hash", ""))
        if not digest:
            # 媒体索引没这条（文件刚换过/探测不了）就单独哈希这一条，别整库重算
            try:
                digest = content_hash(entry.path)
            except OSError:
                continue
        hashes.add(digest)
    if not hashes:
        return
    history = reuse.load_history(_reuse_history(state))
    reuse.record(history, str(timeline.base.get("asset_id", "")), hashes)
    reuse.save_history(_reuse_history(state), history)
