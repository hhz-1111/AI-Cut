/**
 * 成片片段表（clips）的接口契约。域模型和查表口径见后端 domain/timeline/clips.py。
 *
 * 单位只有一种：全是**工程帧**（int），timeline_* 是成片帧、source_* 是源片位置，
 * 和 base.in_frame 一个口径；只有后端渲染才换算成源文件帧号。
 * 磁吸开（二期只支持开）：clips 从 0 开始、首尾相接，成片帧号连续。
 */

/** 一段连续成片画面的来源，半开区间 [timeline_start, timeline_end)。 */
export interface Clip {
  timeline_start: number
  timeline_end: number
  source_in: number
  source_out: number
}

/** 剪辑结果全量写回：后端校验片段、按切点重排字幕，一次事务落盘。 */
export interface ClipSaveRequest {
  version: number
  clips: Clip[]
  /** keep = 字幕帧号不动（只截断超出新时长的行）；shift = 删除区之后的行一起前移。 */
  subtitle_mode: 'keep' | 'shift'
  /** 只给「删完再点一起移」的第二次请求：原样回传第一次响应的 removed_ranges。 */
  removed_ranges?: Array<[number, number]>
}

export interface ClipSaveResponse {
  version: number
  /** 保存后的片段数（后端会先把首尾相接的相邻段合并）。 */
  clips: number
  duration_frames: number
  subtitle_lines: number
  subtitle_dropped: number
  subtitle_not_moved: number
  removed_frames: number
  /** 这次剪掉的旧成片帧区间（半开），「一起移」的第二次请求要回传。 */
  removed_ranges: Array<[number, number]>
  warnings: string[]
}
