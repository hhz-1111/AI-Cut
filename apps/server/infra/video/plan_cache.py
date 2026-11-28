"""整条分镜计划的缓存：同样的片子 + 同样的项目/素材，直接返回上次结果。

为什么要它：检测一条片子要逐镜头调模型（慢又花钱），可只要输入没变，结果就该一样。
逐段的"挑素材"缓存（matching_cache）只省配镜那几次调用，检测和读字幕仍会重跑；
这里缓存整条计划，重复点「拆分并配空镜」可以秒回。

**片与片、项目与项目之间必须独立**（用户 2026-11-06 要求）：key 只算
"这条片子自己的源片 + 它所属项目的配置 + 这个项目自己的素材画像"。
以前塞的是整个 projects.json / materials_profile.json 的哈希，结果是
**任何项目加一条素材，所有片子的计划缓存全部作废**，每次都重新分析、重新出片。

什么变了会让缓存失效：这条片子的源片内容、它所属项目的配置、这个项目的素材画像、
标准答案库、检测/打标/配镜的提示词版本、模型名、脚本缓存版本。
**别的项目/别的片子的变化不算输入。**
"""

import hashlib
import json
import time
from pathlib import Path
from ..project.cache_fs import cache_key

from ..project.json_io import write_json_atomic

# 缓存版本。2→3 是因为空镜开始做长镜头内部细切：段数和边界都变了，
# 不升版本的话磁盘上的旧计划会原样返回，细切看起来像没生效。
# 4→5：key 从"全库指纹"改成"本片项目 + 本项目素材"指纹，旧 key 一律作废。
# 5→6：key 加素材库布局指纹，库分类/文件改名后旧计划自动失效；旧缓存整体作废一次。
# 提示词版本不在这里，在 signature 里。
VERSION = "6"
CACHE_DIRNAME = "plan_cache"
LAST_DIRNAME = "last_plans"


def file_hash(path) -> str:
    """文件内容的 sha256。文件不在就返回空串（让调用方把它当"输入缺失"）。"""
    target = Path(path)
    if not target.is_file():
        return ""
    digest = hashlib.sha256()
    with open(target, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def layout_fingerprint(asset_ids) -> str:
    """素材库布局指纹：只看「库里有哪些 asset_id」，分类/文件改名就变。

    小写去重排序后再哈希，和扫盘顺序无关；同一布局键稳定，库一变所有计划/配镜
    缓存失效一次。**只放这一处实现**，matching_cache 也调它。
    """
    rows = sorted({str(item).strip().lower() for item in asset_ids
                   if str(item).strip()})
    raw = "\n".join(rows)
    return cache_key(raw, digest_len=None, algo="sha256")


def signature(*, source_path=None, source_hash: str = "", asset_id: str,
              project: str, materials: str, pairs_file,
              chooser_prompt: str,
              classifier_prompt: str, scene_prompt: str,
              script_version: str, model: str,
              split_version: str = "", copy_prompt: str = "",
              segment: str = "", layout: str = "") -> str:
    """把所有会影响这条片子配镜结果的输入揉成一个 key。

    project / materials 是**指纹**（调用方用 `project_fingerprint` /
    `materials_fingerprint` 算好），只覆盖这条片子所属项目和这个项目的素材：
    别的项目加素材、跑别的片子都不会改这里的 key。
    source_hash 给了就直接用（调用方已经算过整文件哈希，别重复读大文件）。
    split_version 是检测切分算法版本：它变了检测缓存会作废，计划也该一起作废，
    否则会先白花一次检测的钱再命中旧计划。
    segment 是分段规则指纹（模式/目标句数/合并阈值）：改了必须让旧计划失效。
    """
    payload = {
        "schema": VERSION,
        "asset_id": asset_id,
        "source": source_hash or file_hash(source_path),
        "project": project,
        "materials": materials,
        "pairs": file_hash(pairs_file),
        "chooser_prompt": chooser_prompt,
        "copy_prompt": copy_prompt,
        "classifier_prompt": classifier_prompt,
        "scene_prompt": scene_prompt,
        "script_version": script_version,
        "split_version": split_version,
        "segment": segment,
        "layout": layout,
        "model": model,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load(workspace, key: str) -> dict | None:
    """命中就返回计划 dict，没有就 None。"""
    target = Path(workspace) / CACHE_DIRNAME / f"{key}.json"
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if payload.get("schema") != VERSION:
        return None
    plan = payload.get("plan")
    return dict(plan) if isinstance(plan, dict) else None


def save(workspace, key: str, plan: dict) -> None:
    folder = Path(workspace) / CACHE_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{key}.json"
    write_json_atomic(target, {"schema": VERSION, "saved_at": time.time(), "plan": plan})


def remember_last(workspace, project_id: str, plan: dict,
                  layout: str = "") -> None:
    """记一份"这个工程最近一次配好的方案"。

    JobManager 只在内存里，服务重启后 job_id 就失效了；编辑器还拿着旧 job_id
    来 apply-plan 时会报"配镜任务不在了"。这份快照只给 apply-plan 兜底，
    和整条计划缓存分开存，避免去重历史变化导致缓存 key 变了就找不回来。
    """
    folder = Path(workspace) / LAST_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{_project_key(project_id)}.json"
    write_json_atomic(target, {"project_id": project_id, "saved_at": time.time(),
                              "layout": layout, "plan": plan})


def load_last(workspace, project_id: str, layout: str = "") -> dict | None:
    target = Path(workspace) / LAST_DIRNAME / f"{_project_key(project_id)}.json"
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if payload.get("project_id") != project_id:
        return None
    # 库布局变了或旧文件没有布局指纹：这份快照里的素材 id 不可信，宁可让用户重跑
    if layout and payload.get("layout") != layout:
        return None
    plan = payload.get("plan")
    return dict(plan) if isinstance(plan, dict) else None


def forget_last(workspace, project_id: str) -> None:
    """删工程时把它那份"最近方案"快照一起删掉（这个文件只属于这个工程）。"""
    target = Path(workspace) / LAST_DIRNAME / f"{_project_key(project_id)}.json"
    target.unlink(missing_ok=True)


def _project_key(project_id: str) -> str:
    return cache_key(project_id, digest_len=24, algo="sha256")

