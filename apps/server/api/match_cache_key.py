"""配镜计划缓存的 key：源片 + 本片项目配置 + 本项目素材画像 + 提示词/模型版本。

单独一个文件的原因：这里最重要的约定是**片与片、项目与项目之间缓存独立**
（用户 2026-11-06 要求），它和流水线编排是两件事；混在 `matching_pipeline.py` 里
既让那个文件涨过 300 行，也不方便单独测。

以前 key 里塞的是整个 `projects.json` / `materials_profile.json` 的哈希，结果是
**任何项目加一条素材，所有片子的计划缓存全部作废**，表现为"老是重新分析、重新出片"。

2026-11-14：配镜规则换成"一段一条素材 + 随机入点 + Top3 内随机"，
`MATCH_RULE_VERSION` 一起进 key；`detection` 段（检测阈值）也进 key，
否则改了检测阈值旧计划还命中，看起来像"改了没反应"。
"""

import json
from dataclasses import asdict

from ..domain.video.beats import SEGMENT_VERSION, SegmentConfig
from ..domain.video.match import MATCH_RULE_VERSION
from ..domain.video.materials import MaterialProfile
from ..infra.video import classify as classifier_module
from ..infra.video import copy_reader, scene_labeler, vision
from ..domain.video.copy_reading import RULE_VERSION as COPY_RULE_VERSION
from ..infra.video.choose import PROMPT_VERSION as CHOOSER_PROMPT
from ..infra.video.plan_cache import signature
from ..infra.video.script_reader import cache_version as script_cache_version
from . import detection_cache

from ..infra.project.cache_fs import cache_key


def plan_key(ctx: dict, project, app_config=None, layout: str = "") -> str:
    """这条片子的计划缓存 key：只有它自己的输入会改它。

    `app_config` 给了就把**分段参数 / 配镜规则版本 / 检测阈值**也算进去：
    改这些以后旧计划必须失效，否则"改了配置看起来没反应"。
    `layout` 是当前素材库布局指纹：库分类/文件改名后旧计划不可信，必须换 key。
    """
    return signature(
        source_hash=ctx["digest"], asset_id=ctx["asset_id"],
        project=project_fingerprint(project),
        materials=materials_fingerprint(ctx["profiles"], project.id),
        pairs_file=ctx["paths"]["pairs"],
        chooser_prompt=CHOOSER_PROMPT,
        copy_prompt=f"{copy_reader.PROMPT_VERSION}-r{COPY_RULE_VERSION}",
        classifier_prompt=classifier_module.PROMPT_VERSION,
        scene_prompt=scene_labeler.PROMPT_VERSION,
        # OCR 缓存版本带模型 + 抽帧宽度：换模型/改读字宽口径，旧文案不能再用
        script_version=script_cache_version(),
        # 按模块属性取：改切分版本时计划要一起作废，否则检测缓存失效但旧计划仍命中
        split_version=detection_cache.SPLIT_VERSION,
        # 分段参数 + 配镜规则版本 + 检测阈值都揉进这一个指纹：
        # plan_cache.signature 只认固定字段，加新参数不用改 infra 的签字接口。
        segment=segment_fingerprint(app_config),
        layout=layout,
        # 当前 provider 的模型名：切模型服务后旧计划必须失效
        model=vision.current_model())


def segment_fingerprint(app_config) -> str:
    """规则指纹：分段参数 + 配镜规则版本 + 检测阈值 + 合并阈值。

    计划缓存只认这一个串；任何一项变了旧计划都要失效（否则"改了配置没反应"）。
    """
    if app_config is None:
        return MATCH_RULE_VERSION
    settings = SegmentConfig.from_mapping(getattr(app_config, "segment", {}))
    values = {
        "version": SEGMENT_VERSION,
        "match_rule": MATCH_RULE_VERSION,
        "detection": detection_fingerprint(app_config),
        "segment": asdict(settings),
        "broll_min_sec": getattr(app_config, "broll_min_sec", 1.2),
        "broll_max_sec": getattr(app_config, "broll_max_sec", 4.5),
    }
    return _fingerprint(values)


def detection_fingerprint(app_config) -> str:
    """检测阈值的指纹；没配 detection 段（detect-dev 还没交付）就返回空。"""
    values = getattr(app_config, "detection", None) if app_config is not None else None
    return _fingerprint(values) if isinstance(values, dict) and values else ""


def project_fingerprint(project) -> str:
    """这个项目自己的配置指纹（老师/关键词/分类名+说明）；别的项目改了不影响它。"""
    return _fingerprint(asdict(project))


def materials_fingerprint(profiles: dict[str, MaterialProfile], project_id: str) -> str:
    """这个项目自己的素材画像指纹；别的项目加素材/改画像不影响这条片子的缓存。"""
    rows = [profile.to_dict() for profile in profiles.values()
            if profile.project == project_id]
    return _fingerprint(sorted(rows, key=lambda row: row["asset_id"]))


def _fingerprint(payload) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return cache_key(raw, digest_len=None, algo="sha256")
