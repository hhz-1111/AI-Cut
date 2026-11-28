"""检测结果缓存：进程内 + 落盘，/match 复用，重启也不重跑。

**为什么落盘**：检测要逐镜头调模型（慢、花钱）再查分类缓存，整份结果只放内存的话，
服务一重启就得从头再跑一遍。现在整份 `DetectionResult` 存到
`workspace/detection_cache/<key 的 sha256 前 40 位>.json`，重启后直接读回来。

**缓存什么时候失效**：key 本身带源片路径 + 修改时间 + 大小 + 总帧数 + **检测配置指纹**
—— 文件被替换、改了 `config/app.json` 的 detection 阈值都会自动换 key。落盘文件里还记
一份版本元数据（切分算法 / 分类提示词 / 模型名 / 检测配置），任何一个跟当前代码对不上就
当未命中 —— 否则改了提示词/阈值还在用旧结果，看起来像修复没生效。

**"模型没判稳"的镜头不落盘**（2026-11-19 空镜审计 P2）：那份结果里带
`KEEP_ON_FAILURE_SCENE` 的镜头下次必须重新问模型，否则公司网络差时偶发失败会被永久
固化，重新分析也修不好。成功镜头的逐镜头判断仍在 `shot_classifications.json` 里，下次命中。

**目录不可写退回纯内存**：缓存只是省时间，不该把检测搞挂（素材库可能在只读盘上）。
"""

import json
import os
from pathlib import Path
from ..infra.project.cache_fs import cache_key
from ..infra.project.json_io import write_json_atomic

from ..domain.video.detector import KEEP_ON_FAILURE_SCENE
from ..infra.video import classify, vision
from ..infra.video.detection_store import SCHEMA_VERSION, from_dict, to_dict

# 切分算法版本。改检测/合并规则（阈值/兜底方式/边界复核/短空镜并入）就 +1，
# 让旧的检测结果自动作废；计划缓存 key 也引用了它（match_cache_key.plan_key）。
# 9→10（2026-11-22 3.3）：细切段改为逐段重新打标，scenes 变了；旧检测/旧计划必须重算。
SPLIT_VERSION = "10"

#: 落盘目录（相对素材库的上一级，也就是 workspace）。
CACHE_DIRNAME = "detection_cache"


def config_fingerprint(config=None) -> str:
    """检测配置（`config/app.json` 的 detection 段）指纹；没配就是空串。

    复用计划缓存那边的 `detection_fingerprint`，保证"检测缓存失效"和"计划缓存失效"
    看的是同一份配置。延迟 import 是躲开 import 环（match_cache_key 会 import 本模块）。
    """
    if config is None or not isinstance(getattr(config, "detection", None), dict):
        return ""
    if not config.detection:
        return ""
    from .match_cache_key import detection_fingerprint
    return detection_fingerprint(config)


def key_of(video: str, total_frames: int, config=None) -> str:
    fingerprint = config_fingerprint(config)
    try:
        stat = os.stat(video)
    except OSError:
        # 测试/虚拟路径：用路径本身当 key，不因为 stat 失败把检测搞挂
        return f"{SPLIT_VERSION}|{fingerprint}|{video}|missing|{total_frames}"
    return f"{SPLIT_VERSION}|{fingerprint}|{video}|{stat.st_mtime_ns}|{stat.st_size}|{total_frames}"


def versions(config=None) -> dict[str, str]:
    """落盘时记的版本元数据；读的时候必须完全一致才算命中。

    model 取**当前 provider 的模型名**：切模型服务后旧检测结果必须失效，
    否则会拿上一个模型的判断当新模型的答案。
    """
    return {"split": SPLIT_VERSION, "classify": classify.PROMPT_VERSION,
            "model": vision.current_model(), "detection": config_fingerprint(config)}


def relpath_of(workspace, key: str) -> str:
    """落盘文件相对 workspace 的路径（写进工程 manifest，GC 按它找对象）。"""
    root = Path(workspace)
    return _path_of(root, key).relative_to(root).as_posix()


def get_detection(state, key: str, fps: float = 30.0, config=None):
    """先查内存，再查磁盘；都没命中返回 None。

    "模型没判稳"的结果一律当未命中（P2：下次重新分析要重问失败镜头），
    内存里如果还留着这种旧结果也顺手扔掉。
    """
    cached = state.detection_cache.get(key)
    if cached is not None:
        if has_unsteady(cached):
            state.detection_cache.pop(key, None)
            return None
        return cached

    result = _load(_workspace_of(state), key, fps, config)
    if result is None or has_unsteady(result):
        return None
    state.detection_cache[key] = result
    return result


def put_detection(state, key: str, result, fps: float = 30.0, config=None) -> None:
    """存进内存，顺手落盘（落盘失败只当没有磁盘缓存）。

    有"没判稳"镜头的检测结果**不写**：本次分析照常用这份结果出计划，
    但下次重新分析必须重新问那几个镜头。成功镜头的分类缓存仍会命中。
    """
    if has_unsteady(result):
        return
    state.detection_cache[key] = result
    _save(_workspace_of(state), key, result, fps, config)


def has_unsteady(result) -> bool:
    """这份检测结果里有没有"模型没判稳、按保留处理"的镜头。"""
    return any(scene == KEEP_ON_FAILURE_SCENE for scene in result.scenes)


def _workspace_of(state) -> Path | None:
    """落盘根目录 = 素材库的上一级（跟 plan_cache 同一套约定）。"""
    try:
        return Path(state.config.library_dir).parent
    except AttributeError:
        # 测试/精简 state 没有 config 或 library_dir：只保留内存缓存
        return None


def _load(workspace: Path | None, key: str, fps: float, config=None):
    if workspace is None:
        return None
    try:
        payload = json.loads(_path_of(workspace, key).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # 没写过 / 文件被外部改坏：都当未命中，不炸
        return None
    if not _fresh(payload, config):
        return None
    return from_dict(payload.get("detection"), fps)


def _fresh(payload, config=None) -> bool:
    """schema 和版本号（含检测配置指纹）全对上才算命中。"""
    if not isinstance(payload, dict):
        return False
    return (payload.get("schema") == SCHEMA_VERSION
            and payload.get("versions") == versions(config))


def _save(workspace: Path | None, key: str, result, fps: float, config=None) -> None:
    if workspace is None:
        return
    target = _path_of(workspace, key)
    payload = {"schema": SCHEMA_VERSION, "versions": versions(config),
               "detection": to_dict(result, fps)}
    try:
        write_json_atomic(target, payload, indent=None)
    except OSError:
        # 目录不可写/磁盘满：退回纯内存，检测照常跑
        return


def _path_of(workspace, key: str) -> Path:
    digest = cache_key(key, digest_len=40, algo="sha256")
    return Path(workspace) / CACHE_DIRNAME / f"{digest}.json"
