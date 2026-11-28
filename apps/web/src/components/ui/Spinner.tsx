export interface SpinnerProps {
  label?: string
}

export function Spinner({ label }: SpinnerProps) {
  return (
    <div className="spinner-wrap">
      <span className="spinner" />
      {label && <span className="muted tiny">{label}</span>}
    </div>
  )
}
