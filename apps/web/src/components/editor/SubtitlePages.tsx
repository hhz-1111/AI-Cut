/** 字幕面板的子页切换条：列表 / 样式 / 动画 / 花字。
 *
 * 单独一个文件是为了让 `SubtitlePanel` 别超过 300 行（AGENTS §2.2）；
 * 它只画切换按钮，不知道每个子页里面长什么样。
 */

export type SubtitlePage = 'list' | 'style' | 'animation' | 'huazi'

export interface SubtitlePagesProps {
  page: SubtitlePage
  onSwitch: (page: SubtitlePage) => void
}

export function SubtitlePages(props: SubtitlePagesProps) {
  const tab = (page: SubtitlePage) => (props.page === page ? 'on' : '')
  return (
    <div className="ed-sub-seg" role="group" aria-label="字幕子页">
      <button
        type="button"
        className={tab('list')}
        aria-pressed={props.page === 'list'}
        onClick={() => props.onSwitch('list')}
      >
        字幕列表
      </button>
      <button
        type="button"
        className={tab('style')}
        aria-pressed={props.page === 'style'}
        onClick={() => props.onSwitch('style')}
      >
        字幕样式
      </button>
      <button
        type="button"
        className={tab('animation')}
        aria-pressed={props.page === 'animation'}
        onClick={() => props.onSwitch('animation')}
      >
        字幕动画
      </button>
      <button
        type="button"
        className={tab('huazi')}
        aria-pressed={props.page === 'huazi'}
        onClick={() => props.onSwitch('huazi')}
      >
        花字
      </button>
    </div>
  )
}
