const SKELETON_WIDTHS = [
  ['120px', 'min(420px, 42%)', '80px'],
  ['72px', 'min(300px, 32%)', '56px'],
  ['96px', 'min(360px, 38%)', '64px'],
]

export function MatchSkeleton() {
  return (
    <section className="card an-skeleton-card" style={{ marginTop: 18 }}>
      <div className="an-skeleton-head">
        <div>
          <strong>识别结果</strong>
          <div className="muted tiny" style={{ marginTop: 2 }}>
            分析完会自动填在这里，不用盯着
          </div>
        </div>
        <span className="chip">生成中</span>
      </div>
      {SKELETON_WIDTHS.map((widths) => (
        <div className="an-skeleton-row" key={widths[0]}>
          {widths.map((width) => (
            <i key={width} style={{ width }} />
          ))}
        </div>
      ))}
    </section>
  )
}
