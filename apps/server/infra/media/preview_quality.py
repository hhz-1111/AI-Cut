"""预览画质档位：540/720/1080 只在这里定义一套。

为什么不放在各自模块：代理 profile 字符串（`540p`/`720p`/`1080p`）、前端传的整型档位
（540/720/1080）、缓存档位阈值（≤540 / ≤720）原本是三份独立定义，加一档要改三处。
前端 `previewQuality.ts` 的语义保持不变：三档、默认 540、非法值忽略。
"""

PROFILE_COMPAT = "compat"
PROFILE_540P = "540p"
PROFILE_720P = "720p"
PROFILE_1080P = "1080p"
PROFILES = (PROFILE_COMPAT, PROFILE_540P, PROFILE_720P, PROFILE_1080P)

#: 前端传的整型档位；默认 540（编辑器预览默认画质）。
QUALITIES = (540, 720, 1080)
DEFAULT_QUALITY = 540

#: 会按高度缩的代理档位；1080p 不在里面（它保持源分辨率/直通）。
PREVIEW_HEIGHTS = {PROFILE_540P: 540, PROFILE_720P: 720}

#: 缓存档位阈值：高 ≤540 算低档，高 ≤720 算中档，其余算高档。
TIER_HEIGHT_540 = 540
TIER_HEIGHT_720 = 720
