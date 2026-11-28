/** 常用字幕样式预设：对应剪映草稿「11月4日」封面里的三种样式。 */
export interface SubtitlePreset {
  id: string
  name: string
  color: string
  outline_color: string
}

export const SUBTITLE_PRESETS: SubtitlePreset[] = [
  { id: 'white-red', name: '白字红边', color: '#FFFFFF', outline_color: '#F81838' },
  { id: 'white-black', name: '白字黑边', color: '#FFFFFF', outline_color: '#000000' },
  { id: 'yellow-black', name: '黄字黑边', color: '#F8D800', outline_color: '#000000' },
]
