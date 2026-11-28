/** 空镜区间写回接口的类型（契约 §3.4：POST /projects/{id}/broll-intervals）。 */

export type IntervalOrigin = 'ai' | 'adjusted' | 'manual' | 'merged'

/** 写回接口只认 ai / manual；adjusted / merged 是编辑器内部状态，发之前会归一。 */
export interface BrollIntervalInput {
  start_frame: number
  end_frame: number
  asset_id: string
  /** 素材从第几帧开始用（**素材原生帧**，v1 只改这个；默认 0）。 */
  src_in_frame?: number
  category: string
  category_short: string
  origin?: 'ai' | 'manual'
}

export interface BrollIntervalsBody {
  version: number
  intervals: BrollIntervalInput[]
  /**
   * keep：保留现有行（夹进新区间）；
   * fixed：字幕数据原样返回，一个字不碰（P2 起前端所有区间写回都用它，字幕轨独立）；
   * clamp：只做平移/夹紧/删掉被删段的行，不补新行（P0 用；为兼容旧调用保留）；
   * follow：字幕跟着空镜走（平移一起动）；
   * retime（旧逻辑）：保留改过的文字，只夹进新区间、空缝按文案补；
   * regenerate_changed：区间没变的段保留字幕，改过的段从文案重建。
   */
  subtitles_mode?: 'keep' | 'fixed' | 'follow' | 'clamp' | 'retime' | 'regenerate_changed'
}
