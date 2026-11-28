/**
 * 字幕「花字」面板：给选中的那条字幕套花字；文本框里选中几个字时，
 * 只给这几个字套（和描边/颜色的选字逻辑一致）。
 *
 * 花字不是字体效果，而是一张按文字栅格出来的透明图（后端画、后端缓存），
 * 所以套了花字的行会从 ASS 里摘出来，由花字层负责显示 —— 面板上要说清楚这一点。
 */

import type { SubtitleLine } from '../../api/types'
import type { TextRange } from './SubtitleTextEditor'
import { rangeHuaziOf } from './subtitleHighlights'
import { useHuaziCatalog } from './useHuaziCatalog'

export interface SubtitleHuaziPanelProps {
  /** 当前选中的字幕；没选就显示提示。 */
  line: SubtitleLine | null
  busy: boolean
  /** 文本框里选中的几个字；有值时只给这几个字套花字。 */
  selection: TextRange | null
  onPick: (lineId: string, styleId: string, range?: TextRange | null) => void
  onClear: (lineId: string, range?: TextRange | null) => void
}

export function SubtitleHuaziPanel(props: SubtitleHuaziPanelProps) {
  const { line, busy, selection, onPick, onClear } = props
  const catalog = useHuaziCatalog()

  if (!line) {
    return (
      <div className="ed-anim-panel">
        <div className="ed-anim-empty">
          先点一条字幕（左边列表或下面时间轴上的字幕块），再给它套花字。
          <br />
          花字只绑在选中的那条上，其它字幕不受影响。
        </div>
      </div>
    )
  }

  const current = selection
    ? rangeHuaziOf(line.highlight, selection)
    : (line.huazi?.style ?? '')

  if (catalog && !catalog.available) {
    return (
      <div className="ed-anim-panel">
        <div className="ed-anim-tip">
          这台机器画不了花字：{catalog.reason || '缺字体或依赖'}
          <br />
          套了花字的行会按普通字幕显示，不影响出片。
        </div>
      </div>
    )
  }

  return (
    <div className="ed-anim-panel">
      <div className="ed-anim-current">
        <span className="ed-anim-label">当前字幕</span>
        <b title={line.text}>{line.text || '（空）'}</b>
      </div>
      <div className="ed-huazi-grid">
        {/* 第一格「无」= 取消这条/这几个字的花字，和选中样式同尺寸，不用再单独放取消按钮 */}
        <button
          type="button"
          className={current ? 'ed-huazi-item' : 'ed-huazi-item on'}
          disabled={busy}
          title="不加花字"
          onClick={() => onClear(line.id, selection)}
        >
          <span className="ed-huazi-thumb">
            <span className="ed-huazi-none">无</span>
          </span>
        </button>
        {(catalog?.styles ?? []).map((style) => (
          <button
            key={style.id}
            type="button"
            className={style.id === current ? 'ed-huazi-item on' : 'ed-huazi-item'}
            disabled={busy}
            title={style.name}
            onClick={() => onPick(line.id, style.id, selection)}
          >
            <span className="ed-huazi-thumb">
              <img src={`${style.preview_url}?v=${catalog?.revision ?? 0}`} alt={style.name}
                loading="lazy" draggable={false} />
            </span>
          </button>
        ))}
      </div>
      {catalog && catalog.styles.length === 0 ? (
        <div className="ed-anim-tip">
          还没有可用花字（后端 config/huazi_styles.json 是空的）。
        </div>
      ) : null}
    </div>
  )
}
