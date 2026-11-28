"""成片节奏的硬上限（秒）：只放一份数，别在几个模块里各写一个 4.5。

两个数管的是两件不同的事：
  · `BROLL_MAX_SEC`：成片里**一条空镜最长多少秒**。切素材片（pieces）、自动合并
    （plan_merge）、手动合并组（apply_plan）、出片前校验（validator）都用它；
    `config/app.json` 的 `broll_max_sec` 是同一口径的运行期覆盖。
  · `BROLL_FINE_MAX_SEC`：检测阶段"长空镜内部二次细切"的上限，只影响细切，
    不是成片段长 —— 别拿它当 4.5 秒上限用（`brolls.DetectionConfig.max_broll_sec`）。

放在 domain 顶层（而不是 domain/video）：成片时间轴校验（domain/timeline）也要用它，
两边都从这一处取，才不会再各写一个数。
"""

#: 成片单条空镜最长（秒）。观众看一条空镜超过这个时长会走神（用户验收口径）。
BROLL_MAX_SEC = 4.5
#: 检测阶段长空镜内部二次细切的上限（秒）。和成片段长是两码事。
BROLL_FINE_MAX_SEC = 4.0
